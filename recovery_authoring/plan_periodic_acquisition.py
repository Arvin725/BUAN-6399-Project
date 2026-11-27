"""Recompute the mature 12-month filing calendar from original SEC metadata."""
import calendar, hashlib, json, re, zipfile
from pathlib import Path
from datetime import date
from collections import Counter
ROOT=Path(__file__).resolve().parents[1]
P=ROOT/'docs/corpus_review_evidence'
CIK={'Bank_of_America':'0000070858','Citi':'0000831001','US_Bancorp':'0000036104','Wells_Fargo':'0000072971'}
def digest(b):return hashlib.sha256(b).hexdigest()
def months(d,n):
    y,m=divmod(d.year*12+d.month-1+n,12)
    return date(y,m+1,min(d.day,calendar.monthrange(y,m+1)[1]))
def build(metadata_zip):
    gap=json.loads((P/'study_periodic_gaps_reconstructed.json').read_bytes())
    study_raw=(P/'study_review_reconstructed_result.json').read_bytes(); study=json.loads(study_raw)
    assert digest(study_raw)==gap['study_sha256'] and digest(Path(metadata_zip).read_bytes())==gap['metadata_zip_sha256']
    assert digest((P/'combined_candidate_review.json').read_bytes())==gap['snapshot_sha256']==study['snapshot_sha256']
    cutoff=date.fromisoformat(study['cutoff']); records={}; seen_files=set()
    with zipfile.ZipFile(metadata_zip) as z:
        for n,h in gap['metadata_sha256'].items():
            raw=z.read(n);assert digest(raw)==h;seen_files.add(n)
            issuer=next(k for k,c in CIK.items() if Path(n).name.startswith('CIK'+c))
            obj=json.loads(raw);obj=obj['filings']['recent'] if 'filings' in obj else obj
            fields=['form','filingDate','reportDate','accessionNumber','primaryDocument'];assert len({len(obj[k]) for k in fields})==1
            for f,fd,rd,a,doc in zip(*(obj[k] for k in fields)):
                if f not in ('10-K','10-Q','10-K/A','10-Q/A'):continue
                d=date.fromisoformat(fd);links=[]
                for r in study['rows']:
                    if r['issuer_id']!=issuer:continue
                    origin=date.fromisoformat(r['source_date_proxy']);m12=months(origin,12);m24=months(origin,24)
                    assert r['mature_12_month_proxy']==(m12<=cutoff) and r['mature_24_month_proxy']==(m24<=cutoff)
                    if origin<d<=min(cutoff,m24):links.append(dict(origin_fact_id=r['origin_fact_id'],within_12=d<=m12,mature_12=m12<=cutoff,mature_24=m24<=cutoff))
                if not links:continue
                assert re.fullmatch(r'\d{10}-\d{2}-\d{6}',a) and re.fullmatch(r'[A-Za-z0-9_.-]+\.html?',doc)
                row=dict(issuer_id=issuer,accession=a,form=f,filing_date=fd,report_date=rd,primary_document=doc,cik=CIK[issuer],url=f'https://www.sec.gov/Archives/edgar/data/{int(CIK[issuer])}/{a.replace("-","")}/{doc}',cases=links)
                key=(issuer,a)
                if key in records:assert records[key]==row
                records[key]=row
    prior={(r['issuer_id'],r['accession']):r for r in gap['records']}
    assert records.keys()==prior.keys()
    for key,row in records.items():
        assert all(row[k]==prior[key][k] for k in ('form','filing_date','url','cases'))
    qualified=json.loads((P/'source_qualification_return.json').read_bytes())
    ar={(r['issuer_id'],r['sec_record']['reportDate']):r for r in qualified['records']}
    rows=[]
    for r in sorted(records.values(),key=lambda x:(x['issuer_id'],x['filing_date'],x['accession'])):
        mature=[c['origin_fact_id'] for c in r['cases'] if c['within_12'] and c['mature_12']]
        if not mature:continue
        row={**r,'mature_12_case_ids':mature,'decision':'ACQUIRE_FOR_UNIFORM_REVIEW','formal_approved':False}
        if r['form']=='10-K':
            s=ar[(r['issuer_id'],r['report_date'])]; ars=s['sec_record']['filingDate']
            row['existing_ars']={'local_sha256':s['local_sha256'],'filing_date':ars,'days_earlier_than_ars':(date.fromisoformat(ars)-date.fromisoformat(r['filing_date'])).days,'overlap_status':'SAME_FISCAL_PERIOD_CONTENT_NOT_ESTABLISHED'}
        if r['accession']=='0000072971-23-000142':
            row.update(decision='EXCLUDE_AMENDMENT_SCOPE_ONLY',reason='SEC Explanatory Note states the amendment only corrects cover-page common shares outstanding and updates certifications, no other financial or operating disclosure changes.',review_url=r['url'],original_accession='0000072971-23-000138',review_location='Explanatory Note')
        rows.append(row)
    assert len(rows)==29 and sum(r['decision']=='ACQUIRE_FOR_UNIFORM_REVIEW' for r in rows)==28
    # Keep the amendment in the auditable inventory; omit only from acquisition/LLM work.
    assert any(r['accession']=='0000072971-23-000138' for r in rows)
    return dict(version='periodic-acquisition-1',status='PLAN_NOT_ACQUIRED',cutoff=study['cutoff'],study_sha256=digest(study_raw),snapshot_sha256=gap['snapshot_sha256'],metadata_zip_sha256=gap['metadata_zip_sha256'],metadata_files_verified=len(seen_files),full_gap_records_verified=len(records),selection_rule='All 10-K/Q and amendments within at least one mature 12-month disclosure-proxy window in reconstructed exploratory cohort; amendment-only exclusion documented separately.',records=rows,counts=dict(Counter(r['decision'] for r in rows)),formal_approvals=0,model_calls=0,limitations=['The selected cohort is exploratory and not a full disclosure calendar. Dates are proxies. No source completeness or outcome approval.','10-K and annual report period match is not proof of content overlap.','SEC web text spot checks do not verify raw HTML bytes or complete document content.'])
if __name__=='__main__':
    import sys
    result=build(sys.argv[1]);out=P/'periodic_acquisition_plan.json';out.write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding='utf-8')
    print(result['counts'], 'metadata',result['metadata_files_verified'],'full gaps',result['full_gap_records_verified'])
    print('mature cases covered',len({c for r in result['records'] if r['decision']=='ACQUIRE_FOR_UNIFORM_REVIEW' for c in r['mature_12_case_ids']}))
    print([(r['issuer_id'],r['report_date'],r['existing_ars']['days_earlier_than_ars']) for r in result['records'] if 'existing_ars' in r])
