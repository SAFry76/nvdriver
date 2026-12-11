#!/usr/bin/env python3
"""memx_reply.py: the host side of memx v2 for #245: stage-time checks and the commit op, and reading a reply.

10 Dec 2026, Hades·Opus5.5. Offline: not wired into pmu_memx.py (the deployed executor) yet.
Op numbers are indices into the staged script (the list of ops the host packs), so the commit op and a failed
op compare directly: failed_op < commit_op means the guard fired before the commit point.
"""
from fucemu import offsets

STATUS = {0x0001: "TIMEOUT", 0x0002: "ABORTED", 0x0004: "LATE_FAIL", 0x0008: "COMMITTED", 0x0010: "NO_TAIL",
          0x0020: "TAIL_FAIL", 0x0040: "BAD_OP", 0x0080: "FB_PAUSED"}
REPLY_VERSION = 2   # data1 bits 8-15 on every v2 EXEC reply (os.h MEMX_REPLY_V2); 11 Dec


def validate(ops):
    """Refuse a script the executor could only stop in the middle of: a WAITR before the commit needs a tail."""
    names = [o[0] for o in ops]
    for n in names:
        if n not in ("enter", "leave", "wr32", "wait", "delay", "waitr", "commit", "abort"):
            raise ValueError(f"unknown op {n}")
    if names.count("commit") > 1 or names.count("abort") > 1:
        raise ValueError("at most one COMMIT and one ABORT")
    c = names.index("commit") if "commit" in names else None
    a = names.index("abort") if "abort" in names else None
    if a is not None and c is not None and a < c:
        raise ValueError("ABORT before COMMIT: the tail would follow the commit")
    guarded = [i for i, n in enumerate(names) if n == "waitr" and (c is None or i < c) and (a is None or i < a)]
    if guarded and a is None:
        raise ValueError(f"WAITR at op {guarded[0]} before the commit point, and no ABORT tail to run")
    if guarded and c is None:
        raise ValueError("WAITR on the normal path needs a COMMIT mark")
    tail = names[a + 1:] if a is not None else []
    if a is not None and (tail.count("leave") != 1 or "enter" in tail):
        raise ValueError("the tail must leave the FB pause exactly once and not enter one")
    return True


def staged(ops):
    """What `prepare` reports with the Submitted event: the commit op (the op after the COMMIT mark), or None."""
    validate(ops)
    names = [o[0] for o in ops]
    return {"commit_op": names.index("commit") + 1 if "commit" in names else None,
            "abort_op": names.index("abort") if "abort" in names else None}


def decode(d0, d1, ops):
    """An EXEC reply, read against the staged script. `exit` answers h4rm0n1c's question (#245, 10 Dec 10:19Z):
    'completed' the tail ran to its LEAVE with no failed wait and the FB is unpaused; 'failed' it didn't; None
    when no skip happened (the normal path ran, read `status`). No reply at all is the owner's 'unknown'.
    A reply whose bits 8-15 aren't REPLY_VERSION is unidentified: exit 'unknown', nothing else read (11 Dec)."""
    st, ver, off = d1 & 0xff, (d1 >> 8) & 0xff, d1 >> 16
    if ver != REPLY_VERSION:   # nouveau's image (raw NV_PPWR_INPUT) or another format: not ours to read
        return {"pause_ns": d0, "identified": False, "version": ver, "status": None, "failed_op": None,
                "exit": "unknown", "committed": None, "stopped": None, "fb_paused": None}
    flags = [n for b, n in STATUS.items() if st & b]
    failed_op = None
    if st & 0x0001:
        offs = offsets(ops)
        hits = [i for i, (o, x) in enumerate(zip(ops, offs)) if x == off and o[0] in ("wait", "waitr")]
        if len(hits) != 1:
            raise ValueError(f"reply offset {off:#x} names no single wait in the staged script")
        failed_op = hits[0]
    exit_ = None
    if st & 0x0002:
        exit_ = "failed" if st & (0x0010 | 0x0020 | 0x0080) else "completed"
    return {"pause_ns": d0, "identified": True, "version": ver, "status": flags, "failed_op": failed_op, "exit": exit_,
            "committed": bool(st & 0x0008), "stopped": bool(st & (0x0010 | 0x0040)),
            "fb_paused": bool(st & 0x0080)}
