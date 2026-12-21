#!/usr/bin/env bash
# Historical labelling workspace. The original PR discussion must be staged
# alongside its metadata before running this script on a fresh labels tree.
set -euo pipefail
P=${CORRIGENDA_ARCHIVE_ROOT:?Set the archive workspace root}
L="$P/refuto-fc/labels"
cli="$P/refuto-stage0/agent-cli/codex-0.172.0"
n=${1:?Pass a pull request number}
[ -s "$L/out/$n.json" ] && exit 0
mkdir -p "$L/logs" "$L/out"
python3 - "$L/pr/$n/pr.json" <<'PY'
import json
import sys
from pathlib import Path

if not {"body", "comments", "reviews"} <= json.loads(Path(sys.argv[1]).read_text()).keys():
    sys.exit("Missing original PR discussion in the archive workspace")
PY
sed "s/{N}/$n/g" "$L/prompt.md" > "$L/logs/$n.prompt"
bwrap --dev-bind / / --tmpfs "$P/refuto-fc/final" --tmpfs "$P/refuto-fc/pilot" \
  --tmpfs "$P/refuto-fc/logs" --tmpfs "$P/refuto-research" --tmpfs "$P/refuto-stage0" \
  --tmpfs "$P/worktrees" --tmpfs "$P/Refuto" --ro-bind "$cli" "$cli" --chdir "$L" \
  "$cli/codex" exec -m gpt-6.2-sol -s read-only --skip-git-repo-check \
  -o "$L/logs/$n.answer" - < "$L/logs/$n.prompt" > "$L/logs/$n.log" 2>&1
python3 - "$L" "$n" 2>> "$L/logs/$n.log" <<'PY'
import json
import sys
from pathlib import Path

labels = Path(sys.argv[1])
number = int(sys.argv[2])
answer = (labels / "logs" / f"{number}.answer").read_text().strip()
data = json.loads(answer[answer.index("{"):answer.rindex("}") + 1])
if data["number"] != number:
    raise ValueError(f"Expected PR {number}")
(labels / "out" / f"{number}.json").write_text(json.dumps(data, indent=1, ensure_ascii=False))
PY
