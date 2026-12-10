#!/bin/bash
# stepWT.sh: does nouveau's memx WAIT apply its mask? Read-only, on die 3 under nvidia_rs, nouveau's unchanged image
# (the one every route-A run used). Inside an FB pause, no register writes: A waits for 0x137390 & 0x20000 == 0x20000
# (64 us if the mask is ignored, as 0x137390 also has bits 0 and 16 set); B waits for 0x137390 & 0x20000 == the full
# value read just before (at once if the mask is ignored, 64 us if it is applied). Each twice, then the pause control.
# A copy of stepMC.sh's pause path (same load, restore trap and stop lines). Usage (root, Echidna): stepWT.sh <tag>
# Hades·Opus5.5, 10 Dec 2026, for #245.
set -u
TAG=${1:?tag}; MODE=${MODE:-pause}
BDF=0000:08:00.0; W=/var/tmp/nvdriver-test; ND=${ND:-$W/d1209-m31}; X=$W/d1209; O=$X/step-$TAG
L="python3 $ND/tools/rmapi_namespace_launcher.py --gpu-node 0=/dev/nvidia-rs-rmapi-gpu0 --bdf 0=$BDF"
PM="python3 $X/pmu_memx.py --bdf $BDF --image $X/gk208.fuc5.h"
MS="python3 $X/memseq.py --bdf $BDF --confirm $BDF"
MR="python3 $X/mclk_read.py --bdf $BDF --out $O"
G="python3 $W/d1207/gpcclk2.py $BDF"; WORDS="--words $W/d1207/stepA-die3/die3-words.json"; SW="${SW:---lockorder 798 --p2 on --div28 after}"
LS=$HOME/src/llama.cpp/build/bin/llama-server; MODEL=$HOME/models/Hermes-3-Llama-3.1-8B.Q4_K_M.gguf
SARGS="-m $MODEL -c 4096 -ngl 999 --flash-attn off -np 1 -b 512 -ub 512 --no-webui --offline --jinja --seed 42 --host 127.0.0.1 --port 8093"
mkdir -p "$O"; exec > >(tee "$O/run.log") 2>&1
say() { echo "== $* $(date -u +%H:%M:%S.%N | cut -c1-12)Z"; echo "d1209$TAG: $*" > /dev/kmsg; sync; }
drv() { local l=/sys/bus/pci/devices/$BDF/driver; [ -e "$l" ] && basename "$(readlink -f "$l")"; }
bad() { dmesg | sed -n "/d1209$TAG: insmod/,\$p" | grep -E "NVRM: Xid|DMAR: \[" | head -3; }
memsel() { $MS state 2>/dev/null | head -1 | python3 -c 'import json,sys; print(json.load(sys.stdin)["MEM_SEL"])'; }
snap() { $MR snap --tag "$1" | tail -1; python3 - "$O/snap_$1.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1])); flat = {}
def walk(x, p=""):
    if isinstance(x, dict):
        for k, v in x.items(): walk(v, f"{p}/{k}")
    else: flat[p] = x
walk(d); badv = {k: v for k, v in flat.items() if isinstance(v, str) and (v.startswith("0xbadf") or v == "0xffffffff") and "pmask" not in k and "10ac08" not in k and "022554" not in k}
print(f"snapshot {sys.argv[1].split('/')[-1]}: {len(badv)} bad reads", dict(list(badv.items())[:6]))
PY
}
ask() { python3 - "$1" "$O/llama-$1.json" <<'PY'
import json, sys, time, urllib.request
tag, out = sys.argv[1], sys.argv[2]
base = "http://127.0.0.1:8093"
ref = "- The PCIe BAR1 aperture is a region of memory mapped by the GPU to access system memory directly.\n- It allows the GPU to quickly transfer data between its own memory and the system's main memory.\n- The aperture enables faster GPU performance by reducing the need for CPU involvement in memory transfers."
p1 = "In exactly three bullet points, explain what a GPU's PCIe BAR1 aperture is for. Be concise."
para = ("A graphics processor talks to the host over PCI Express. The host maps the card's registers through one window, "
        "its memory through another, and the driver programs page tables so that each process sees its own address space. ")
p2 = "Read the following notes, then summarise them in one sentence.\n\n" + para * 12
res = {}
for name, prompt, mx in (("p1_short", p1, 256), ("p2_long", p2, 32)):
    body = json.dumps({"messages": [{"role": "user", "content": prompt}], "temperature": 0, "seed": 42, "max_tokens": mx,
                       "stream": False, "cache_prompt": False}).encode()
    t = time.time()
    r = json.loads(urllib.request.urlopen(urllib.request.Request(base + "/v1/chat/completions", data=body,
                   headers={"Content-Type": "application/json"}), timeout=600).read())
    tm = r.get("timings", {})
    res[name] = {"wall_s": round(time.time() - t, 2), "prompt_n": tm.get("prompt_n"), "pp": tm.get("prompt_per_second"),
                 "predicted_n": tm.get("predicted_n"), "tg": tm.get("predicted_per_second"),
                 "content": r["choices"][0]["message"].get("content")}
    if name == "p1_short":
        res[name]["exact_vs_stock"] = res[name]["content"] == ref
json.dump(res, open(out, "w"), indent=1)
for k, v in res.items():
    print(f"LLAMA {tag} {k}: prompt_n={v['prompt_n']} pp={v['pp']:.2f} tg={v['tg']:.2f} wall={v['wall_s']}s"
          + (f" exact_vs_stock={v['exact_vs_stock']}" if 'exact_vs_stock' in v else ""), flush=True)
PY
}
mb() { timeout -k 5 300 $L -- python3 $W/d1207/gpu_microbench.py 2>/dev/null | tail -1 > "$O/mb-$1.json"; echo "mb rc=${PIPESTATUS[0]}"
  python3 -c "import json;d=json.load(open('$O/mb-$1.json'));print('MB $1 spin',[s['MHz_by_host'] for s in d['spin']],'fma',d['fma']['GFLOPS'],'bw',[b['GBps'] for b in d['bw']],'pg',[(p['stride'],p['Mreads_per_s']) for p in d['pg']])"; }
