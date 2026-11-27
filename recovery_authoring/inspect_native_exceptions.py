"""Offline review materialization from original paid artifacts; no dispatch or approvals."""
import json, zipfile, gzip, hashlib, sys
from pathlib import Path
from collections import Counter, defaultdict
sys.path.insert(0,'code')
from b2 import parse_cache,compact_group,resolve,canonical_control_span,digest
from extraction import r2_groups,r2_anchor,_r2_segments_in
from analysis_pipeline import envelope,discovery_rows
from models import R1ResearchSnapshot
BASE=Path('/mnt/data'); P=Path('docs/corpus_review_evidence')
def read(n):return json.loads((P/n).read_text())
def sha(b):return hashlib.sha256(b).hexdigest()
snap=read('combined_candidate_review.json'); manifest={x['file_sha256']:x for x in read('baseline_context.json')['source_manifest']}; audits=read('native_compact_audit_replay.json'); queue=read('native_compact_exception_queue.json'); qmap=defaultdict(list)
for g in queue['groups']:qmap[g['run']].append(g)
archive_names={'citi_annual':'BankAI_Compact_Analysis_Results(2).zip','corpus_batch':'BankAI_Corpus_Analysis_Results(1).zip','corpus_bofa':'BankAI_BofA_Annual_Results(1).zip','corpus_wells_fargo':'BankAI_Wells_Fargo_Annual_Results.zip','corpus_us_bancorp':'BankAI_US_Bancorp_Annual_Results(1).zip'}
archives={k:zipfile.ZipFile(BASE/v) for k,v in archive_names.items()}; maps={k:{n.replace('\\','/'):n for n in z.namelist()} for k,z in archives.items()}
cache={}
for z in [*archives.values(),zipfile.ZipFile(BASE/'新增資料夾(20261125-171709).zip'),zipfile.ZipFile(BASE/'Citi_Annual_Report_Job.zip')]:
 for n in z.namelist():
  h=Path(n.replace('\\','/')).name[:-8]
  if not n.endswith('.json.gz') or h not in manifest or h in cache:continue
  raw=gzip.decompress(z.read(n))
  if sha(raw)==manifest[h]['cache_payload_sha256']:cache[h]=json.loads(raw)
assert set(cache)==set(manifest)
allfacts=defaultdict(list); anchor={a['anchor_id']:a for a in snap['anchors']}
for f in snap['facts']:
 for aid in f['anchor_ids']:
  a=anchor[aid];allfacts[(a['file_sha256'],a['block_id'])].append((f,a))
def hits(a):
 return sorted({f['fact_id'] for f,b in allfacts[(a['file_sha256'],a['block_id'])] if b['start']<=a['start'] and b['end']>=a['end']})
def evidence(a,bmap):
 b=bmap[a['block_id']];assert sha(b.text.encode())==a['block_sha256'] and b.locator==a['locator'] and b.text[a['start']:a['end']]==a['quote'];return {**a,'containing_fact_ids':hits(a)}
records=[]; errors=[]
for audit in audits:
 run=audit['run'];h=audit['source_sha256'];key=run.split('/')[2];prefix='citi_annual/' if key=='citi_annual' else 'batch/'+run.split('/')[-1]+'/'
 z=archives[key];names=maps[key]
 def raw(n):
  path=run+'/'+n; data=z.read(names[prefix+n]); assert sha(data)==audit['artifacts'][path],path;return data
 def load(n):return json.loads(raw(n))
 local=R1ResearchSnapshot.model_validate(load('candidate_snapshot.json'));source=local.sources[0];assert source.file_sha256==h
 parsed=parse_cache(cache[h]);bmap={b.block_id:b for b in parsed.blocks};groups=r2_groups(parsed);am={a.anchor_id:a.model_dump(mode='json') for a in local.anchors}
 for c in load('candidate_records.json'):
  if c['status'] not in ['UNCLASSIFIED','MODEL_REJECTED_PENDING_REVIEW']:continue
  aa=[evidence(am[aid],bmap) for aid in c['anchor_ids']]; records.append({'run':run,'source_sha256':h,'issuer':audit['issuer_id'],'group':c['group'],'candidate_id':c['candidate_id'],'status':c['status'],'rejection':c['rejection'],'evidence':aa,'discovery':c['discovery'],'classification':c['classification']})
 for q in qmap[run]:
  if not q['discovery_errors']:continue
  g=groups[q['group']-1];_,mapping,targets=compact_group(g,source);d=q['discovery_source'];hist=d['kind']=='HISTORICAL_PROVIDER';n=d['attempt']
  if hist:
   import io
   hz=zipfile.ZipFile(io.BytesIO(raw('historical_staged.zip')));hm={x.replace('\\','/'):x for x in hz.namelist()}; rb=hz.read(hm[f'staged_pilot/receipts/{n}.json']);assert sha(rb)==d['receipt_sha256'];rec=json.loads(rb)
  else:rec=load(f'receipts/{n}.json')
  assert rec['request_sha256']==d['request_sha256']
  rows,_,_=envelope(rec,'candidates',('reviewed_segment_ids','candidates') if hist else ('candidates','unresolved_target_ids'))
  for err in q['discovery_errors']:
   ix=err['row']; row=rows[ix] if isinstance(ix,int) and 0<=ix<len(rows) else None;aa=[];fail=[]
   if row:
    for ref in row['spans'] if hist else row:
     try:
      if hist:
       s=canonical_control_span(parsed,g,ref); seg=_r2_segments_in(g)[s['segment_id']];a=r2_anchor(parsed,bmap[seg['block_id']],seg['start']+s['start'],seg['start']+s['start']+len(s['quote']))
      else:a=resolve(parsed,mapping,ref,bmap)
      aa.append(evidence(a.model_dump(mode='json'),bmap))
     except Exception as e:fail.append(str(e)[:250])
   # Intersection requires a single existing fact containing ALL exact spans, not merely same page.
   common=set.intersection(*(set(a['containing_fact_ids']) for a in aa)) if aa else set()
   status='ALL_SPANS_CONTAINED_IN_EXISTING_FACT_REVIEW' if aa and not fail and common else ('LOCATED_NO_SINGLE_CONTAINING_FACT_REVIEW' if aa and not fail else 'UNRESOLVED_LITERAL_REFERENCE')
   errors.append({'run':run,'source_sha256':h,'issuer':audit['issuer_id'],'group':q['group'],'error':err,'raw_row':row,'discovery':d,'evidence':aa,'resolution_errors':fail,'common_containing_fact_ids':sorted(common),'status':status})
assert len(records)==230 and len(errors)==128,(len(records),len(errors))
out={'status':'REVIEW_MATERIAL_ONLY','snapshot_sha256':sha((P/'combined_candidate_review.json').read_bytes()),'audit_sha256':sha((P/'native_compact_audit_replay.json').read_bytes()),'candidate_records':records,'discovery_rows':errors,'summary':{'candidate_status':dict(Counter(r['status'] for r in records)),'discovery_status':dict(Counter(r['status'] for r in errors))},'limitations':['Containment proves a literal span is included in an existing fact anchor, not equivalent semantic classification.','No repair of original receipt, no new fact, no formal approvals.']}
(P/'native_exception_review_material.json').write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding='utf-8')
print(out['summary'])
for i,r in enumerate(records):
 print(f'{i:03} {r["issuer"]} {r["status"][:3]}: '+ ' | '.join(a['quote'].replace('\n',' ')[:320] for a in r['evidence']))
