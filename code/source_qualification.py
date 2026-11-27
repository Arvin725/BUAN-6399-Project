"""Read-only official ARS evidence acquisition. No model calls or research approval.

SEC filing date is an observed disclosure checkpoint, NOT first publication.
A nonidentical PDF can support individual quotes, not whole-document equivalence.
"""
from __future__ import annotations
import argparse, csv, hashlib, json, os, re, time, urllib.request, urllib.parse, zipfile
from pathlib import Path
from collections import Counter, defaultdict
from datetime import datetime, timezone
import fitz
from dotenv import dotenv_values

CIK={'Bank_of_America':'0000070858','Citi':'0000831001','US_Bancorp':'0000036104','Wells_Fargo':'0000072971'}
def sha(b): return hashlib.sha256(b).hexdigest()
def norm(s): return ' '.join(s.split())
def write_json(path, obj):
    path.write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf-8')

def ars_records(payload):
    columns=payload.get('filings',{}).get('recent',payload)
    keys=('form','reportDate','filingDate','accessionNumber','primaryDocument')
    if any(k not in columns for k in keys) or len({len(columns[k]) for k in keys})!=1:
        raise ValueError('Invalid SEC filing columns')
    return [dict(zip(keys,row)) for row in zip(*(columns[k] for k in keys)) if row[0]=='ARS']

def unique_ars(records,year):
    found={}
    for r in records:
        if r['reportDate']!=f'{year}-12-31':continue
        a=r['accessionNumber']; old=found.get(a)
        if old is not None and old!=r: raise ValueError('Conflicting accession metadata')
        found[a]=r
    if len(found)!=1: raise ValueError(f'Expected 1 unambiguous ARS; found {len(found)}')
    r=next(iter(found.values()))
    date=datetime.strptime(r['filingDate'],'%Y-%m-%d').date()
    if date.year<year+1 or date>datetime.now(timezone.utc).date(): raise ValueError('Unexpected filing date')
    if not re.fullmatch(r'\d{10}-\d{2}-\d{6}',r['accessionNumber']):raise ValueError('Invalid accession')
    if not re.fullmatch(r'[A-Za-z0-9_.-]+\.pdf',r['primaryDocument'],re.I):raise ValueError('Primary ARS document is not a safe PDF name')
    return r

def anchor_matches(pdf, anchors):
    """Literal whitespace-equivalent page matches; not semantic or full coverage proof."""
    with fitz.open(stream=pdf,filetype='pdf') as doc:
        pages=[]
        for p in doc:
            # Check extracted text blocks and joined page text; retain physical page number.
            blocks=[norm(b[4]) for b in p.get_text('blocks') if b[6]==0]
            variants=set(blocks)|{' '.join(blocks)}
            pages.append(variants)
    results=[]
    for a in anchors:
        q=norm(a['quote'])
        hits=[i+1 for i,variants in enumerate(pages) if any(q in t for t in variants)] if q else []
        results.append({'anchor_id':a['anchor_id'],'quote_sha256':sha(a['quote'].encode()),'official_pages':hits,'status':'ONE_PAGE_MATCH' if len(hits)==1 else 'MULTIPLE_PAGES' if hits else 'NOT_LOCATED'})
    return len(pages),results

