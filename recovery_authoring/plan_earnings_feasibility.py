"""Inventory only; select earnings-disclosure filings without observing outcomes."""
from plan_periodic_acquisition import CIK, months, digest, P
from pathlib import Path
from datetime import date
import json,zipfile,re
from collections import Counter
ROOT=P.parents[1]; BASE=ROOT.parent

def build():
    gap=json.loads((P/'study_periodic_gaps_reconstructed.json').read_bytes());sr=(P/'study_review_reconstructed_result.json').read_bytes();study=json.loads(sr)
    assert digest(sr)==gap['study_sha256']; metadata=BASE/'BankAI_Source_Qualification_Results.zip';assert digest(metadata.read_bytes())==gap['metadata_zip_sha256']
    cutoff=date.fromisoformat(study['cutoff']);cases=[r for r in study['rows'] if r['mature_12_month_proxy']];assert len(cases)==15
    records={}; reviewed=0; missing_item=[]
    with zipfile.ZipFile(metadata) as z:
        for name,h in gap['metadata_sha256'].items():
            raw=z.read(name); assert digest(raw)==h;reviewed+=1
            issuer=next(k for k,c in CIK.items() if Path(name).name.startswith('CIK'+c));obj=json.loads(raw);obj=obj['filings']['recent'] if 'filings' in obj else obj
            fields=['form','filingDate','reportDate','accessionNumber','primaryDocument','items'];assert len({len(obj[k]) for k in fields})==1
            for form,fd,rd,acc,doc,items in zip(*(obj[k] for k in fields)):
                if form not in ('8-K','8-K/A'):continue
                d=date.fromisoformat(fd); links=[r['origin_fact_id'] for r in cases if r['issuer_id']==issuer and date.fromisoformat(r['source_date_proxy'])<d<=months(date.fromisoformat(r['source_date_proxy']),12)<=cutoff]
                if not links:continue
                itemset=set(re.findall(r'(?<![\d.])\d\.\d{2}(?![\d.])',items or ''))
                if not items:missing_item.append((issuer,acc))
                if '2.02' not in itemset:continue
                assert re.fullmatch(r'\d{10}-\d{2}-\d{6}',acc) and re.fullmatch(r'[A-Za-z0-9_.-]+\.html?',doc)
                row={'issuer_id':issuer,'accession':acc,'form':form,'filing_date':fd,'report_date':rd,'items':items,'primary_url':f'https://www.sec.gov/Archives/edgar/data/{int(CIK[issuer])}/{acc.replace("-","")}/{doc}','case_ids':sorted(links),'status':'METADATA_ONLY_NOT_ACQUIRED'}
                key=(issuer,acc)
                if key in records:assert records[key]==row
                records[key]=row
    rows=sorted(records.values(),key=lambda x:(x['issuer_id'],x['filing_date'],x['accession']));links={x['origin_fact_id']:[r['accession'] for r in rows if x['origin_fact_id'] in r['case_ids']] for x in cases}
    return {'version':'earnings-metadata-feasibility-1','study_sha256':digest(sr),'metadata_zip_sha256':gap['metadata_zip_sha256'],'verified_metadata_files':reviewed,'selection':'All 8-K / 8-K/A with explicit Item 2.02 in existing SEC metadata, within any mature 12-month disclosure-proxy window, independent of outcome. Not a calendar of all investor materials.','records':rows,'case_links':links,'issuer_counts':dict(Counter(r['issuer_id'] for r in rows)),'form_counts':dict(Counter(r['form'] for r in rows)),'in_window_8k_missing_item_metadata':len(set(missing_item)),'limitations':['Metadata is not evidence of release or attachment content. Item 2.02 filing may contain results announcement and exhibits, not necessarily presentation or transcript. Missing items and other filing types could omit relevant sources.','No formal date/coverage/outcome approval or new acquisition.'],'model_calls':0}
if __name__=='__main__':
    d=build();(P/'earnings_feasibility_inventory.json').write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n',encoding='utf-8'); print('filings',len(d['records']),'counts',d['issuer_counts'],d['form_counts'],'cases with links',sum(bool(v) for v in d['case_links'].values()),'case/filing links',sum(map(len,d['case_links'].values())),'missing items',d['in_window_8k_missing_item_metadata'])