correct() { timeout -k 5 60 $L -- python3 -u "$W/cuda_probe.py" > "$O/probe-$1.txt" 2>&1; echo "probe $1 rc=$? $(tail -1 "$O/probe-$1.txt" | grep -o 'roundtrip_equal=[A-Za-z]*')"
  timeout -k 5 60 $L -- python3 -u "$W/cuda_kernel.py" > "$O/kernel-$1.txt" 2>&1; echo "kernel $1 rc=$? $(grep -o 'bad_fill=[0-9]* bad_twice=[0-9]*' "$O/kernel-$1.txt")"
  timeout -k 5 300 $L -- python3 -u "$W/cuda_vram.py" > "$O/vram-$1.txt" 2>&1; echo "vram $1 rc=$? $(tail -n 1 "$O/vram-$1.txt" | cut -c1-200)"; }
# mx NAME SCRIPT [flags]: one memx exec. No reply or any failure = abandoned (10 Dec, after h4rm0n1c's #245 sketch):
# no clock or voltage write follows it, and the exit trap gives the die to stock, whose init reloads the PMU.
mx() { local n=$1; shift; timeout -k 5 30 $PM exec "$@"; local r=$?; echo "$n exec rc=$r"; [ $r = 0 ] || ABANDONED=1; return $r; }
down() { say down; $MS down-pre > "$O/down-pre.jsonl"; mx down $X/memx-down-p0-p8-mt4.json --allow-pause --allow-regs || return 1
  $MS down-pre > "$O/retrain-pre.jsonl"; mx retrain $X/memx-down-p8-retrain-mt4.json --allow-pause --allow-regs || return 1
  $MS down-post > "$O/down-post.jsonl"; echo "MEM_SEL after down: $(memsel)"; UP=0; }
