#!/usr/bin/env python3
"""pmu_memx.py: item 4 route A. nouveau's MIT GM107 PMU image (gk208.fuc5.h) on one die, and its memx script engine.

9 Dec 2026, Hades·Opus5.5. Follows nouveau (linux v6.8, all MIT): pmu/gt215.c gt215_pmu_init/send/recv, pmu/gf100.c
reset, pmu/memx.c packing, pmu/fuc/os.h numbers. Differences: the host polls the PMU->host ring instead of taking the
PMU's interrupts (0x10a010 is never written; the die's driver has no PMU handler), and the guards below.
Guards: every host write goes through wr(), which allows only PMC_ENABLE bit 13 and the PMU's own registers;
a memx script is refused if it pauses the framebuffer without --allow-pause, or writes a register outside the
scratch mailbox without --allow-regs; its packed size must fit the buffer the PMU reports; after EXEC the host
touches no BAR0 register for --quiet-ms, then polls for the reply.
Usage (root; BAR0 is mapped read-write):
  pmu_memx.py --bdf B state
  pmu_memx.py --bdf B load               reset the PMU, load nouveau's image, wait for both rings, ask MEMX for INFO
  pmu_memx.py --bdf B exec SCRIPT.json [--allow-pause] [--allow-regs] [--quiet-ms N] [--dry-run]
  pmu_memx.py --bdf B reset              PMC_ENABLE bit 13 off and on (halts the PMU)
  pmu_memx.py --from-seq SEQ.json INDEX OUT.json   translate one stock SEQ script (seq_decode.py) to memx ops
SCRIPT.json: [["wr32", addr, val], ["delay", ns], ["wait", addr, mask, data, ns], ["enter"], ["leave"]]
"""
import argparse, json, mmap, os, re, struct, sys, time

IMG = ("/srv/warmstore/library/corpus/nvidia-gpu/mit/linux-v6.8-nouveau-nvkm/drivers/gpu/drm/nouveau/nvkm/subdev/"
       "pmu/fuc/gk208.fuc5.h")
PROC_MEMX, MEMX_MSG_INFO, MEMX_MSG_EXEC, MEMX_INFO_DATA = 0x584d454d, 0, 1, 0
MEMX = {"enter": 1, "leave": 2, "wr32": 3, "wait": 4, "delay": 5}
SCRATCH = {0x10a040, 0x10a044}          # PMU MAILBOX0/1
IMG_PATH = [IMG]


class Bar:
    def __init__(self, bdf, write):
        self.fd = os.open(f"/sys/bus/pci/devices/{bdf}/resource0", (os.O_RDWR if write else os.O_RDONLY) | os.O_SYNC)
        prot = mmap.PROT_READ | (mmap.PROT_WRITE if write else 0)
        self.m = mmap.mmap(self.fd, 16 << 20, mmap.MAP_SHARED, prot)
        # pm3 (9 Dec): struct.pack_into zero-fills its target first (memset: two 4-byte stores on glibc), so every
        # write through it reached BAR0 three times (0, 0, value). One 32-bit store through a memoryview instead.
        self.mv = memoryview(self.m).cast("I")
        if self.rd(0) >> 20 != 0x117:
            sys.exit(f"PMC_BOOT_0 {self.rd(0):#010x} is not GM107")

    def rd(self, a):
        return self.mv[a >> 2]

    def wr(self, a, v):
        if not (a == 0x000200 or 0x10a000 <= a <= 0x10afff):
            raise SystemExit(f"host write to {a:#x} refused")
        self.mv[a >> 2] = v & 0xffffffff

    def wait(self, cond, ms, what):
        t = time.monotonic()
        while time.monotonic() - t < ms / 1000:
            if cond():
                return True
            time.sleep(0.0005)
        print(f"timeout after {ms} ms: {what}", flush=True)
        return False


