#!/usr/bin/env python3
"""guard.py: the M10's three mt4 memx scripts with #245's guarded commit, and the per-script table.

10 Dec 2026, Hades·Opus5.5. Input: the mt4 scripts (stock 580.178.04's own memx programs, captured 9 Dec on die 3,
reports/echidna-m10-2026-12-09/memx-*-mt4.json). Output: guarded scripts for memx v2 (WAITR/COMMIT/ABORT) and
m10-script-table.json. Every op index this file names is checked against the script's content first, so a
different capture fails here instead of producing a wrong guard.

The rules, per script:
- A required wait (WAITR) is a PLL lock wait on 0x137390: bit 17 the refpll, bit 1 the MPLL.
- The commit point is the first MEM_SEL (0x1373f4) write after the last required wait: from there the memory
  clock mux moves onto the new source. Before it, DRAM is in self-refresh with the mux parked, and the entry
  state can be put back by register writes.
- The tail (after ABORT) puts the entry state back. It is the other stock script's second half, from where that
  script switches its PLLs off: an up aborted before its commit is in the state the down reaches after its own
  ops 23-25 (mux parked, DRAM in self-refresh), and the down's ops from 26 on bring that state to P8. The same
  holds the other way. Plus the registers the entry side wrote that the other script's half doesn't put back.
- Training waits on 0x110974/0x111974 are non-sensing on the M10 (they read 0 in every state, die 3, 9 Dec).
"""
import json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "..", "echidna-m10-2026-12-09")


def load(name):
    return json.load(open(os.path.join(SRC, name)))


def expect(ops, i, want):
    got = ops[i]
    if [got[0]] + [int(x) for x in got[1:]] != [want[0]] + [int(x) for x in want[1:]]:
        raise SystemExit(f"op {i} is {got}, expected {want}: not the 9 Dec mt4 capture")


def req(op):
    return ["waitr"] + op[1:]


