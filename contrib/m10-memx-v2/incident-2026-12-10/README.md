# The memx `WAIT` reading that took Echidna down (10 Dec 2026, 11:31Z)

What #245 calls "the incident". Everything here ran with **nouveau's shipped GM107 PMU image** (`gk208.fuc5.h`, code 2,816 B), not v2. *Seen* unless marked.

## Files

| file | what it is |
|---|---|
| `stepWT.sh` | the step script (host paths and netconsole addresses replaced by placeholders) |
| `pmu_memx.py` | the host-side submitter it called: packs the script, EXEC, then touches no BAR0 register for `--quiet-ms` (50) before polling the PMU→host ring |
| `run.log` | the script's own log; it ends at the `wait-a1` marker (later lines never reached disk) |
| `wait-a.json`, `wait-b.json` | the two scripts: ENTER, one `WAIT 0x137390 & 0x20000 == 0x20000` (b: `== 0x30001`), 64 µs, LEAVE; no writes |
| `probe-first.txt` | the first RM round trip after insmod (namespace plan and result) |
| `netconsole.log` | the kernel log from the stock driver's unload (11:31:15Z) to the last line received (11:31:26.048Z) |

## Sequence (die 3, `0000:08:00.0`, under `nvidia_rs`; dies `05`–`07` on stock `nvidia`)

- 11:31:17.764Z insmod; first probe round trip equal.
- 11:31:22.508Z PMU loaded (DMEM and IMEM read back, 0 words differ).
- 11:31:22.590Z a 3-op pause script (ENTER, LEAVE): reply 20,352 ns on the PMU, received 50.04 ms after EXEC. `0x137390` then read `0x00030001`.
- 11:31:22.730Z `wait-a1` submitted.
- 11:31:22.857Z (127 ms later) `pcieport 0000:00:03.0` Uncorrectable (Non-Fatal) `[14] CmpltTO`; AER "can't recover" on all four dies, repeating about every 70 ms until the last line at 11:31:26.048Z.
- No ping, SSH or node_exporter afterwards. Back at 11:53Z after an AC cycle.

## Not captured

No PMU state after `wait-a1`: the host was down before anything read it. The last PMU state on record is the `after:` line of the pause script in `run.log`.

## Inferred, not measured

The PMU never reached LEAVE, and the host's poll after the 50 ms quiet window read BAR0 while ENTER's pause still blocked the GPU. Why the PMU stayed in the pause is not known. The only difference from the eleven up-scripts that passed is a PRI read of `0x137390` as the first op after ENTER; that was not tested.
