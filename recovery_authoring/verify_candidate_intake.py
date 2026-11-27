from pathlib import Path
import tempfile,zipfile,shutil,json,gzip,time
from datetime import date
from models import sha256
from candidate_intake import Intake
from workspace import Workspace
from research_archive import ROOT_REL
from jobs import _r2_read
src=Path('/mnt/data/app_integration_work'); d=Path('/mnt/data');t=time.time()
with tempfile.TemporaryDirectory(prefix='bankai_intake_') as tmp:
 root=Path(tmp);(root/'docs').mkdir();shutil.copy(src/'docs/source_registry.json',root/'docs/source_registry.json');shutil.copytree(src/ROOT_REL,root/ROOT_REL)
 rows=json.loads((root/'docs/source_registry.json').read_bytes())['sources']; expected={h:v[0][0] for h,v in _r2_read(root/ROOT_REL/'baseline_cache_provenance.json').items()}
 with zipfile.ZipFile(d/'新增資料夾(20261125-171709).zip') as z:
  names={n.replace('\\','/'):n for n in z.namelist()}
  for r in rows:
   p=root/r['path'];p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(z.read(names['新增資料夾/'+r['path']]));assert sha256(p.read_bytes())==r['file_sha256']
 found=set()
 for fn in ['BankAI_Corpus_Analysis_Results(1).zip','BankAI_BofA_Annual_Results(1).zip','BankAI_Wells_Fargo_Annual_Results.zip','BankAI_US_Bancorp_Annual_Results(1).zip','新增資料夾(20261125-171709).zip','Citi_Annual_Report_Job.zip','BankAI_Project_Handoff(1).zip']:
  with zipfile.ZipFile(d/fn) as z:
   for n0 in z.namelist():
    n=n0.replace('\\','/');h=Path(n).name[:-8]
    if not n.endswith('.json.gz') or '/sources/' not in n or h not in expected or h in found:continue
    raw=z.read(n0)
    if sha256(gzip.decompress(raw))!=expected[h]:continue
    job=Path(n).parent.parent.name;p=root/'output/jobs'/job/'sources'/f'{h}.json.gz';p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(raw);found.add(h)
 assert found==set(expected),(len(found),set(expected)-found)
 print('originals',len(rows),'caches',len(found),flush=True)
 intake=Intake(root);key=intake.archive(True);print('pinned',key,flush=True)
 ws=Workspace(root);m=ws.assemble([key],[],date(2026,11,25));_,s,spec,dataset,stats=ws.revision(m['id']);print('snapshot',len(s.sources),len(s.facts),len(s.anchors),len(s.commitments),'rows',len(dataset['rows']),'eligible',stats['primary']['eligible_n'],flush=True)
 assert (len(s.sources),len(s.facts),len(s.anchors),len(s.commitments))==(25,1021,1520,78)
 assert all(r['positive_value_signal'] is None for r in dataset['rows']) and not any(dataset['source_checks'].values()) and stats['primary']['eligible_n']==0
 assert len(spec['commitment_reviews'])==78
 export=ws.export(m['id']);print('export',sorted(x.name for x in export.iterdir()),flush=True)
 assert intake.archive(True)==key
 print('elapsed',time.time()-t,flush=True)