class SecClient:
    def __init__(self,contact,root):
        if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',contact):raise ValueError('Provide a valid contact email for SEC fair access')
        self.ua='BankAI academic research '+contact; self.root=root
    def get(self,url,max_bytes):
        if urllib.parse.urlparse(url).hostname not in ('data.sec.gov','www.sec.gov'):raise ValueError('Non-SEC host')
        time.sleep(.25)
        req=urllib.request.Request(url,headers={'User-Agent':self.ua,'Accept-Encoding':'identity'})
        with urllib.request.urlopen(req,timeout=45) as r:
            if urllib.parse.urlparse(r.geturl()).hostname not in ('data.sec.gov','www.sec.gov'):raise ValueError('Unexpected redirect')
            raw=r.read(max_bytes+1)
        if len(raw)>max_bytes:raise ValueError('Response exceeds size limit')
        return raw
    def metadata(self,issuer,years):
        cik=CIK[issuer]; folder=self.root/'metadata'; folder.mkdir(exist_ok=True)
        name=f'CIK{cik}.json'; raw=self.get('https://data.sec.gov/submissions/'+name,20_000_000); (folder/name).write_bytes(raw)
        x=json.loads(raw)
        if int(x['cik'])!=int(cik):raise ValueError('CIK mismatch')
        records=ars_records(x); histories=[name]
        # Include overlapping history files rather than assuming recent data is complete.
        for f in x['filings'].get('files',[]):
            if f['filingTo']<f'{min(years)+1}-01-01' or f['filingFrom']>f'{max(years)+1}-12-31':continue
            name=f['name']
            if not re.fullmatch(r'CIK'+cik+r'-submissions-\d+\.json',name):raise ValueError('Unexpected SEC historical filename')
            raw=self.get('https://data.sec.gov/submissions/'+name,20_000_000); (folder/name).write_bytes(raw)
            records+=ars_records(json.loads(raw));histories.append(name)
        return records,histories

def run(root,snapshot,register,out,archive,client_factory):
    root=Path(root);out=Path(out);archive=Path(archive)
    if out.exists() or archive.exists():raise FileExistsError('Output already exists; preserve it and use a new output path')
    snapraw=Path(snapshot).read_bytes();snap=json.loads(snapraw); rows=list(csv.DictReader(Path(register).read_text(encoding='utf-8-sig').splitlines()))
    sources={s['file_sha256']:s for s in snap['sources'] if s['source_type']=='ANNUAL_REPORT'}
    if len(rows)!=16 or {r['sha256'] for r in rows}!=sources.keys():raise ValueError('Annual source register does not exactly match snapshot')
    for r in rows:
        s=sources[r['sha256']]; p=(root/r['path']).resolve()
        if not p.is_relative_to(root.resolve()) or s['issuer_id']!=r['issuer_id'] or s['fiscal_year']!=int(r['fiscal_year']) or sha(p.read_bytes())!=r['sha256']:raise ValueError('Local source identity/hash mismatch: '+r['path'])
    out.mkdir(parents=True); (out/'official_pdfs').mkdir(); client=client_factory(out)
    by_source=defaultdict(list)
    for a in snap['anchors']:by_source[a['file_sha256']].append(a)
    records=[]
    for issuer in sorted(CIK):
        group=[r for r in rows if r['issuer_id']==issuer]
        try: filings,metadata=client.metadata(issuer,[int(r['fiscal_year']) for r in group]); err=None
        except Exception as e: filings=[];metadata=[];err=type(e).__name__+': '+str(e)
        for r in group:
            row={'issuer_id':issuer,'fiscal_year':int(r['fiscal_year']),'local_sha256':r['sha256'],'local_path':r['path'],'metadata_files':metadata,'status':'UNRESOLVED','formal_publication_verified':False,'formal_provenance_verified':False,'first_publication_date':None}
            try:
                if err:raise ValueError(err)
                f=unique_ars(filings,row['fiscal_year']); row['sec_record']=f
                url=f"https://www.sec.gov/Archives/edgar/data/{int(CIK[issuer])}/{f['accessionNumber'].replace('-','')}/{f['primaryDocument']}";row['official_pdf_url']=url
                raw=client.get(url,100_000_000)
                if not raw.startswith(b'%PDF-'):raise ValueError('SEC response is not a PDF')
                name=f'{issuer}_{row["fiscal_year"]}_{f["accessionNumber"]}.pdf'; (out/'official_pdfs'/name).write_bytes(raw)
                row.update(official_pdf_file=name,official_pdf_sha256=sha(raw),official_pdf_bytes=len(raw))
                if row['official_pdf_sha256']==r['sha256']:
                    row['status']='EXACT_BYTES_MATCH'
                    row['anchor_check_basis']='Original bytes identical; existing original source anchor validation is retained.'
                else:
                    n,m=anchor_matches(raw,by_source[r['sha256']]);row['official_pdf_pages']=n;row['anchor_checks']=m;row['anchor_match_counts']=dict(Counter(x['status'] for x in m))
                    row['status']='DISTINCT_PDF_QUOTE_CHECK_ONLY'
                row['observed_sec_disclosure_date']=f['filingDate']
            except Exception as e:row['error']=type(e).__name__+': '+str(e)
            records.append(row);print(issuer,row['fiscal_year'],row['status'],flush=True)
            write_json(out/'source_qualification.json',{'snapshot_sha256':sha(snapraw),'records':records,'status':'IN_PROGRESS','formal_approvals':0,'model_calls':0})
    report={'snapshot_sha256':sha(snapraw),'status':'FINISHED_WITH_REVIEW_REQUIRED','records':records,'counts':dict(Counter(r['status'] for r in records)),'formal_approvals':0,'model_calls':0,'limitations':['SEC filing date establishes a dated record, not first publication.','A different PDF with matching quotes does not establish full source equivalence.','Page matches do not verify precise spans or semantic scope.','Official PDF bytes are preserved locally outside the return ZIP; retain them.','No source metadata, baseline or research approvals are modified.']}
    write_json(out/'source_qualification.json',report)
    with zipfile.ZipFile(archive,'x',zipfile.ZIP_DEFLATED) as z:
        z.write(out/'source_qualification.json','source_qualification.json')
        for p in sorted((out/'metadata').glob('*.json')):z.write(p,'metadata/'+p.name)
    print(json.dumps(report['counts'],indent=2));print('Return archive:',archive)
    return report