STATE_REGS = {"PMC_INTR": 0x100, "PMC_INTR_EN": 0x140, "PMC_ENABLE": 0x200, "IRQSTAT": 0x10a008,
              "IRQMASK": 0x10a018, "IRQDEST": 0x10a01c, "MAILBOX0": 0x10a040, "MAILBOX1": 0x10a044,
              "IDLESTATE": 0x10a04c, "OS": 0x10a080, "CPUCTL": 0x10a100, "BOOTVEC": 0x10a104, "DMACTL": 0x10a10c,
              "UAS_FAULT_ADDR": 0x10a168, "UAS_FAULT_STAT": 0x10a16c, "Q0_HEAD": 0x10a4a0, "Q0_TAIL": 0x10a4b0,
              "MSGQ_HEAD": 0x10a4c8, "MSGQ_TAIL": 0x10a4cc, "RING_H2P": 0x10a4d0, "RING_P2H": 0x10a4dc,
              "MUTEX": 0x10a580, "OUTPUT": 0x10a7c0, "INPUT": 0x10a7c4}


def state(b):
    return {k: f"{b.rd(a):#010x}" for k, a in STATE_REGS.items()}


def image():
    text = open(IMG_PATH[0]).read()
    out = {}
    for name in ("data", "code"):
        m = re.search(r"gk208_pmu_%s\[\]\s*=\s*\{(.*?)\};" % name, text, re.S)
        out[name] = [int(x, 16) for x in re.findall(r"0x[0-9a-fA-F]+", re.sub(r"/\*.*?\*/", "", m.group(1), flags=re.S))]
    return out


# pm3: read-only clock and memory anchors around the reset (die 3 lost its memory clock after pm1: MEM_SEL 0x1373f4 = 0)
CLOCK_REGS = {"MEM_SEL": 0x1373f4, "0x1373ec": 0x1373ec, "0x137330": 0x137330, "0x137390": 0x137390,
              "MPLL": 0x132000, "REFPLL": 0x132020, "GPCPLL": 0x137000, "PMU_CLK_0x137200": 0x137200,
              "0x137190": 0x137190, "0x137280": 0x137280, "FB_0x10f200": 0x10f200, "FBPA0_0x11020c": 0x11020c,
              "ACTIVE_FBPS": 0x100800, "SCRATCH1": 0x2240c, "PMC_ENABLE": 0x200}


def clocks(b, tag):
    print(f"clocks {tag}:", json.dumps({k: f"{b.rd(a):#010x}" for k, a in CLOCK_REGS.items()}), flush=True)


def mismatches(name, mis):
    if not mis:
        return
    idx = [i for i, _, _ in mis]
    print(f"{name} mismatches: first {idx[0]}, last {idx[-1]}, got==0: {sum(1 for _, _, g in mis if g == 0)}, "
          f"got==expected of another index: {sum(1 for _, _, g in mis if g in {w for _, w, _ in mis})}", flush=True)
    for i, w, g in mis[:24]:
        print(f"  {name}[{i:4d}] (byte {i * 4:#06x}) expected {w:#010x} got {g:#010x} xor {w ^ g:#010x}", flush=True)
    out = os.environ.get("PM_DUMP")
    if out:
        json.dump([[i, w, g] for i, w, g in mis], open(f"{out}/{name.lower()}-mismatch.json", "w"))


def load(b):
    img = image()
    print(f"image: data {len(img['data']) * 4} B, code {len(img['code']) * 4} B", flush=True)
    s0 = state(b)
    print("before:", json.dumps(s0), flush=True)
    if b.rd(0x200) & 0x2000:
        b.wr(0x10a014, 0x0000ffff)
        b.wait(lambda: b.rd(0x10a04c) == 0, 2000, "PMU idle before reset")
    clocks(b, "before reset")
    b.wr(0x200, b.rd(0x200) & ~0x2000)
    b.rd(0x200)
    clocks(b, "PMU held in reset")
    b.wr(0x200, b.rd(0x200) | 0x2000)
    b.rd(0x200)
    clocks(b, "after reset")
    # pm1: waiting at once saw no scrub yet, and the scrub then cleared 86 uploaded words. Let it start first.
    time.sleep(0.02)
    if not b.wait(lambda: not (b.rd(0x10a10c) & 6), 2000, "IMEM/DMEM scrub"):
        return False
    time.sleep(0.005)
    print(f"scrub done: DMACTL {b.rd(0x10a10c):#x}", flush=True)
    b.wr(0x10a1c0, 0x01000000)
    for w in img["data"]:
        b.wr(0x10a1c4, w)
    clocks(b, "after DMEM upload")
    b.wr(0x10a1c0, 0x02000000)
    dmis = [(i, w, g) for i, w in enumerate(img["data"]) for g in [b.rd(0x10a1c4)] if g != w]
    bad = len(dmis)
    print(f"DMEM readback: {bad} words differ", flush=True)
    mismatches("DMEM", dmis)
    b.wr(0x10a180, 0x01000000)
    for i, w in enumerate(img["code"]):
        if (i & 0x3f) == 0:
            b.wr(0x10a188, i >> 6)
        b.wr(0x10a184, w)
    b.wr(0x10a180, 0x02000000)
    imis = []
    for i, w in enumerate(img["code"]):
        if (i & 0x3f) == 0:
            b.wr(0x10a188, i >> 6)
        g = b.rd(0x10a184)
        if g != w:
            imis.append((i, w, g))
    ibad = len(imis)
    print(f"IMEM readback: {ibad} words differ", flush=True)
    mismatches("IMEM", imis)
    clocks(b, "after IMEM readback")
    if bad or ibad:
        return False
    b.wr(0x10a10c, 0)
    b.wr(0x10a104, 0)
    b.wr(0x10a100, 2)
    ok = b.wait(lambda: b.rd(0x10a4d0) != 0, 2000, "host->pmu ring") and \
        b.wait(lambda: b.rd(0x10a4dc) != 0, 2000, "pmu->host ring")
    print("after start:", json.dumps(state(b)), flush=True)
    return ok


