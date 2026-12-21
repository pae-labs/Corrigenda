#!/usr/bin/env bash
# build.sh LIST OUT JOBS: build the wrong version of each item's file in a sandbox, and record success, exit code and time only.
# LIST has one line per item: number, before commit, file, toolchain. Network is on only while dependencies are fetched.
set -uo pipefail
F="${CORRIGENDA_ARCHIVE_ROOT:?Set the archive workspace root}/refuto-fc"
LIST=$1; OUT=$2; JOBS=${3:-4}
mkdir -p "$F/items" "$F/base" "$F/home/.elan/bin" "$F/logs"; ELAN=$(readlink -f "$(command -v elan)")
for x in elan lake lean leanc; do [ -e "$F/home/.elan/bin/$x" ] || cp "$ELAN" "$F/home/.elan/bin/$x"; done
box() { # on|off, host dir, command. The sandbox sees the system, this directory and its own home: no login files, no other projects.
  local net=(); [ "$1" = off ] && net=(--unshare-net)
  timeout -k 30 5400 bwrap --ro-bind / / --tmpfs /home --tmpfs /mnt --tmpfs /root --tmpfs /tmp --dev /dev --proc /proc --dir /home/w --dir /home/b \
    --bind "$2" /home/w --bind "$F/home" /home/b "${net[@]}" --unshare-pid --new-session --die-with-parent --clearenv \
    --setenv HOME /home/b --setenv ELAN_HOME /home/b/.elan --setenv PATH /home/b/.elan/bin:/usr/bin:/bin --setenv LANG C.UTF-8 \
    --setenv MATHLIB_CACHE_DIR /home/b/mathlib-cache --chdir /home/w bash -c "$3"
}
export_tree() { rm -rf "$2"; mkdir -p "$2"; git -C "$F/repo" archive "$1" | tar -x -C "$2"; }
module() { python3 - "$1" <<'P'
import sys
p=sys.argv[1][:-5].split('/'); print('.'.join(x if x.replace('_','a').replace("'",'a').isalnum() and not x[0].isdigit() and x.isascii() else '«'+x+'»' for x in p))
P
}
base() { # one prepared dependency tree per toolchain, made from its first item
  local b=$F/base/$2; [ -f "$b.ready" ] && return 0
  export_tree "$1" "$b"
  box on "$b" 'lake exe cache get' > "$F/logs/base-$2.log" 2>&1 && touch "$b.ready"
}
while read -r n c f t; do [ -f "$F/base/$t.ready" ] || base "$c" "$t" || { echo "base $t failed"; }; done < "$LIST"
one() {
  read -r n c f t <<< "$1"; d=$F/items/$n; s=$(date +%s)
  export_tree "$c" "$d"; m=$(module "$f")
  # same dependencies as the base when the manifests agree; otherwise fetch what differs
  cp -a --reflink=auto "$F/base/$t/.lake" "$d/"
  net=off; cmp -s "$F/base/$t/lake-manifest.json" "$d/lake-manifest.json" || net=on
  if [ $net = on ]; then box on "$d" 'lake exe cache get' > "$F/logs/$n-fetch.log" 2>&1; fi
  box off "$d" "lake build '+$m'" > "$F/logs/$n.log" 2>&1; e=$?
  printf '%s\t%s\t%s\t%s\t%s\n' "$n" "$t" "$e" "$(( $(date +%s) - s ))" "$net" >> "$OUT"
}
export -f one box export_tree module; export F OUT
: > "$OUT"; xargs -d '\n' -P "$JOBS" -I{} bash -c 'one "$1"' _ {} < "$LIST"
