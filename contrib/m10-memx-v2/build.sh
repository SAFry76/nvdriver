#!/bin/bash
# build.sh: assemble nouveau's GK208 PMU image (gk208.fuc5 -> gk208.fuc5.h), optionally with our memx.fuc/os.h.
# 10 Dec 2026, Hades·Opus5.5. Proven 10 Dec on Echidna: with nouveau's sources unchanged (linux v7.4-rc5 = v6.8 for
# these files) the output's code and data words equal nouveau's shipped gk208.fuc5.h word for word.
# Usage: build.sh SRC_FUC_DIR OUT_DIR [OVERLAY_DIR]   (OVERLAY_DIR's memx.fuc and os.h replace the originals)
# Needs envyas (envytools f102b823, built at echidna:/var/tmp/nvdriver-test/memx/envytools/build/envydis/envyas) and cpp.
set -euo pipefail
SRC=$1 OUT=$2 OV=${3:-}
# default: the envytools build beside this script's folder (on Echidna, memx/v2src/ and memx/envytools/)
ENVYAS=${ENVYAS:-$(cd "$(dirname "$0")/.." && pwd)/envytools/build/envydis/envyas}
rm -rf "$OUT"; mkdir -p "$OUT"; cp "$SRC"/* "$OUT"/
[ -n "$OV" ] && cp "$OV"/memx.fuc "$OV"/os.h "$OUT"/
cd "$OUT"
rm -f gk208.fuc5.h
# nouveau's macros put several instructions on one line, separated by "/*<newline>*/": keep comments through cpp
# (-CC), turn those into newlines, then drop the remaining C comments (envyas reads only // comments).
cpp -P -CC -nostdinc -I. gk208.fuc5 | python3 -c '
import re, sys
t = sys.stdin.read()
t = re.sub(r"/\*[ \t]*\n[ \t]*\*/", "\n", t)
t = re.sub(r"/\*.*?\*/", "", t, flags=re.S)
sys.stdout.write(t)' > gk208.pp
"$ENVYAS" -a -w -m fuc -V fuc5 -o gk208.fuc5.h gk208.pp
python3 - <<'EOF'
import re
t = open("gk208.fuc5.h").read()
for n in ("data", "code"):
    m = re.search(r"gk208_pmu_%s\[\]\s*=\s*\{(.*?)\};" % n, t, re.S)
    w = re.findall(r"0x[0-9a-f]{8}", re.sub(r"/\*.*?\*/", "", m.group(1), flags=re.S))
    print(f"{n}: {len(w)} words ({len(w) * 4} bytes)")
EOF
sha256sum gk208.fuc5.h
