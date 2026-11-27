from pathlib import Path
import zipfile,json,time,sys
from compact_audit import verify,matches_subset
from research_archive import load
root=Path(sys.argv[1]);base=Path('/mnt/data'); t=time.time()
with zipfile.ZipFile(base/'新增資料夾(20261125-171709).zip') as z:
 for n in z.namelist():
  rel=n.replace('\\','/'); prefix='新增資料夾/output/jobs/'
  if not rel.startswith(prefix) or rel.endswith('/'):continue
  rel=rel[len(prefix):];j=rel.split('/')[0]
  if j in ['job_4cb5cd156bfb45c893affed6','job_0343f2ff37cc4166916bbc50']:
   p=root/'output/jobs'/rel;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(z.read(n))
s,*_=load(root);reports=[]
for f,target in [('BankAI_Compact_Analysis_Results(2).zip','citi_annual'),('BankAI_Corpus_Analysis_Results(1).zip','corpus_batch'),('BankAI_BofA_Annual_Results(1).zip','corpus_bofa'),('BankAI_Wells_Fargo_Annual_Results.zip','corpus_wells_fargo'),('BankAI_US_Bancorp_Annual_Results(1).zip','corpus_us_bancorp')]:
 with zipfile.ZipFile(base/f) as z:
  for n in z.namelist():
   rel=n.replace('\\','/');p=None
   if rel.endswith('/'):continue
   if rel.startswith('source_jobs/'):p=root/'output/jobs'/rel[len('source_jobs/'):]
   elif rel.startswith('batch/'):p=root/'output/analysis'/target/rel[len('batch/'):]
   elif rel.startswith('citi_annual/'):p=root/'output/analysis'/rel
   if p:
    p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(z.read(n))
 dest=root/'output/analysis'/target
 runs=[dest] if target=='citi_annual' else sorted(x.parent for x in dest.glob('document_*/plan.json'))
 for p in runs:
  try:
   r,local=verify(root,p);assert matches_subset(s,local),'Archive facts/anchors differ'; reports.append({'run':p.relative_to(root).as_posix(),**r});print('PASS',p.name,r['groups'],r['accounted_groups'],r['provider_attempts'],len(r['rejected_candidates']),flush=True)
  except Exception as e:print('FAIL',p,e,flush=True);reports.append({'run':p.relative_to(root).as_posix(),'error':repr(e)})
 Path(sys.argv[2]).write_text(json.dumps(reports,ensure_ascii=False,indent=2))
print('elapsed',time.time()-t,flush=True)