def send(b, process, message, d0, d1, timeout_ms=2000, quiet_ms=0):
    h2p, p2h = b.rd(0x10a4d0), b.rd(0x10a4dc)
    if not h2p or not p2h:
        raise SystemExit("the PMU rings are not set up: load first")
    addr = b.rd(0x10a4a0)
    if not b.wait(lambda: b.rd(0x10a4b0) != (addr ^ 8), 2000, "free slot"):
        raise SystemExit("no free slot")
    b.wait(lambda: (b.wr(0x10a580, 1), b.rd(0x10a580))[1] == 1, 2000, "mutex 1")
    b.wr(0x10a1c0, 0x01000000 | (((addr & 7) << 4) + (h2p & 0xffff)))
    for w in (process, message, d0, d1):
        b.wr(0x10a1c4, w)
    b.wr(0x10a4a0, (addr + 1) & 0x0f)
    b.wr(0x10a580, 0)
    if quiet_ms:
        time.sleep(quiet_ms / 1000)
    t = time.monotonic()
    while time.monotonic() - t < timeout_ms / 1000:
        get = b.rd(0x10a4cc)
        if get != b.rd(0x10a4c8):
            b.wait(lambda: (b.wr(0x10a580, 2), b.rd(0x10a580))[1] == 2, 2000, "mutex 2")
            b.wr(0x10a1c0, 0x02000000 | (((get & 7) << 4) + (p2h & 0xffff)))
            msg = [b.rd(0x10a1c4) for _ in range(4)]
            b.wr(0x10a4cc, (get + 1) & 0x0f)
            b.wr(0x10a580, 0)
            if msg[0] == process and msg[1] == message:
                return msg[2], msg[3], round((time.monotonic() - t) * 1000 + quiet_ms, 2)
            print("unexpected PMU message:", [f"{x:#010x}" for x in msg], flush=True)
        time.sleep(0.0005)
    raise SystemExit(f"no reply in {timeout_ms} ms")


def pack(ops):
    out, cur_m, cur = [], None, []

    def flush():
        nonlocal cur_m, cur
        if cur_m is not None:
            out.append((len(cur) << 16) | cur_m)
            out.extend(cur)
        cur_m, cur = None, []
    for op in ops:
        m, data = MEMX[op[0]], [int(x) & 0xffffffff for x in op[1:]]
        if cur_m is not None and (cur_m != m or len(cur) + len(data) >= 64):
            flush()
        cur_m = m
        cur.extend(data)
        if op[0] in ("wait", "delay"):
            flush()
    flush()
    return out


def check(ops, allow_pause, allow_regs):
    for op in ops:
        if op[0] not in MEMX:
            raise SystemExit(f"unknown op {op}")
        if op[0] in ("enter", "leave") and not allow_pause:
            raise SystemExit("this script pauses the framebuffer: --allow-pause")
        if op[0] == "wr32" and int(op[1]) not in SCRATCH and not allow_regs:
            raise SystemExit(f"write to {int(op[1]):#x} outside the scratch mailbox: --allow-regs")


