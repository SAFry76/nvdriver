#!/usr/bin/env python3
"""test_memx_v2.py: offline checks of nouveau's memx (b-orig) and our memx v2 (b-v2) on fucemu.py.

10 Dec 2026, Hades·Opus5.5. Usage: test_memx_v2.py ORIG.h V2.h SCRIPT_DIR GUARDED_DIR
Each test prints PASS/FAIL with what it saw. Nothing here touches a GPU.
"""
import json, os, sys
import fucemu as E

ORIG, V2, SD, GD = sys.argv[1:5]
o_img, v_img = E.Image(ORIG), E.Image(V2)
S = lambda n: json.load(open(os.path.join(SD, n)))
G = lambda n: json.load(open(os.path.join(GD, n)))
up, down, rt, po = S("memx-up-p8-p0-mt4.json"), S("memx-down-p0-p8-mt4.json"), \
    S("memx-down-p8-retrain-mt4.json"), S("memx-pause-only.json")
g_up, g_down = G("memx-up-p8-p0-mt4-g.json"), G("memx-down-p0-p8-mt4-g.json")
TIMEOUT, ABORTED, LATE, COMMITTED, NO_TAIL, TAIL_FAIL, BAD_OP, FB_PAUSED = 1, 2, 4, 8, 16, 32, 64, 128
VER = 0x0200                   # data1 bits 8-15 on every v2 EXEC reply (11 Dec)
v2_d1 = []                     # every v2 EXEC reply's data1, for T14
fails = 0


def check(name, ok, seen):
    global fails
    fails += not ok
    print(f"{'PASS' if ok else 'FAIL'} {name}: {seen}")


def wl(g):                     # the write log without times, less ENTER/LEAVE's own 0x1620/0x26f0 housekeeping
    return [(a, v) for _, a, v in g.writes if a not in (0x1620, 0x26f0)]


def script_writes(ops):
    return [(o[1], o[2]) for o in ops if o[0] == "wr32"]


def run(img, ops, **gk):
    g = E.Gpu(**gk)
    fc = E.exec_script(img, ops, g)
    if img is v_img:
        v2_d1.append(fc.sent[-1]["d1"])
    return fc, g, fc.sent[-1]


def gap(g, before, after):     # ns between the write of `before` and the next write of `after`
    t0 = next(t for t, a, v in g.writes if (a, v) == before)
    t1 = next(t for t, a, v in g.writes if (a, v) == after and t > t0)
    return t1 - t0


def record(fc, img):
    base = img.syms["memx_status"]
    names = ["status", "fail_off", "fail_addr", "fail_mask", "fail_data", "fail_last", "fail_time",
             "commit_off", "bad_off", "input", "execs", "head"]
    return {n: fc.ld(base + 4 * i) for i, n in enumerate(names)}


# 0. the emulator executes each script's writes, in order, on both images
for img, tag in ((o_img, "orig"), (v_img, "v2")):
    for ops, n, kw in ((po, "pause-only", {}), (up, "up", {}), (down, "down", dict(mpll_on=True)), (rt, "retrain", {})):
        fc, g, r = run(img, ops, **kw)
        check(f"T0 {tag} {n}: every wr32 once, in order", wl(g) == script_writes(ops) and fc.io[0x7c0] & 4 == 0,
              f"{len(g.writes)} writes, FB unpaused {fc.io[0x7c0] & 4 == 0}")

# 1. nouveau's WAIT ignores its mask: with 0x137390's resting bits set, the lock waits run to their timeout
fc, g, r = run(o_img, up)
g36, g41 = gap(g, (0x132020, 0x20030001), (0x132028, 0xf0000000)), gap(g, (0x132000, 0x98010001), (0x1373f4, 0x1110))
check("T1a orig: refpll and MPLL lock waits both run the full 64 us although both PLLs lock at 8 us",
      g36 >= 64000 and g41 >= 64000, f"op35->op37 {g36} ns, op40->op42 {g41} ns, PPWR_INPUT in data1 {r['d1']:#x}")
fc, g, r = run(o_img, up, base_390=0)
g36, g41 = gap(g, (0x132020, 0x20030001), (0x132028, 0xf0000000)), gap(g, (0x132000, 0x98010001), (0x1373f4, 0x1110))
check("T1b orig, control: with only lock bits in 0x137390 the refpll wait ends at lock, but the MPLL wait "
      "still can't pass (the refpll's bit 17 is set by then: 0x20002 != 0x2)",
      8000 <= g36 < 12000 and g41 >= 64000, f"op35->op37 {g36} ns, op40->op42 {g41} ns")

# 2. v2 applies the mask: same writes, waits end at lock, clean status
for ops, n, kw in ((up, "up", {}), (down, "down", dict(mpll_on=True)), (rt, "retrain", {}), (po, "pause-only", {})):
    fo, go, ro = run(o_img, ops, **kw)
    fv, gv, rv = run(v_img, ops, **kw)
    check(f"T2 v2 {n}: the same writes as nouveau's; status 0", wl(gv) == wl(go) and rv["d1"] == VER,
          f"data1 {rv['d1']:#x}, pause {ro['d0']} -> {rv['d0']} ns")
