#!/usr/bin/env python3
"""fucemu.py: run a nouveau PMU image's memx_exec (the assembled bytes) against a modelled GPU, offline.

10 Dec 2026, Hades·Opus5.5. For #245's memx items: no hardware, no forced failures on a GPU.
Decoding is envydis's (envytools f102b823, `-m fuc -V fuc5`); this file only executes what envydis prints.
Semantics from envytools docs/hw/falcon (arith.rst flags: add/sub/cmp set c/o/s/z, logic ops on v3+ set s/z and
clear c/o; branch.rst conditions). Only what memx_exec, its handlers and the kernel's rd32/wr32/nsec execute is
implemented; anything else raises, so an untested path can't pass silently.
Modelled: PMU I/O 0x2c TIMER_LOW (ns), 0x7a0/0x7a4/0x7ac the MMIO window, 0x7c0 OUTPUT, 0x7c4 INPUT,
0x7e0/0x7e4 OUTPUT_SET/CLR (FB_PAUSE acks at once). The kernel's `send` is stubbed: the call is recorded, not run.
"""
import re, struct, subprocess, sys, os

ENVYDIS = os.environ.get("ENVYDIS", "/var/tmp/nvdriver-test/memx/envytools/build/envydis/envydis")
M32 = 0xffffffff
MEMX = {"enter": 1, "leave": 2, "wr32": 3, "wait": 4, "delay": 5, "waitr": 8, "commit": 9, "abort": 10}


def pack(ops):
    """pmu_memx.py's packing (consecutive wr32 share a packet, at most 63 words), plus the v2 ops, each its own
    packet. A raw ["op", N, words...] emits opcode N as is (for the bad-opcode tests)."""
    out, cur_m, cur = [], None, []

    def flush():
        nonlocal cur_m, cur
        if cur_m is not None:
            out.append((len(cur) << 16) | cur_m)
            out.extend(cur)
        cur_m, cur = None, []
    for op in ops:
        if op[0] == "op":
            flush()
            out.append(((len(op) - 2) << 16) | op[1])
            out.extend(int(x) & M32 for x in op[2:])
            continue
        m, data = MEMX[op[0]], [int(x) & M32 for x in op[1:]]
        if cur_m is not None and (cur_m != m or len(cur) + len(data) >= 64):
            flush()
        cur_m = m
        cur.extend(data)
        if op[0] in ("wait", "delay", "waitr", "commit", "abort"):
            flush()
    flush()
    return out


def offsets(ops):
    """byte offset of each op's packet from the script head (wr32 ops in a shared packet get the packet's)."""
    offs, pos, cur_m, cur_len = [], 0, None, 0
    for op in ops:
        if op[0] == "op":
            if cur_m is not None:
                pos += 4 + 4 * cur_len
            cur_m = None
            offs.append(pos)
            pos += 4 + 4 * (len(op) - 2)
            continue
        m, n = MEMX[op[0]], len(op) - 1
        if cur_m is not None and (cur_m != m or cur_len + n >= 64):
            pos += 4 + 4 * cur_len
            cur_m, cur_len = None, 0
        offs.append(pos)
        cur_m = m
        cur_len += n
        if op[0] in ("wait", "delay", "waitr", "commit", "abort"):
            pos += 4 + 4 * cur_len
            cur_m, cur_len = None, 0
    return offs


