"""Choose development, pilot and held-out items by fixed rules. Prints numbers and counts only."""
import json,re,collections,hashlib
import os
from typing import Any
from pathlib import Path
N = (Path(os.environ["CORRIGENDA_ARCHIVE_ROOT"]) / "refuto-research").resolve(strict=True)
rows=json.loads(Path('items.json').read_text()); by={r['number']:r for r in rows}
text='\n'.join(f.read_text() for f in [*N.rglob('research_notes/**/*.md'),*N.rglob('reports/*.md')])
strict={int(x) for x in re.findall(r'formal-conjectures/(?:pull|issues)/(\d+)',text)}|{int(x) for x in re.findall(r'FC ?#(\d+)',text)}
only={161,179,241,1164,1174,1189,1194,1217,1220,1241,1243,1266,1410,1422}
# the line of the notes that lists the pre-2026 pull requests that change a definition
cand=[set(map(int,re.findall(r'\b\d{2,4}\b',p))) & {r['number'] for r in rows if r['group']=='pre-2026'} for p in text.split('\n')]
defs=max((c for c in cand if {161,179,241,1422}<=c),key=len)
report_lists={int(x) for l in text.split('\n') if '5462' in l or '1711' in l for x in re.findall(r'\b\d{3,4}\b',l)}&set(by)
exposed=((strict|report_lists|(defs-only))-only)&set(by)
print('pre-2026 definition list',len(defs),'described',len(defs-only)); 
for g in ('pre-2026','2026-01..08','2026-09+'): print(g,'exposed',len([n for n in exposed if by[n]['group']==g]))
exposed_files={by[n]['file'] for n in exposed if by[n]['file']}
dev=[r for r in rows if r['group']=='2026-01..08' or r['number'] in exposed]; dev_files={r['file'] for r in dev if r['file']}
def independent(x: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """one item per file: the earliest wrong version"""
    first={}
    for r in sorted(x,key=lambda r:(r['merged'],r['number'])): first.setdefault(r['file'],r)
    return list(first.values())
out={}
for g,name in (('2026-09+','main'),('pre-2026','early')):
    x=[r for r in rows if r['group']==g and r['number'] not in exposed and r['file']]
    i=independent(x); k=[r for r in i if r['file'] not in dev_files]
    print(name,'unexposed, one modified file',len(x),'distinct files',len(i),'file not used in development',len(k)); out[name]=sorted(k,key=lambda r:r['rank'])
pilot=[by[n] for n in sorted(defs-only) if by[n]['file']]
late=sorted((r for r in independent([r for r in rows if r['group']=='2026-01..08' and r['file']]) if r['file'] not in {p['file'] for p in pilot}),key=lambda r:r['rank'])
pilot+=late[:20-len(pilot)]
print('pilot',len(pilot),[r['number'] for r in pilot],dict(collections.Counter(r['toolchain'] for r in pilot)))
out['pilot']=pilot; out['exposed']=sorted(exposed)
s=json.dumps(out,indent=1)+'\n'; Path('selection.json').write_text(s); print('selection sha256',hashlib.sha256(s.encode()).hexdigest())
print('ls overlap check', set(r['number'] for r in out['main']+out['early'])&exposed)
