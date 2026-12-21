#!/usr/bin/env bash
# build_after.sh OUT JOBS: build each denominator item at its fix commit (`after`).
# Every `after` differs from `before` only in the item's file (same toolchain and manifest), so the before build
# is copied with reflinks, the file is replaced by its `after` version, and Lake rebuilds it without network.
# Records number, toolchain, exit code and seconds only.
set -uo pipefail
F="${CORRIGENDA_ARCHIVE_ROOT:?Set the archive workspace root}/refuto-fc"
OUT=$1; JOBS=${2:-8}
mkdir -p "$F/items-after" "$F/logs-after"
box() { # host dir, command. Same sandbox as build.sh, network off.
  timeout -k 30 5400 bwrap --ro-bind / / --tmpfs /home --tmpfs /mnt --tmpfs /root --tmpfs /tmp --dev /dev --proc /proc --dir /home/w --dir /home/b \
    --bind "$1" /home/w --bind "$F/home" /home/b --unshare-net --unshare-pid --new-session --die-with-parent --clearenv \
    --setenv HOME /home/b --setenv ELAN_HOME /home/b/.elan --setenv PATH /home/b/.elan/bin:/usr/bin:/bin --setenv LANG C.UTF-8 \
    --setenv MATHLIB_CACHE_DIR /home/b/mathlib-cache --chdir /home/w bash -c "$2"
}
module() { python3 - "$1" <<'P'
import sys
p=sys.argv[1][:-5].split('/'); print('.'.join(x if x.replace('_','a').replace("'",'a').isalnum() and not x[0].isdigit() and x.isascii() else '«'+x+'»' for x in p))
P
}
one() {
  read -r n a f t <<< "$1"; d=$F/items-after/$n; s=$(date +%s)
  rm -rf "$d"; cp -a --reflink=always "$F/items/$n" "$d"
  git -C "$F/repo" show "$a:$f" > "$d/$f"
  box "$d" "lake build '+$(module "$f")'" > "$F/logs-after/$n.log" 2>&1; e=$?
  printf '%s\t%s\t%s\t%s\n' "$n" "$t" "$e" "$(( $(date +%s) - s ))" >> "$OUT"
}
export -f one box module; export F OUT
: > "$OUT"
python3 - <<'P' | xargs -d '\n' -P "$JOBS" -I{} bash -c 'one "$1"' _ {}
import json, os
from pathlib import Path
F = Path(os.environ['F'])
selection = json.loads((F / 'selection.json').read_text())
for group in ('main', 'early'):
    for r in selection[group]:
        if json.loads((F / 'labels' / 'out' / f"{r['number']}.json").read_text())['denominator'] == 'in':
            print(r['number'], r['after'], r['file'], r['toolchain'])
P