class Image:
    def __init__(self, hfile):
        t = open(hfile).read()
        self.syms = {}
        for n in ("data", "code"):
            m = re.search(r"gk208_pmu_%s\[\]\s*=\s*\{(.*?)\};" % n, t, re.S)
            body = m.group(1)
            for a, lab in re.findall(r"/\* (0x[0-9a-f]+): (\w+) \*/", body):
                self.syms[lab] = int(a, 16)
            w = [int(x, 16) for x in re.findall(r"0x[0-9a-f]{8}", re.sub(r"/\*.*?\*/", "", body, flags=re.S))]
            setattr(self, n, w)
        code = b"".join(struct.pack("<I", x) for x in self.code)
        tmp = f"/tmp/fucemu-{os.getpid()}.bin"
        open(tmp, "wb").write(code)
        dis = subprocess.run([ENVYDIS, "-i", "-m", "fuc", "-V", "fuc5", "-n", tmp], capture_output=True,
                             text=True, check=True).stdout
        os.unlink(tmp)
        self.ins = {}
        for line in dis.splitlines():
            m = re.match(r"^([0-9a-f]{8}):\s+((?:[0-9a-f]{2} )+)\s*(?:[A-Z]\s+)?(\S.*)?$", line)
            if m and m.group(3):
                self.ins[int(m.group(1), 16)] = (len(m.group(2).split()), m.group(3).strip())


class Gpu:
    """GPU registers behind the PMU's MMIO window. 0x137390 (clock lock status, as read on die 3: bits 0 and 16
    set at rest, bit 17 the refpll lock, bit 1 the MPLL lock) follows the PLL enables unless the test breaks a
    lock. Every write is logged with the emulated time."""

    def __init__(self, refpll_locks=True, mpll_locks=True, lock_ns=8000, base_390=0x00010001,
                 refpll_on=True, mpll_on=False, lose_mpll_at=None):
        self.r = {0x132020: 0x20030001 if refpll_on else 0x20030000,
                  0x132000: 0x98010001 if mpll_on else 0x98010000}
        self.refpll_locks, self.mpll_locks, self.lock_ns, self.base = refpll_locks, mpll_locks, lock_ns, base_390
        self.ref_t = 0 if refpll_on else None
        self.mpll_t = 0 if mpll_on else None
        self.lose_mpll_at = lose_mpll_at
        self.writes, self.reads = [], []

    def read(self, a, now):
        if a == 0x137390:
            v = self.base
            if self.refpll_locks and self.ref_t is not None and now - self.ref_t >= self.lock_ns:
                v |= 0x20000
            if (self.mpll_locks and self.mpll_t is not None and now - self.mpll_t >= self.lock_ns
                    and not (self.lose_mpll_at is not None and now >= self.lose_mpll_at)):
                v |= 0x2
            self.reads.append((now, a, v))
            return v
        v = self.r.get(a, 0)
        self.reads.append((now, a, v))
        return v

    def write(self, a, v, now):
        self.writes.append((now, a, v))
        if a == 0x132020:
            if v & 1 and not self.r.get(a, 0) & 1:
                self.ref_t = now
            elif not v & 1:
                self.ref_t = None
        if a == 0x132000:
            if v & 1 and not self.r.get(a, 0) & 1:
                self.mpll_t = now
            elif not v & 1:
                self.mpll_t = None
        self.r[a] = v