def sec_contact(root):
    """Read configuration without interactive input or logging its value."""
    config = dotenv_values(Path(root).resolve() / '.env', interpolate=False)
    contact = (os.environ.get('SEC_CONTACT_EMAIL', config.get('SEC_CONTACT_EMAIL')) or '').strip()
    if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', contact):
        raise ValueError('Set a valid SEC_CONTACT_EMAIL in the project .env or environment.')
    return contact


def periodic_plan_rows(plan):
    """Validate the bounded, accession-specific download inventory; never infer completeness."""
    if plan.get('version')!='periodic-acquisition-1':raise ValueError('Unsupported periodic plan')
    rows=plan['records'];seen=set()
    for r in rows:
        issuer=r['issuer_id'];cik=CIK.get(issuer);a=r['accession'];doc=r['primary_document']
        if cik is None or cik!=r['cik'] or not re.fullmatch(r'\d{10}-\d{2}-\d{6}',a) or not re.fullmatch(r'[A-Za-z0-9_.-]+\.html?',doc,re.I):raise ValueError('Invalid filing identifier')
        if r['url']!=f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{a.replace('-','')}/{doc}":raise ValueError('Unexpected filing URL')
        if (issuer,a) in seen:raise ValueError('Duplicate filing')
        seen.add((issuer,a))
        if r['form'] not in ('10-K','10-Q','10-K/A','10-Q/A') or r['decision'] not in ('ACQUIRE_FOR_UNIFORM_REVIEW','EXCLUDE_AMENDMENT_SCOPE_ONLY'):raise ValueError('Invalid acquisition decision')
        if r['decision']=='EXCLUDE_AMENDMENT_SCOPE_ONLY' and (not r['form'].endswith('/A') or not r.get('reason') or not r.get('original_accession')):raise ValueError('Missing amendment rationale')
        if not r.get('mature_12_case_ids') or r.get('formal_approved') is not False:raise ValueError('Invalid research status')
    for r in rows:
        if r['decision']=='EXCLUDE_AMENDMENT_SCOPE_ONLY' and not any(x['issuer_id']==r['issuer_id'] and x['accession']==r['original_accession'] and x['form']==r['form'][:-2] and x['report_date']==r['report_date'] and x['decision']=='ACQUIRE_FOR_UNIFORM_REVIEW' for x in rows):raise ValueError('Original filing not retained')
    return rows