fc, g, r = run(v_img, up)
g36 = gap(g, (0x132020, 0x20030001), (0x132028, 0xf0000000))
check("T2b v2 up: the refpll wait ends at lock", 8000 <= g36 < 12000, f"op35->op37 {g36} ns")

# 3. first timed-out wait kept and returned (plain WAIT still goes on, as before)
offs = E.offsets(up)
fc, g, r = run(v_img, up, refpll_locks=False)
rec = record(fc, v_img)
check("T3 v2 up, refpll never locks, plain WAIT: carries on (same writes), the first timeout is op 36",
      wl(g) == script_writes(up) and r["d1"] == (offs[36] << 16 | VER | TIMEOUT) and rec["fail_addr"] == 0x137390
      and rec["fail_mask"] == 0x20000 and rec["fail_data"] == 0x20000 and rec["fail_last"] == 0x10001
      and rec["fail_time"] >= 64000,
      f"data1 {r['d1']:#x} (op 36 at +{offs[36]:#x}), last {rec['fail_last']:#x}, {rec['fail_time']} ns")

# 4. guarded up, every lock: the normal path only
fc, g, r = run(v_img, g_up)
rec = record(fc, v_img)
gofs = E.offsets(g_up)
check("T4 v2 guarded up, PLLs lock: the plain script's writes, COMMITTED, tail not run",
      wl(g) == script_writes(up) and r["d1"] == VER | COMMITTED and rec["commit_off"] == gofs[g_up.index(["commit"])],
      f"data1 {r['d1']:#x}, commit at +{rec['commit_off']:#x}")

tail_up = g_up[g_up.index(["abort"]) + 1:]
for lost, op, kw in (("refpll", 36, dict(refpll_locks=False)), ("MPLL", 41, dict(mpll_locks=False))):
    fc, g, r = run(v_img, g_up, **kw)
    gi = [i for i, o in enumerate(g_up) if o[0] == "waitr"][0 if op == 36 else 1]
    want = script_writes(up[:op]) + script_writes(tail_up)
    mux = [v for a, v in wl(g) if a == 0x1373f4]
    flags = TIMEOUT | ABORTED | (TAIL_FAIL if lost == "refpll" else 0)   # a dead refpll fails the tail's wait too
    check(f"T5 v2 guarded up, {lost} never locks: ops 1-{op - 1}, then the tail; MEM_SEL never on the MPLL",
          wl(g) == want and r["d1"] == (gofs[gi] << 16 | VER | flags) and 0x1112 not in mux and 0x12 not in mux
          and mux[-1] == 0x1111 and fc.io[0x7c0] & 4 == 0,
          f"data1 {r['d1']:#x}, MEM_SEL writes {[hex(x) for x in mux]}, FB unpaused {fc.io[0x7c0] & 4 == 0}")

fc, g, r = run(v_img, g_down, mpll_on=True, refpll_locks=False)
tail_down = g_down[g_down.index(["abort"]) + 1:]
mux = [v for a, v in wl(g) if a == 0x1373f4]
check("T6 v2 guarded down, refpll never locks: ops 1-33, then the tail; tail's own refpll wait fails too",
      wl(g) == script_writes(down[:34]) + script_writes(tail_down)
      and r["d1"] & 0xff == TIMEOUT | ABORTED | TAIL_FAIL and mux[-1] == 0x12 and fc.io[0x7c0] & 4 == 0,
      f"data1 {r['d1']:#x}, last MEM_SEL {mux[-1]:#x}, FB unpaused {fc.io[0x7c0] & 4 == 0}")

# 7-11: synthetic scripts on scratch registers
W = lambda bit: ["waitr", 0x137390, bit, bit, 64000]
s = [["enter"], ["wr32", 0x10a040, 1], ["commit"], ["wr32", 0x10a044, 2], W(0x40), ["wr32", 0x10a044, 3],
     ["leave"], ["abort"], ["wr32", 0x10a040, 0xdead], ["leave"]]
fc, g, r = run(v_img, s)
check("T7 WAITR after COMMIT times out: LATE_FAIL, carries on to LEAVE, tail not run",
      wl(g) == [(0x10a040, 1), (0x10a044, 2), (0x10a044, 3)] and r["d1"] & 0xff == TIMEOUT | LATE | COMMITTED,
      f"data1 {r['d1']:#x}")
s = [["enter"], ["wr32", 0x10a040, 1], W(0x40), ["commit"], ["wr32", 0x10a044, 2], ["leave"]]
fc, g, r = run(v_img, s)
check("T8 WAITR before COMMIT with no ABORT mark: NO_TAIL, stops, FB still paused and reported",
      wl(g) == [(0x10a040, 1)] and r["d1"] & 0xff == TIMEOUT | ABORTED | NO_TAIL | FB_PAUSED and fc.io[0x7c0] & 4,
      f"data1 {r['d1']:#x}")