def from_seq(path, index, out):
    s = json.load(open(path))[index]
    ops = []
    for o in s["ops"]:
        if o["op"] == "FB_PAUSE":
            ops.append(["enter"] if o["pause"] else ["leave"])
        elif o["op"] == "WR32S":
            ops += [["wr32", int(a, 16), int(v, 16)] for a, v in o["writes"]]
        elif o["op"] == "WAIT_NS":
            ops.append(["delay", o["ns"]])
        elif o["op"] == "WAIT_MASK_LAST":
            w = o["wait"]
            ops.append(["wait", int(w["reg"], 16), int(w["mask"], 16), int(w["equals"], 16), w["timeout_ns"]])
        elif o["op"] in ("TIMESTAMP", "SET_LAST_VAL", "SET_LAST_REG"):
            continue
        elif o["op"] == "EXIT":
            break
        else:
            raise SystemExit(f"no memx form for {o['op']} {o['raw']}")
    json.dump(ops, open(out, "w"), indent=0)
    print(f"script {index} (t={s['t']}, {s['phase']}): {len(ops)} memx ops, {len(pack(ops)) * 4} bytes packed -> {out}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bdf")
    ap.add_argument("--from-seq", nargs=3, metavar=("SEQ_JSON", "INDEX", "OUT"))
    ap.add_argument("cmd", nargs="?")
    ap.add_argument("script", nargs="?")
    ap.add_argument("--allow-pause", action="store_true")
    ap.add_argument("--allow-regs", action="store_true")
    ap.add_argument("--quiet-ms", type=int, default=50)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--image", default=IMG)
    a = ap.parse_args()
    IMG_PATH[0] = a.image
    if a.from_seq:
        return from_seq(a.from_seq[0], int(a.from_seq[1]), a.from_seq[2])
    if a.cmd == "exec":
        ops = json.load(open(a.script))
        check(ops, a.allow_pause, a.allow_regs)
        words = pack(ops)
        print(f"{len(ops)} ops, {len(words)} words packed", flush=True)
        if a.dry_run:
            print(" ".join(f"{w:08x}" for w in words))
            return
    b = Bar(a.bdf, write=a.cmd in ("load", "exec", "reset"))
    if a.cmd == "state":
        print(json.dumps(state(b)))
    elif a.cmd == "reset":
        b.wr(0x200, b.rd(0x200) & ~0x2000)
        b.rd(0x200)
        b.wr(0x200, b.rd(0x200) | 0x2000)
        b.rd(0x200)
        print("reset done:", json.dumps(state(b)))
    elif a.cmd == "load":
        if not load(b):
            sys.exit(2)
        base, size, ms = send(b, PROC_MEMX, MEMX_MSG_INFO, MEMX_INFO_DATA, 0)
        print(f"MEMX INFO: script buffer at DMEM {base:#x}, {size} bytes ({ms} ms)", flush=True)
    elif a.cmd == "exec":
        base, size, _ = send(b, PROC_MEMX, MEMX_MSG_INFO, MEMX_INFO_DATA, 0)
        if len(words) * 4 > size:
            raise SystemExit(f"script {len(words) * 4} B > buffer {size} B")
        b.wait(lambda: (b.wr(0x10a580, 3), b.rd(0x10a580))[1] == 3, 2000, "mutex 3")
        b.wr(0x10a1c0, 0x01000000 | base)
        for w in words:
            b.wr(0x10a1c4, w)
        finish = b.rd(0x10a1c0) & 0x00ffffff
        b.wr(0x10a580, 0)
        print(f"uploaded {len(words) * 4} B at {base:#x}..{finish:#x}; EXEC", flush=True)
        ns, pmu_in, ms = send(b, PROC_MEMX, MEMX_MSG_EXEC, base, finish, timeout_ms=5000, quiet_ms=a.quiet_ms)
        print(f"EXEC reply: {ns} ns on the PMU, PMU_IN {pmu_in:#010x}, reply after {ms} ms", flush=True)
        print("after:", json.dumps(state(b)))
    else:
        ap.error("cmd: state | load | exec | reset")


if __name__ == "__main__":
    main()
