import json,zipfile,gzip,hashlib,sys
from pathlib import Path
from datetime import date
sys.path.insert(0,'code')
from baseline import sha, SourceIndex
from study_review import add_months,read
from issuers import SEEDS
p=Path('docs/corpus_review_evidence'); r=read(p/'study_review_reconstructed_result.json');ctx=read(p/'baseline_context.json');snap=read(p/'combined_candidate_review.json');official=read(p/'source_qualification_return.json'); manifest={x['file_sha256']:x for x in ctx['source_manifest']}; source_meta=ctx['source_metadata']; sources={}; cachefiles=[Path('/mnt/data')/n for n in ['BankAI_Corpus_Analysis_Results(1).zip','BankAI_BofA_Annual_Results(1).zip','BankAI_Wells_Fargo_Annual_Results.zip','BankAI_US_Bancorp_Annual_Results(1).zip','新增資料夾(20261125-171709).zip','Citi_Annual_Report_Job.zip']]
for path in cachefiles:
 with zipfile.ZipFile(path) as z:
  for n in z.namelist():
   h=Path(n).name[:-8]
   if '/sources/' not in n or not n.endswith('.json.gz') or h not in manifest or h in sources:continue
   raw=gzip.decompress(z.read(n));
   if sha(raw)!=manifest[h]['cache_payload_sha256']:continue
   data=json.loads(raw); assert data['file_sha256']==h; sources[h]=data['blocks']
assert set(sources)==set(manifest),(len(sources),set(manifest)-set(sources))
blocks={h:{b['block_id']:b for b in bs} for h,bs in sources.items()}
for a in snap['anchors']:
 b=blocks[a['file_sha256']][a['block_id']];assert sha(b['text'])==a['block_sha256'] and b['text'][a['start']:a['end']]==a['quote'] and b['locator']==a['locator']
# Dates are evidence proxies only.
sec={x['local_sha256']:x['sec_record']['filingDate'] for x in official['records'] if x.get('sec_record')}
def dated(h):
 m=source_meta[h]; a=m.get('publication');return sec.get(h) or (a['earliest'] if a and a['earliest']==a['latest'] else None)
cutoff=date.fromisoformat(r['cutoff']);rankings=[];passages=[];index={h:SourceIndex(bs) for h,bs in sources.items()}
for c in r['rows']:
 d=date.fromisoformat(c['source_date_proxy']); fid=c['origin_fact_id'];query=c['scope'];eligible=[]
 for h,m in source_meta.items():
  dt=dated(h)
  if m['issuer_id']!=c['issuer_id'] or not dt or not d<date.fromisoformat(dt)<=cutoff:continue
  dt0=date.fromisoformat(dt);window='WITHIN_12_MONTH_PROXY' if dt0<=add_months(d,12) else ('WITHIN_24_MONTH_PROXY_ONLY' if dt0<=add_months(d,24) else 'AFTER_24_MONTH_PROXY')
  order,scores=index[h].rank(query);hits=[]
  for i in [i for i in order if scores[i]>0][:3]:
   b=sources[h][i]; hits.append({'block_id':b['block_id'],'locator':b['locator'],'quote':b['text'],'block_sha256':sha(b['text']),'score':scores[i]})
  eligible.append({'file_sha256':h,'date_proxy':dt,'window':window,'searched_blocks':len(sources[h]),'hits':hits})
 rankings.append({'origin_fact_id':fid,'query':query,'sources':eligible})
# Restore two high-value exact passages independently, without adding to frozen facts.
for term,scope,reason in [('assistant reduces review time by 75%','AI-supported software development and testing','Narrow reported code-review time; comparator and period not established; not overall developer productivity.'),('provide better and faster assistance','AI use in call-center operations','Qualitative service assistance, not a quantified handling-time reduction.')]:
 c=next(c for c in r['rows'] if c['scope']==scope); h=next(h for h,m in source_meta.items() if m['issuer_id']=='US_Bancorp' and m.get('fiscal_year')==2025); match=[b for b in sources[h] if term in b['text']];assert len(match)==1
 b=match[0];passages.append(dict(origin_fact_id=c['origin_fact_id'],file_sha256=h,locator=b['locator'],block_id=b['block_id'],block_sha256=sha(b['text']),quote=b['text'],source_date_proxy=dated(h),assessment='PARTIAL_REPORTED_VALUE',reason=reason,formal_pair=False,window='WITHIN_24_MONTH_PROXY_ONLY'))
# Rebuild SEC periodic filing inventory from original metadata, no network.
sec_zip=Path('/mnt/data/BankAI_Source_Qualification_Results.zip'); records={}; provenance={}
with zipfile.ZipFile(sec_zip) as z:
 for n in z.namelist():
  if not n.startswith('metadata/') or not n.endswith('.json'):continue
  issuer=next((k for k,v in SEEDS.items() if Path(n).name.startswith('CIK'+v[1])),None)
  if not issuer:continue
  raw=z.read(n);provenance[n]=sha(raw);obj=json.loads(raw);obj=obj['filings']['recent'] if 'filings' in obj else obj
  for i,form in enumerate(obj['form']):
   if form not in ('10-K','10-Q','10-K/A','10-Q/A'):continue
   dt=date.fromisoformat(obj['filingDate'][i]); accession=obj['accessionNumber'][i];links=[]
   for c in r['rows']:
    if c['issuer_id']!=issuer:continue
    d=date.fromisoformat(c['source_date_proxy']);
    if d<dt<=min(cutoff,add_months(d,24)):
     links.append({'origin_fact_id':c['origin_fact_id'],'within_12':dt<=add_months(d,12),'mature_12':c['mature_12_month_proxy'],'mature_24':c['mature_24_month_proxy']})
   if not links:continue
   key=(issuer,accession); value=dict(issuer_id=issuer,accession=accession,form=form,filing_date=dt.isoformat(),url=f'https://www.sec.gov/Archives/edgar/data/{int(SEEDS[issuer][1])}/{accession.replace("-","")}/{obj["primaryDocument"][i]}',cases=links,status='METADATA_ONLY_CONTENT_NOT_ACQUIRED')
   if key in records:assert records[key]==value
   records[key]=value
result_sha=sha((p/'study_review_reconstructed_result.json').read_bytes()); out={'snapshot_sha256':r['snapshot_sha256'],'study_sha256':result_sha,'method':'Reconstructed lexical navigation, top 3 per source, not exhaustive. Earlier 25 passage adjudications not recovered.','cache_manifest':ctx['source_manifest'],'rankings':rankings,'reviewed_passages':passages,'formal_approvals':0}; gap={'study_sha256':result_sha,'snapshot_sha256':r['snapshot_sha256'],'metadata_zip_sha256':sha(sec_zip.read_bytes()),'metadata_sha256':provenance,'records':sorted(records.values(),key=lambda v:(v['issuer_id'],v['filing_date'],v['accession'])),'limitations':['Filing dates are proxy values, not original event dates.','Metadata only; possible duplication with ARS, not comprehensive calendar.']}
for name,obj in [('study_outcome_reconstructed',out),('study_periodic_gaps_reconstructed',gap)]: (p/(name+'.json')).write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf-8')
print('caches',len(sources),'blocks',sum(map(len,sources.values())),'verified anchors',len(snap['anchors']),'case-source pairs',sum(len(x['sources']) for x in rankings),'leads',sum(len(s['hits']) for x in rankings for s in x['sources']),'newly reviewed',len(passages),'gap',len(records),'12',sum(any(c['within_12'] for c in x['cases']) for x in records.values()),'mature12',sum(any(c['within_12'] and c['mature_12'] for c in x['cases']) for x in records.values()))
