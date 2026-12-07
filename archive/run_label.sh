#!/usr/bin/env bash
# Label one item with Codex. Audit results are hidden from it by empty mounts.
n=$1; L=/home/yfhe/pae/refuto-fc/labels; P=/home/yfhe/pae
[ -s $L/out/$n.json ] && exit 0
sed "s/{N}/$n/g" $L/prompt.md > $L/logs/$n.prompt
bwrap --dev-bind / / --tmpfs $P/refuto-fc/final --tmpfs $P/refuto-fc/pilot --tmpfs $P/refuto-fc/logs --tmpfs $P/refuto-research --tmpfs $P/refuto-stage0 --tmpfs $P/worktrees --tmpfs $P/Refuto --ro-bind $P/refuto-stage0/agent-cli/codex-0.172.0 $P/refuto-stage0/agent-cli/codex-0.172.0 --chdir $L \
  /home/yfhe/pae/refuto-stage0/agent-cli/codex-0.172.0/codex exec -m gpt-6.2-sol -s read-only --skip-git-repo-check -o $L/logs/$n.answer - < $L/logs/$n.prompt > $L/logs/$n.log 2>&1
python3 -c "
import json,sys
t=open('$L/logs/$n.answer').read().strip()
t=t[t.index('{'):t.rindex('}')+1]; d=json.loads(t); assert d['number']==$n
open('$L/out/$n.json','w').write(json.dumps(d,indent=1,ensure_ascii=False))" 2>>$L/logs/$n.log || echo "$n failed" >> $L/failed.txt