class Falcon:
    INS_NS, MMIO_NS = 3, 600     # rough: ~324 MHz core; a PMU MMIO access is ~0.5-1.5 us on die 3 (inferred)

    def __init__(self, img, gpu, input_word=0x0000c0de):
        self.img, self.gpu = img, gpu
        self.dmem = bytearray(0x10000)
        for i, w in enumerate(img.data):
            struct.pack_into("<I", self.dmem, i * 4, w)
        self.r = [0] * 16
        self.f = dict(c=0, o=0, s=0, z=0)
        self.stack, self.t = [], 0
        self.io = {0x7c0: 0, 0x7a0: 0, 0x7a4: 0, 0x7ac: 0}
        self.input_word = input_word
        self.sent, self.steps = [], 0

    # memory and I/O
    def ld(self, a):
        return struct.unpack_from("<I", self.dmem, a & 0xffff)[0]

    def st(self, a, v):
        struct.pack_into("<I", self.dmem, a & 0xffff, v & M32)

    def iord(self, a):
        if a == 0x2c:
            return self.t & M32
        if a == 0x7ac:
            return self.io[0x7ac] & ~0x7000      # never busy
        if a == 0x7c4:
            return self.input_word
        if a in self.io:
            return self.io[a]
        raise RuntimeError(f"iord {a:#x} not modelled")

    def iowr(self, a, v):
        if a == 0x7e0:
            self.io[0x7c0] |= v
        elif a == 0x7e4:
            self.io[0x7c0] &= ~v
        elif a == 0x7ac:
            self.io[0x7ac] = v
            if v & 0x10000:
                self.t += self.MMIO_NS
                if v & 3 == 1:
                    self.io[0x7a4] = self.gpu.read(self.io[0x7a0], self.t)
                elif v & 3 == 2:
                    if v & 0xf0 != 0xf0:
                        raise RuntimeError(f"partial MMIO write mask {v:#x}")
                    self.gpu.write(self.io[0x7a0], self.io[0x7a4], self.t)
        elif a in (0x7a0, 0x7a4):
            self.io[a] = v
        else:
            raise RuntimeError(f"iowr {a:#x} not modelled")

    # operands
    def reg(self, s):
        m = re.fullmatch(r"\$r(\d+)", s)
        return int(m.group(1)) if m else None

    def val(self, s):
        n = self.reg(s)
        return self.r[n] if n is not None else int(s, 16) & M32

    def addr(self, s):                       # D[$rX], D[$rX+0x10], I[$rX]
        m = re.fullmatch(r"[DI]\[\$r(\d+)(?:\+(0x[0-9a-f]+))?\]", s)
        return (self.r[int(m.group(1))] + (int(m.group(2), 16) if m.group(2) else 0)) & M32

    def setf(self, res, c=0, o=0):
        res &= M32
        self.f.update(z=int(res == 0), s=res >> 31, c=c, o=o)
        return res

    def addsub(self, a, b, sub):
        if sub:
            res = (a - b) & M32
            c = int(b > a)
            o = int(((a ^ b) & (a ^ res)) >> 31)
        else:
            res = (a + b) & M32
            c = int(a + b > M32)
            o = int((~(a ^ b) & (a ^ res)) >> 31 & 1)
        return self.setf(res, c, o)

    def cond(self, c):
        f = self.f
        return {"e": f["z"], "z": f["z"], "ne": not f["z"], "nz": not f["z"], "l": f["o"] ^ f["s"],
                "ge": not (f["o"] ^ f["s"]), "g": not (f["o"] ^ f["s"]) and not f["z"],
                "le": (f["o"] ^ f["s"]) or f["z"], "c": f["c"], "b": f["c"], "nc": not f["c"],
                "a": not f["c"] and not f["z"], "s": f["s"], "ns": not f["s"]}[c]

    def call(self, pc, target, ret):
        if target == self.img.syms["send"]:
            self.sent.append(dict(proc=self.r[14], msg=self.r[13], d0=self.r[12], d1=self.r[11], t=self.t))
            return ret
        self.stack.append(ret)
        return target

    def run(self, entry, max_steps=2_000_000):
        SENTINEL = 0xfffff
        self.stack.append(SENTINEL)
        pc = entry
        while pc != SENTINEL:
            self.steps += 1
            if self.steps > max_steps:
                raise RuntimeError(f"no return after {max_steps} instructions (pc {pc:#x})")
            ln, text = self.img.ins[pc]
            nxt = pc + ln
            self.t += self.INS_NS
            p = text.replace(",", " ").split()
            op = p[0]
            if op == "mov" and p[1] == "b32":
                self.r[self.reg(p[2])] = self.r[self.reg(p[3])]
            elif op == "mov":
                self.r[self.reg(p[1])] = int(p[2], 16) & M32
            elif op == "clear":
                self.r[self.reg(p[2])] = 0
            elif op in ("add", "sub") and p[1] == "b32":
                d = self.reg(p[2])
                a, b = (self.r[d], self.val(p[3])) if len(p) == 4 else (self.val(p[3]), self.val(p[4]))
                self.r[d] = self.addsub(a, b, op == "sub")
            elif op == "cmp":
                width = 0xffff if p[1] == "b16" else M32
                a, b = self.val(p[2]) & width, self.val(p[3]) & width
                if width == 0xffff:
                    a, b = a << 16, b << 16
                self.addsub(a, b, True)
            elif op in ("and", "or", "xor"):
                d = self.reg(p[1])
                a, b = (self.r[d], self.val(p[2])) if len(p) == 3 else (self.val(p[2]), self.val(p[3]))
                res = a & b if op == "and" else a | b if op == "or" else a ^ b
                self.r[d] = self.setf(res)
            elif op in ("shl", "shr") and p[1] == "b32":
                d = self.reg(p[2])
                a, n = (self.r[d], self.val(p[3])) if len(p) == 4 else (self.val(p[3]), self.val(p[4]))
                n &= 31
                res = (a << n) if op == "shl" else (a >> n)
                self.r[d] = self.setf(res)
            elif op == "extr":
                lo, hi = (int(x, 16) for x in p[3].split(":"))
                self.r[self.reg(p[1])] = self.setf((self.val(p[2]) >> lo) & ((1 << (hi - lo + 1)) - 1))
            elif op == "mulu":
                d = self.reg(p[1])
                self.r[d] = ((self.r[d] & 0xffff) * (self.val(p[2]) & 0xffff)) & M32
            elif op == "ld" and p[1] == "b32":
                self.r[self.reg(p[2])] = self.ld(self.addr(p[3]))
            elif op == "st" and p[1] == "b32":
                self.st(self.addr(p[2]), self.r[self.reg(p[3])])
            elif op == "iord":
                self.r[self.reg(p[1])] = self.iord(self.addr(p[2]))
            elif op == "iowr":
                self.iowr(self.addr(p[1]), self.r[self.reg(p[2])])
            elif op == "push":
                self.stack.append(self.r[self.reg(p[1])])
            elif op == "pop":
                self.r[self.reg(p[1])] = self.stack.pop()
            elif op == "ret":
                nxt = self.stack.pop()
            elif op == "lcall":
                nxt = self.call(pc, int(p[1], 16), nxt)
            elif op == "call":
                nxt = self.call(pc, self.r[self.reg(p[1])], nxt)
            elif op == "bra" and len(p) == 2:
                nxt = int(p[1], 16)
            elif op == "bra" and p[1] in ("not",):
                raise RuntimeError(f"unimplemented: {text}")
            elif op == "bra":
                if self.cond(p[1]):
                    nxt = int(p[2], 16)
            else:
                raise RuntimeError(f"unimplemented at {pc:#x}: {text}")
            pc = nxt
        return self


def exec_script(img, ops, gpu, entry_sym="memx_exec", **kw):
    """Upload the packed script at memx_data_head and run memx_exec as memx_recv would. Returns the falcon."""
    words = pack(ops)
    head = img.syms["memx_data_head"]
    size = img.syms["memx_data_tail"] - head
    if len(words) * 4 > size:
        raise ValueError(f"script {len(words) * 4} B > buffer {size} B")
    fc = Falcon(img, gpu, **kw)
    for i, w in enumerate(words):
        fc.st(head + i * 4, w)
    fc.r[12], fc.r[11] = head, head + len(words) * 4
    fc.r[14], fc.r[13] = 0x54534f48, 1          # from PROC_HOST, MEMX_MSG_EXEC
    fc.r[15] = 0
    return fc.run(img.syms[entry_sym])


def info(img, kind):
    fc = Falcon(img, Gpu())
    fc.r[12], fc.r[14], fc.r[13] = kind, 0x54534f48, 0
    fc.run(img.syms["memx_info"])
    return fc.sent[-1]


if __name__ == "__main__":
    img = Image(sys.argv[1])
    print({k: hex(v) for k, v in img.syms.items() if k.startswith("memx_")})
