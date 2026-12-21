"""Lock the formal-conjectures item list. Reads PR numbers, merge dates, commits, changed paths and toolchains only."""
import hashlib,json,re,subprocess,collections
import os
from pathlib import Path
R = Path('repo')
N = (Path(os.environ["CORRIGENDA_ARCHIVE_ROOT"]) / "refuto-research").resolve(strict=True)
def git(*a: str) -> str: return subprocess.run(['git','-C',str(R),*a],capture_output=True,text=True,check=True).stdout
frame=sorted(json.loads(Path('frame.json').read_text()),key=lambda p:p['number'])
nums={p['number'] for p in frame}
# numbers the research notes or the report mention: exposed, unless the report lists them as number-only
text='\n'.join(f.read_text() for f in [*N.rglob('research_notes/**/*.md'),*N.rglob('reports/*.md')])
seen=({int(x) for x in re.findall(r'formal-conjectures/(?:pull|issues)/(\d+)',text)}|{int(x) for x in re.findall(r'(?:FC)?#(\d+)',text)}|{int(x) for x in re.findall(r'\b(\d{2,4})\b',text)})&nums
only={161,179,241,1164,1174,1189,1194,1217,1220,1241,1243,1266,1410,1422}
rows=[]
for p in frame:
    n,m,d=p['number'],p['mergeCommit']['oid'],p['mergedAt'][:10]
    parent=git('rev-parse',m+'^').strip()
    ch=[l.split('\t') for l in git('diff','--name-status','--no-renames',parent,m).splitlines()]
    lean=[c for c in ch if c[1].endswith('.lean')]
    rows.append(dict(number=n,merged=d,group='pre-2026' if d<'2026' else '2026-01..08' if d<'2026-09' else '2026-09+',before=parent,after=m,
      file=lean[0][1] if len(lean)==1 and lean[0][0]=='M' else None,lean_files=len(lean),toolchain=git('show',parent+':lean-toolchain').strip().split(':')[-1],
      mentioned=n in seen,number_only=n in only,rank=hashlib.sha256(str(n).encode()).hexdigest()))
Path('items.json').write_text(json.dumps(rows,indent=1)+'\n')
for g in ('pre-2026','2026-01..08','2026-09+'):
    x=[r for r in rows if r['group']==g]; print(g,len(x),'one modified .lean file',sum(r['file'] is not None for r in x),'mentioned (loose match)',sum(r['mentioned'] for r in x),'distinct files',len({r['file'] for r in x if r['file']}),dict(collections.Counter(r['toolchain'] for r in x)))
print('sept mentioned',[r['number'] for r in rows if r['group']=='2026-09+' and r['mentioned']])