UP=0; GUP=0; RS=; ABANDONED=0
restore() {
  say restore
  [ -n "$RS" ] && { kill -TERM "$RS" 2>/dev/null; for i in $(seq 30); do kill -0 "$RS" 2>/dev/null || break; sleep 1; done; echo "server stopped"; }
  [ "$ABANDONED" = 1 ] && echo "memx switch abandoned: no clock writes; die 3 goes to stock as it is"
  [ "$ABANDONED" = 0 ] && [ "$GUP" = 1 ] && { $G down $WORDS $SW > "$O/gpc-down-trap.jsonl" 2>&1; echo "trap gpc down rc=$?"; GUP=0; }
  [ "$ABANDONED" = 0 ] && [ "$UP" = 1 ] && [ "$(memsel)" = 0x00000012 ] && down
  snap end
  [ "$(drv)" = nvidia_rs ] && { timeout -k 5 90 sh -c "echo $BDF > /sys/bus/pci/drivers/nvidia_rs/unbind"; echo "unbind rc=$?"; }
  lsmod | grep -q '^nvidia_rs ' && { rmmod nvidia_rs; echo "rmmod rc=$?"; }
  python3 "$ND/tools/gpu_binding.py" restore "$BDF" | python3 -c 'import json,sys; r=json.load(sys.stdin); print("restore passed:", r.get("passed"))'
  rm -rf /lib/firmware/nvidia-rs; modprobe nvidia_drm; modprobe nvidia_uvm
  systemctl start nvidia-persistenced nvidia_gpu_exporter m10-fanctl; sleep 2
  IDX=$($X/d3idx.sh)
  if [ "$IDX" != none ]; then ( export CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES=$IDX; timeout -k 5 30 python3 -u "$W/cuda_probe.py" | tail -1 )
  else echo "die 3 not on stock: stepRP"; [ "$(drv)" = nvidia ] && echo "$BDF" > /sys/bus/pci/drivers/nvidia/unbind; bash $X/stepRP.sh "${TAG}rp" > /dev/null 2>&1; tail -6 "$X/step-${TAG}rp/run.log"; fi
  dmesg | sed -n "/d1209$TAG: arm/,\$p" > "$O/dmesg.log"; dmesg -n 4
  echo "Xid/DMAR since arm: $(grep -c -E 'NVRM: Xid|DMAR: \[' "$O/dmesg.log")"; say done
}
stop() { echo "STOP: $*"; exit 3; }
aer() { cat /sys/bus/pci/devices/0000:00:03.0/aer_dev_correctable /sys/bus/pci/devices/0000:03:00.0/aer_dev_correctable | awk '/TOTAL/{s+=$2} END{print s}'; }
A0=$(aer); T0=$(date +%s)
aerchk() { local a=$(aer) t=$(date +%s); local r=$(( (a - A0) * 60 / (t - T0 + 1) )); echo "AER since arm: $((a - A0)) in $((t - T0)) s (${r}/min)"; [ "$r" -le 10 ] || stop "AER rate ${r}/min"; }
say arm
echo "mode=$MODE sw='$SW' gpcclk2=$(md5sum $W/d1207/gpcclk2.py | cut -c1-12) tree=$ND ko=$(sha256sum $ND/kernel-open/nvidia_rs.ko | cut -c1-16) pm=$(md5sum $X/pmu_memx.py | cut -c1-12) ms=$(md5sum $X/memseq.py | cut -c1-12)"
lsmod | grep -q ^netconsole || modprobe netconsole netconsole=6666@<target-ip>/<iface>,6666@<logger-ip>/<logger-mac>; dmesg -n 7
[ "$(drv)" = nvidia ] || stop "die 3 is not on stock"
systemctl stop nvidia_gpu_exporter m10-fanctl nvidia-persistenced; sleep 2
trap restore EXIT
rmmod nvidia_uvm nvidia_drm nvidia_modeset 2>/dev/null || true
rm -rf /lib/firmware/nvidia-rs; install -d -m 0755 /lib/firmware/nvidia-rs/580.178.04
install -m 0644 "$ND/target/firmware/nvidia-rs/580.178.04/gm20x.fw" /lib/firmware/nvidia-rs/580.178.04/ || { echo "STOP: no gm20x.fw in $ND/target/firmware: copy the pack in first"; exit 3; }
python3 "$ND/tools/gpu_binding.py" release "$BDF" | python3 -c 'import json,sys; r=json.load(sys.stdin); print("release passed:", r.get("passed"))'
say insmod
insmod "$ND/kernel-open/nvidia_rs.ko" pci_target="$BDF" runtime_engines=1 enable_resizable_bar=0 nvlink=0 v100_hbm_ndiv=0 v100_p0_gpc_ndiv=0 driver_version=580.178.04
echo "insmod rc=$?"; sleep 4
timeout -k 5 60 $L -- python3 -u "$W/cuda_probe.py" > "$O/probe-first.txt" 2>&1; echo "first probe rc=$? $(tail -1 "$O/probe-first.txt" | grep -o 'roundtrip_equal=[A-Za-z]*')"
snap rs-idle
say pmu-load; timeout -k 5 30 $PM load; [ $? = 0 ] || stop "PMU load"
say pause; mx pause $X/memx-pause-only.json --allow-pause || stop "pause exec"
R390() { python3 -c "import sys; sys.path.insert(0, '$X'); import pmu_memx as p; print(p.Bar('$BDF', False).rd(0x137390))"; }
V=$(R390); printf '0x137390 before the waits: %#010x\n' "$V"
echo '[["enter"], ["wait", 1258384, 131072, 131072, 64000], ["leave"]]' > "$O/wait-a.json"
echo "[[\"enter\"], [\"wait\", 1258384, 131072, $V, 64000], [\"leave\"]]" > "$O/wait-b.json"
for i in 1 2; do
  say wait-a$i; mx wait-a$i "$O/wait-a.json" --allow-pause || stop "wait-a exec"
  say wait-b$i; mx wait-b$i "$O/wait-b.json" --allow-pause || stop "wait-b exec"
done
printf '0x137390 after the waits: %#010x\n' "$(R390)"
say pause2; mx pause2 $X/memx-pause-only.json --allow-pause || stop "pause exec"
snap after-waits; [ -z "$(bad)" ] || stop "Xid/DMAR after waits: $(bad)"; aerchk
correct after-waits
exit 0