def build():
    up, down, rt = load("memx-up-p8-p0-mt4.json"), load("memx-down-p0-p8-mt4.json"), \
        load("memx-down-p8-retrain-mt4.json")
    # the ops the guard leans on
    for i, w in ((0, ["enter"]), (21, ["wr32", 0x10fd40, 32]), (23, ["wr32", 0x10f800, 0]),
                 (29, ["wr32", 0x132020, 0x20030000]), (36, ["wait", 0x137390, 0x20000, 0x20000, 64000]),
                 (41, ["wait", 0x137390, 2, 2, 64000]), (42, ["wr32", 0x1373f4, 0x1110]),
                 (45, ["wr32", 0x1373f4, 0x1112]), (46, ["wr32", 0x1373f4, 0x12]),
                 (97, ["wr32", 0x10f800, 4]), (100, ["leave"]), (101, ["wr32", 0x10f200, 0x2cf1800])):
        expect(up, i, w)
    for i, w in ((0, ["enter"]), (17, ["wr32", 0x10fd40, 0]), (25, ["wr32", 0x1373f4, 0x1100]),
                 (26, ["wr32", 0x132000, 0x98030000]), (34, ["wait", 0x137390, 0x20000, 0x20000, 64000]),
                 (36, ["wr32", 0x1373f4, 0x11100]), (91, ["leave"]), (92, ["wr32", 0x10f200, 0x2cf9800])):
        expect(down, i, w)
    expect(rt, 0, ["enter"]); expect(rt, 51, ["leave"])
    nonsensing = lambda ops: [i for i, o in enumerate(ops) if o[0] == "wait" and o[1] in (0x110974, 0x111974)]

    # up (P8 -> P0): required waits 36 (refpll) and 41 (MPLL); commit before op 42
    tail_up = ([["wr32", 0x10fd40, 0]]            # up op 21 wrote 32; P8's 0 is stock's down op 17
               + [req(o) if (o[0] == "wait" and o[1] == 0x137390) else o for o in down[26:91]]
               + [["wr32", 0x10f800, 4]]          # up op 23 cleared it; 4 inferred (down never writes it)
               + [["leave"], down[92]])
    g_up = up[:36] + [req(up[36])] + up[37:41] + [req(up[41])] + [["commit"]] + up[42:] + [["abort"]] + tail_up
    # down (P0 -> P8): required wait 34 (refpll); commit before op 36
    tail_down = ([["wr32", 0x10fd40, 32]]          # down op 17 wrote 0; P0's 32 is stock's up op 21
                 + [req(o) if (o[0] == "wait" and o[1] == 0x137390) else o for o in up[29:100]]
                 + [["leave"], up[101]])
    g_down = down[:34] + [req(down[34])] + [down[35]] + [["commit"]] + down[36:] + [["abort"]] + tail_down
    # the guarded scripts must keep the plain script's normal path, op for op
    plain = lambda g: [["wait"] + o[1:] if o[0] == "waitr" else o for o in g[:g.index(["abort"])] if o[0] != "commit"]
    assert plain(g_up) == up and plain(g_down) == down
    table = {
        "source": "stock 580.178.04 memx programs captured on die 3, 9 Dec (mt4); op indices are the plain scripts'",
        "timeout_unit": "ns (falcon I/O 0x2c is PTIMER's TIME_LOW; envytools docs/hw/falcon/timer.rst)",
        "scripts": {
            "up-p8-p0": {
                "ops": len(up), "fb_pause": [0, 100],
                "required_waits": {"36": "refpll lock, 0x137390 bit 17, 64 us", "41": "MPLL lock, 0x137390 bit 1, 64 us"},
                "commit_before_op": 42, "commit_why": "first MEM_SEL write after the last lock wait; 42-46 move the mux to the MPLL (0x1373f4 0x1100 -> 0x12)",
                "state_at_abort": "DRAM in self-refresh (op 17), mux parked (0x1373f4 0x11100 at 36, 0x1100 at 41), refpll at P0 coefficients",
                "tail": "0x10fd40 = 0; down ops 26-90 (MPLL off, refpll back to P8 and its lock wait as WAITR, mux to 0x1111, P8 timings, self-refresh exit, refresh on, MR1/MR6, FBVREF GPIO, training); 0x10f800 = 4; LEAVE; down op 92",
                "tail_inferred": ["0x10f800 = 4 at P8: down never writes it and up op 97 sets 4; the entry value at a fresh boot is not read"],
                "nonsensing_waits": nonsensing(up)},
            "down-p0-p8": {
                "ops": len(down), "fb_pause": [0, 91],
                "required_waits": {"34": "refpll lock, 0x137390 bit 17, 64 us"},
                "commit_before_op": 36, "commit_why": "first MEM_SEL write after the lock wait; 36-41 move the mux onto the refpll path (0x11100 -> 0x1111)",
                "state_at_abort": "DRAM in self-refresh, MPLL off (op 26), mux parked (0x1100 at 25), refpll at P8 coefficients",
                "tail": "0x10fd40 = 32; up ops 29-99 (refpll to P0 and MPLL on, both lock waits as WAITR, mux to 0x12, P0 timings, self-refresh exit, training); LEAVE; up op 101",
                "tail_inferred": [],
                "note": "the old source (MPLL) is switched off at op 26, before the only required wait, so the tail must relock both PLLs",
                "nonsensing_waits": nonsensing(down)},
            "retrain-p8": {
                "ops": len(rt), "fb_pause": [0, 51],
                "required_waits": {}, "commit_before_op": None,
                "commit_why": "no PLL change and no sensing wait: nothing for a guard to check; a failure shows only in verify",
                "nonsensing_waits": nonsensing(rt)},
        },
    }
    return g_up, g_down, table


if __name__ == "__main__":
    g_up, g_down, table = build()
    out = sys.argv[1] if len(sys.argv) > 1 else HERE
    json.dump(g_up, open(os.path.join(out, "memx-up-p8-p0-mt4-g.json"), "w"), indent=0)
    json.dump(g_down, open(os.path.join(out, "memx-down-p0-p8-mt4-g.json"), "w"), indent=0)
    json.dump(table, open(os.path.join(out, "m10-script-table.json"), "w"), indent=1)
    print(f"up guarded: {len(g_up)} ops (tail {len(g_up) - g_up.index(['abort']) - 1}); "
          f"down guarded: {len(g_down)} ops (tail {len(g_down) - g_down.index(['abort']) - 1})")
