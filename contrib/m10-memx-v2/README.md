# memx v2: the four memx items owed on #245 (10 Dec 2026, offline)

Nouveau's PMU memx executor (`memx.fuc`, `os.h`; MIT, Ben Skeggs, Red Hat) changed for the M10's memory switch, as agreed with h4rm0n1c on #245 (01:53Z ask, our 08:46Z yes, their 09:37Z split). Nothing here has run on a GPU.

## This folder

Shared for h4rm0n1c on #245 (10 Dec 2026): the v2 sources, the emulator harness with its 34 checks and their log (`test-run.txt`), and [`incident-2026-12-10/`](incident-2026-12-10/README.md). Not for merge. `memx.fuc` and `os.h` keep nouveau's MIT notice (`orig/` holds the unchanged copies); the rest is MIT, as this repository. `memx-up-*.json` and `memx-down-*.json` are the stock driver's register writes for the M10's mt4 memory switch, as captured; no VBIOS image is included.

## What changed (`diff -u orig/memx.fuc memx.fuc`: 239 lines; `os.h`: 18)

- **`WAIT` applies its mask.** Nouveau's `wait` (kernel.fuc) reads through `rd32`, which returns the value in `$r13`, where the mask was held, so the test was `value == data` (*seen* in the assembled image at `0x7d`–`0x88`: `lcall rd32; mov $r10 $r13; and $r10 $r13; cmp $r10 $r12`). Every nouveau PMU build takes this path (`NVKM_FALCON_MMIO_UAS` is commented out in all four). On die 3 `0x137390` reads `0x00030001`/`0x00030003` (153 of 153 reads, 7–9 Dec), so the mt4 lock waits (`== 0x20000`, `== 0x2`) cannot match: *inferred* that both ran to their 64 µs timeout on every switch.
- **First timed-out wait kept and returned.** Record at `MEMX_INFO_STATUS` (`0x3f0`, 48 B): status, offset, address, mask, data, last value (unmasked), elapsed ns, commit offset, bad-op offset, `PPWR_INPUT`, exec count, head. EXEC reply: data0 unchanged (ENTER→LEAVE ns; 0 without ENTER/LEAVE); data1 = first timeout's packet offset << 16 | reply version << 8 | status.
- **Guarded commit:** `WAITR` (8), `COMMIT` (9), `ABORT` (10). `WAITR` timing out before `COMMIT`: skip to the ops after `ABORT` (the tail). After `COMMIT`: `LATE_FAIL`, carry on. In the tail: `TAIL_FAIL`, carry on. No `ABORT` mark: `NO_TAIL`, stop. Normal path reaching `ABORT`: end.
- **Opcode bounds:** an opcode outside 1..10 stops with `BAD_OP` (nouveau calls through the word after the table).
- Status bits (`os.h`): `TIMEOUT 1, ABORTED 2, LATE_FAIL 4, COMMITTED 8, NO_TAIL 0x10, TAIL_FAIL 0x20, BAD_OP 0x40, FB_PAUSED 0x80` (FB_PAUSE still set at the reply).
- **Reply version** (11 Dec, h4rm0n1c's ask on #245): data1 bits 8–15 = 2 (`MEMX_REPLY_V2`) on every EXEC reply. nouveau's image sends the raw `NV_PPWR_INPUT` in data1, so its bits 8–15 can hold anything: identify the image by its hash at load and read the version as a cross-check.

## Per-script table ([`m10-script-table.json`](m10-script-table.json), made by [`guard.py`](guard.py))

| script (mt4) | required waits | commit point | tail | non-sensing waits |
|---|---|---|---|---|
| up P8→P0, 102 ops | 36 refpll, 41 MPLL | before 42 | `0x10fd40`=0; down ops 26–90; `0x10f800`=4 (*inferred*); LEAVE; down 92 | 77, 78, 94, 95 |
| down P0→P8, 93 ops | 34 refpll | before 36 | `0x10fd40`=32; up ops 29–99; LEAVE; up 101 | 87, 88 |
| retrain P8, 53 ops | none | none | none | 47, 48 |

Commit point = the first `MEM_SEL` (`0x1373f4`) write after the last required wait. Each tail is the other stock script's second half from where it switches its PLLs off, because an aborted switch is in the state that half starts from (DRAM in self-refresh, mux parked). The down script switches its old source (MPLL) off at op 26, before its only required wait, so its tail relocks both PLLs. Tail values are stock's own (mt4) except `0x10f800`=4, which no capture shows at a fresh-boot P8.

## Host side ([`memx_reply.py`](memx_reply.py), not wired into `pmu_memx.py`)

`validate` refuses a `WAITR` before the commit with no tail, a tail that enters a pause or doesn't leave once, and `ABORT` before `COMMIT`. `staged` returns the commit op (for h4rm0n1c's `Submitted`). `decode` maps a reply onto the staged script's op numbers and the exit path: `completed` (ABORTED; no TAIL_FAIL, NO_TAIL or FB_PAUSED), `failed` (any of those), none (no skip). No reply = the owner's unknown (LEAVE's handshake still has no bound). A reply whose version isn't 2 is unidentified: `exit` `unknown`, nothing else read.

## Proof (offline): [`test-run.txt`](test-run.txt), 34 of 34

[`fucemu.py`](fucemu.py) executes the assembled bytes (decoded by envydis) of `memx_exec`, its handlers and the kernel's `rd32`/`wr32`/`nsec`, against a modelled bus where `0x137390` follows the PLL enables (lock after 8 µs; resting bits 0 and 16 as die 3 reads). Unimplemented instructions raise. [`test_memx_v2.py`](test_memx_v2.py):
- nouveau's image: every write of all four scripts, in order; both lock waits run 64.9 µs though the PLLs lock at 8 µs; even with only lock bits in `0x137390`, the MPLL wait can't pass (bit 17 set by then).
- v2: the same writes as nouveau's on all four scripts, status 0, waits end at lock; the first-timeout record; guarded up with refpll or MPLL dead (ops before the wait, then the tail, `MEM_SEL` never on the MPLL, FB unpaused); guarded down with refpll dead (tail relocks, `TAIL_FAIL` since the refpll stays dead); LATE_FAIL, NO_TAIL, BAD_OP (0, 11, 0xffff); INFO_STATUS; buffer fit (1,556 / 1,524 of 2,048 B); host decode; the reply version on all 25 v2 EXEC replies of the run, and nouveau's reply and the 10 Dec incident's (`0x03f0fc08`) read as unidentified.
- Times in the emulator are rough (3 ns an instruction, 0.6 µs an MMIO access) and are not a claim about the hardware.

## Build ([`build.sh`](build.sh))

envytools `f102b823` built on Echidna (`echidna:/var/tmp/nvdriver-test/memx/envytools/build/envydis/envyas`; apt `flex bison libxml2-dev pkg-config`). `cpp -P -CC`, then `/*<newline>*/` → newline and C comments dropped, then `envyas -a -w -m fuc -V fuc5`. Unchanged sources → nouveau's shipped `gk208.fuc5.h`, code and data word for word (only its `static`/SPDX header line differs). v2: code 3,328 B (was 2,816), data 3,584 B; [`gk208.fuc5.h-v2`](gk208.fuc5.h-v2) sha256 `383d27ff…` (11 Dec, with the reply version; 10 Dec's without it was `1237e6f8…`). Record fields past DMEM `0x3fc` use nouveau's `ld()`/`st()` macros (the `$r0`+offset form stops at `0x3fc`).

## Open

- Not on hardware. A reading that would turn the always-timeout from inferred to seen: nouveau's image, ENTER + one lock WAIT + LEAVE, no writes; the reply's pause is ~64 µs if the mask is ignored.
- `0x10f800`'s entry value at a fresh-boot P8 (a read-only read).
- LEAVE/ENTER's FB-pause handshakes are still unbounded.
- The mask bug is nouveau's too (every PMU build): a lead for the nouveau list, not raised.