for bad in (0, 11, 0xffff):
    s = [["enter"], ["wr32", 0x10a040, 1], ["op", bad, 7, 7], ["wr32", 0x10a044, 2], ["leave"]]
    fc, g, r = run(v_img, s)
    rec = record(fc, v_img)
    check(f"T9 opcode {bad}: BAD_OP, stops at it, its offset kept, FB still paused and reported",
          wl(g) == [(0x10a040, 1)] and r["d1"] & 0xff == BAD_OP | FB_PAUSED and rec["bad_off"] == E.offsets(s)[2],
          f"data1 {r['d1']:#x}, bad at +{rec['bad_off']:#x}")
s = [["enter"], ["wr32", 0x10a040, 1], ["op", 11, 7, 7], ["wr32", 0x10a044, 2], ["leave"]]
try:
    fc, g, r = run(o_img, s)
    check("T9b orig, opcode 11: no bounds check (control)", False, f"returned, data1 {r['d1']:#x}")
except Exception as e:
    check("T9b orig, opcode 11: no bounds check, it calls through the word after the table (control)", True,
          f"{type(e).__name__}: {str(e)[:70]}")
s = [["wr32", 0x10a040, 1], ["delay", 1000]]
fc, g, r = run(v_img, s)
check("T10 a script without ENTER/LEAVE reports 0 ns (nouveau's reported the last pause's)", r["d0"] == 0,
      f"data0 {r['d0']}")
fc, g, r = run(v_img, up)
fc2 = E.Falcon(v_img, E.Gpu())
fc2.dmem[:] = fc.dmem
fc2.r[12], fc2.r[14], fc2.r[13] = 2, 0x54534f48, 0
fc2.run(v_img.syms["memx_info"])
i = fc2.sent[-1]
check("T11 MEMX_INFO_STATUS gives the record", i["d0"] == v_img.syms["memx_status"] and i["d1"] == 48,
      f"record at {i['d0']:#x}, {i['d1']} bytes")
buf = v_img.syms["memx_data_tail"] - v_img.syms["memx_data_head"]
check("T12 the guarded scripts fit the PMU's script buffer",
      len(E.pack(g_up)) * 4 <= buf and len(E.pack(g_down)) * 4 <= buf,
      f"up {len(E.pack(g_up)) * 4} B, down {len(E.pack(g_down)) * 4} B, buffer {buf} B")

# 13. the host side: stage-time checks, the commit op at Submitted, and the reply read back to op numbers
import memx_reply as R
st_up, st_down = R.staged(g_up), R.staged(g_down)
check("T13a staged: the commit op is the first MEM_SEL write after the last lock wait",
      g_up[st_up["commit_op"]] == ["wr32", 0x1373f4, 0x1110] and g_down[st_down["commit_op"]] == ["wr32", 0x1373f4, 0x11100]
      and R.staged(up)["commit_op"] is None,
      f"up {st_up}, down {st_down}")
bad = 0
for s in ([["enter"], W(0x40), ["leave"]], [["enter"], ["commit"], ["leave"], ["abort"], ["enter"], ["leave"]],
          [["abort"], ["commit"]], [["enter"], W(0x40), ["commit"], ["leave"], ["abort"]]):
    try:
        R.validate(s)
    except ValueError:
        bad += 1
check("T13b validate refuses a guard with no tail, a tail that enters, ABORT before COMMIT, a tail without LEAVE",
      bad == 4, f"{bad} of 4 refused")
cases = []
for kw, ops, want in ((dict(), g_up, (None, None, True)), (dict(refpll_locks=False), g_up, (36, "failed", False)),
                      (dict(mpll_locks=False), g_up, (41, "completed", False)),
                      (dict(mpll_on=True, refpll_locks=False), g_down, (34, "failed", False))):
    fc, g, r = run(v_img, ops, **kw)
    d = R.decode(r["d0"], r["d1"], ops)
    cases.append((d["failed_op"], d["exit"], d["committed"]) == want)
    print("    ", kw, {k: d[k] for k in ("failed_op", "exit", "committed", "status")})
check("T13c decode: failed op in script numbering (< commit op = skip), exit completed/failed", all(cases), cases)
# 14. the reply version (h4rm0n1c, #245, 10 Dec 20:48Z): every v2 EXEC reply carries 2 in data1 bits 8-15, and the
# host decoder reads nouveau's replies (raw NV_PPWR_INPUT) and the incident's pause reply as unidentified
vers = sorted({(d >> 8) & 0xff for d in v2_d1})
check("T14a every v2 EXEC reply in this run carries version 2 in data1 bits 8-15", vers == [2] and len(v2_d1) >= 20,
      f"{len(v2_d1)} replies, versions seen {vers}")
fc, g, r = run(o_img, up)
dn, di = R.decode(r["d0"], r["d1"], up), R.decode(20352, 0x03f0fc08, up)
check("T14b nouveau's reply and the 10 Dec incident's (data1 0x03f0fc08) decode as unidentified",
      dn["identified"] is False and dn["exit"] == "unknown" and di["identified"] is False,
      f"orig data1 {r['d1']:#x} version {dn['version']:#x}; incident version {di['version']:#x}")
print(f"{'ALL PASS' if not fails else f'{fails} FAILED'}")
sys.exit(1 if fails else 0)