def check_periodic_html(raw, record):
    """Validate embedded iXBRL identity fields. Missing tags fail closed, not content absence."""
    from bs4 import BeautifulSoup
    if not re.search(br'<(?:html|ix:header)\b',raw[:262144],re.I):raise ValueError('Not filing HTML')
    soup=BeautifulSoup(raw,'html.parser')
    fields=defaultdict(set)
    for tag in soup.find_all(attrs={'name':True}):
        name=str(tag.get('name')).lower()
        if name in ('dei:entitycentralindexkey','dei:documenttype','dei:documentperiodenddate'):
            fields[name].add(norm(tag.get_text(' ',strip=True)))
    if fields['dei:documenttype']!={record['form']}:raise ValueError('Filing form identity mismatch or missing')
    ciks=fields['dei:entitycentralindexkey']
    if not ciks or any(not v.isdecimal() or int(v)!=int(record['cik']) for v in ciks):raise ValueError('Filing CIK identity mismatch or missing')
    # iXBRL dates may be human-formatted; identity proof here is CIK and form, not period parsing.
    return {'cik':record['cik'],'form':record['form'],'embedded_period_text':sorted(fields['dei:documentperiodenddate']),'status':'CIK_FORM_MATCH_PERIOD_PENDING'}


def acquire_periodic(plan_path,out,archive,client_factory):
    """Acquire raw filing bytes, with no LLM, corpus registration or formal approvals."""
    out=Path(out);archive=Path(archive);raw_plan=Path(plan_path).read_bytes();plan=json.loads(raw_plan);rows=periodic_plan_rows(plan)
    if out.exists() or archive.exists():raise FileExistsError('Output already exists; retain it and use a new output path')
    out.mkdir(parents=True);(out/'filings').mkdir();(out/'plan.json').write_bytes(raw_plan);client=client_factory(out)
    results=[]
    def save():
        report={'plan_sha256':sha(raw_plan),'status':'ACQUISITION_REVIEW_REQUIRED','records':results,'counts':dict(Counter(x['status'] for x in results)),'formal_approvals':0,'model_calls':0}
        write_json(out/'acquisition.json',report);return report
    for r in rows:
        rec={**r,'status':'NOT_ACQUIRED'}
        if r['decision']=='EXCLUDE_AMENDMENT_SCOPE_ONLY':rec['status']='EXCLUDED_DOCUMENTED_SCOPE'
        else:
            try:
                raw=client.get(r['url'],100_000_000)
                identity=check_periodic_html(raw,r)
                filename=r['issuer_id']+'_'+r['accession']+'.html'
                path=out/'filings'/filename;path.write_bytes(raw)
                rec.update(status='ACQUIRED_IDENTITY_PARTIAL',file='filings/'+filename,sha256=sha(raw),bytes=len(raw),identity=identity)
            except Exception as e:
                # Do not expose request headers, contact details or downloaded error pages.
                rec.update(status='UNRESOLVED',error_type=type(e).__name__)
        results.append(rec);save();print(r['issuer_id'],r['accession'],rec['status'],flush=True)
    report=save();archive.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(archive,'x',zipfile.ZIP_DEFLATED) as z:
        for p in sorted(out.rglob('*')):
            if p.is_file():z.write(p,p.relative_to(out).as_posix())
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',default='.');p.add_argument('--snapshot',default='docs/corpus_review_evidence/combined_candidate_review.json');p.add_argument('--register',default='docs/corpus_review_evidence/source_date_review.csv');p.add_argument('--periodic-plan');p.add_argument('--out');p.add_argument('--archive');a=p.parse_args()
    try:
        contact=sec_contact(a.root)
    except ValueError as e:
        p.error(str(e))
    factory=lambda out:SecClient(contact,out)
    if a.periodic_plan:
        report=acquire_periodic(a.periodic_plan,a.out or 'output/research/periodic_acquisition',a.archive or 'BankAI_Periodic_Acquisition_Results.zip',factory)
        print(json.dumps(report['counts'],indent=2))
    else:
        run(a.root,a.snapshot,a.register,a.out or 'output/research/source_qualification',a.archive or 'BankAI_Source_Qualification_Results.zip',factory)
if __name__=='__main__':main()
