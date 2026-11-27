"""R5.1 persistent, project-scoped issuer and source catalog.

Registry bootstrap is the original research cohort, not an allow-list. No network
or AI on reads, and unverified identity/URL hints never grant network authority.
"""
from __future__ import annotations
from contextlib import contextmanager
from contextvars import ContextVar
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import urlsplit
import hashlib,json,re,unicodedata

SEEDS={
 'Wells_Fargo':('Wells Fargo','0000072971',('wellsfargo.com','wf.com'),('https://www.wellsfargo.com/about/investor-relations/annual-reports/','https://newsroom.wf.com/English/news-releases/default.aspx'),('Wells Fargo & Company',)),
 'Bank_of_America':('Bank of America','0000070858',('bankofamerica.com',),('https://investor.bankofamerica.com/annual-reports-and-proxy-statements','https://newsroom.bankofamerica.com/content/newsroom/press-releases'),('Bank of America Corporation',)),
 'Citi':('Citigroup','0000831001',('citigroup.com','citi.com'),('https://www.citigroup.com/global/investors','https://www.citigroup.com/global/news/press-release'),('Citigroup Inc.','Citi')),
 'US_Bancorp':('U.S. Bancorp','0000036104',('usbank.com','usbancorp.com'),('https://ir.usbank.com/news-events/news/default.aspx',),('US Bancorp',)),
}
SPONSOR_COHORT=tuple(SEEDS)
TICKERS_URL='https://www.sec.gov/files/company_tickers.json'
ROOT=Path(__file__).resolve().parents[1]
ACTIVE=ContextVar('issuer_catalog_root',default=None)

def norm(s):return re.sub(r'[\W_]+',' ',unicodedata.normalize('NFKC',str(s)).casefold()).strip()
def legal_norm(s):
    # Normalize equivalent suffix spellings without collapsing distinct legal entities.
    value=norm(s)
    for long,short in (('incorporated','inc'),('corporation','corp'),('company','co'),('limited','ltd')):
        value=re.sub(r'\b'+long+r'$',short,value)
    return value
def seeds():return {k:dict(id=k,name=v[0],cik=v[1],domains=list(v[2]),indexes=list(v[3]),aliases=list(v[4]),verification='BOOTSTRAP',ticker=None,receipt=None) for k,v in SEEDS.items()}
def catalog_path(root):return Path(root)/'output/workspace/issuer_catalog.json'
def read(root):
    p=catalog_path(root)
    if not p.exists():return {'version':1,'issuers':{},'sources':{}}
    d=json.loads(p.read_text(encoding='utf8'))
    if d.get('version')!=1 or not isinstance(d.get('issuers'),dict) or not isinstance(d.get('sources'),dict):raise ValueError('Invalid issuer catalog')
    return d

def entries(root=None):
    root=Path(root or ACTIVE.get() or ROOT);out=seeds();data=read(root)['issuers']
    for k,v in data.items():
        if k in out or v.get('id')!=k or not re.fullmatch(r'issuer_[a-f0-9]{24}',k):raise ValueError('Invalid or conflicting dynamic issuer ID')
        out[k]=v
    return out

def labels(root=None):return {k:v['name'] for k,v in entries(root).items()}

@contextmanager
def context(root):
    token=ACTIVE.set(Path(root).resolve())
    try:yield
    finally:ACTIVE.reset(token)

class IssuerMapping(Mapping):
    """Compatibility view for R3/R4; reads from the active project, never writes."""
    def __getitem__(self,k):
        v=entries()[k];return v['cik'],tuple(v['domains']),tuple(v['indexes'])
    def __iter__(self):return iter(entries())
    def __len__(self):return len(entries())

ISSUERS=IssuerMapping()

def registered_rows(root,base):
    extra=read(root)['sources'];return [*base,*[v['row'] for v in extra.values()]]

def names_match(a,b):return bool(legal_norm(a)) and legal_norm(a)==legal_norm(b)

def make_issuer(name):
    name=' '.join(str(name).split())
    if not 2<=len(name)<=160 or not legal_norm(name):raise ValueError('Provide a valid legal issuer name')
    key='issuer_'+hashlib.sha256(legal_norm(name).encode()).hexdigest()[:24]
    return dict(id=key,name=name,cik=None,domains=[],indexes=[],aliases=[],verification='USER_CONFIRMED',ticker=None,receipt=None)

def inspect_document(name,raw,root):
    """Local identity suggestions only, never a provenance or issuer assertion."""
    from sources import r2_parse
    from models import sha256
    if Path(name).suffix.lower() not in {'.pdf','.html','.htm','.mhtml','.mht','.txt'} or not raw or len(raw)>300*1024*1024:raise ValueError('Unsupported or oversized document')
    parsed=r2_parse(name,raw)
    # First two pages or leading HTML blocks, not references deep in a report.
    blocks=[b.text for b in parsed.blocks if getattr(b,'page',None) in (None,1,2)][:35]
    text='\n'.join(blocks)[:16000]
    candidates=[]
    for k,v in entries(root).items():
        matches=[a for a in (v['name'],*v['aliases']) if re.search(r'(?<![A-Za-z0-9])'+re.escape(a)+r'(?![A-Za-z0-9])',text,re.I)]
        if matches:candidates.append({'issuer_id':k,'name':v['name'],'evidence':matches[0]})
    # Prefer title-like lines containing a legal suffix, not a guessed issuer from filename.
    suggestions=[]
    for line in text.splitlines()[:60]:
        line=' '.join(line.split())
        m=re.match(r'^([A-Z][\w&.,’\- ]{1,105}?(?:\bInc\.?|\bCorporation|\bCorp\.?|\bBancorp|\bCompany|\bCo\.?|\bplc|\bLtd\.?|\bN\.A\.))(?=\s|$)',line,re.I) if line[:1].isupper() else None
        if m and len(m.group(1).split())<=12 and m.group(1) not in suggestions:suggestions.append(m.group(1))
    cik=re.search(r'\b(?:CIK|Central Index Key)\s*[:#]?\s*(\d{1,10})\b',text,re.I)
    ticker=re.search(r'\bTrading Symbol(?:\(s\))?\s*[:\n ]+([A-Z]{1,6})\b',text)
    for k,v in entries(root).items():
        if (cik and v['cik']==cik.group(1).zfill(10)) or (ticker and v['ticker']==ticker.group(1)):
            if not any(x['issuer_id']==k for x in candidates):candidates.append({'issuer_id':k,'name':v['name'],'evidence':cik.group(0) if cik and v['cik']==cik.group(1).zfill(10) else ticker.group(0)})
    year=re.search(r'\b(20\d{2})\s+annual\s+report\b|\bannual\s+report\s+(20\d{2})\b',text,re.I)
    kind='ANNUAL_REPORT' if re.search(r'\bannual\s+report\b',text,re.I) else 'FILING' if re.search(r'\bform\s+10-[KQ]\b',text,re.I) else 'OTHER'
    return {'name':Path(name).name,'sha256':sha256(raw),'candidates':candidates,'suggested_issuer':candidates[0]['issuer_id'] if len(candidates)==1 else None,'suggested_name':suggestions[0] if len(suggestions)==1 else '', 'name_candidates':suggestions,'cik_hint':cik.group(1).zfill(10) if cik else None,'ticker_hint':ticker.group(1) if ticker else None,'source_type':kind,'fiscal_year':int(next(x for x in year.groups() if x)) if year and kind=='ANNUAL_REPORT' else None,'excerpt':text[:650]}


def sec_matches(raw,query):
    """Exact ticker/legal-name matching on the official SEC ticker catalog."""
    obj=json.loads(raw);q=norm(query);out=[]
    if not isinstance(obj,dict):raise ValueError('Invalid SEC ticker catalog')
    for row in obj.values():
        if not isinstance(row,dict):continue
        name,ticker,cik=row.get('title',''),row.get('ticker',''),row.get('cik_str')
        if type(cik) is not int or not 0<cik<10**10:continue
        if norm(ticker)==q or names_match(name,query) or (str(query).isdigit() and int(query)==cik):out.append({'name':name,'ticker':ticker,'cik':str(cik).zfill(10)})
    return out


def verified_sec_entry(entry,ticker_raw,submission_raw,cik,receipt):
    hits=[x for x in sec_matches(ticker_raw,cik) if names_match(x['name'],entry['name'])]
    obj=json.loads(submission_raw)
    if not hits or str(obj.get('cik','')).zfill(10)!=cik or not names_match(obj.get('name',''),entry['name']):raise ValueError('SEC legal name/CIK does not match the confirmed issuer')
    domains=[];indexes=[]
    for field in ('website','investorWebsite'):
        url=obj.get(field)
        if not isinstance(url,str) or not url.strip():continue
        if '://' not in url:url='https://'+url
        u=urlsplit(url)
        host=u.hostname or ''
        if u.scheme not in ('http','https') or u.username or u.password or u.port not in (None,443,80) or not re.fullmatch(r'[a-z0-9-]+(?:\.[a-z0-9-]+)+',host) or not re.search(r'[a-z]$',host) or host.endswith(('.local','.internal','.localhost')):continue
        # Trust only exact hosts supplied by SEC, no guessed sibling domains.
        if host not in domains:domains.append(host)
        url='https://'+host+(u.path or '/')
        if url not in indexes:indexes.append(url)
    return {**entry,'name':obj['name'],'aliases':list(dict.fromkeys([*entry['aliases'],entry['name'],*[x['name'] for x in hits]])),'cik':cik,'ticker':hits[0]['ticker'],'domains':domains,'indexes':indexes,'verification':'SEC_VERIFIED','receipt':receipt}

# The probe only grants access to the candidate's exact SEC submission path;
# it is never persisted or used for an unverified issuer's normal acquisition.
PROBE=ContextVar('issuer_cik_probe',default=None)

@contextmanager
def cik_probe(issuer,cik):
    token=PROBE.set((issuer,cik))
    try:yield
    finally:PROBE.reset(token)


def audit_catalog(root):
    """Validate registered source bytes and SEC identity receipts independently.

    Pending local files remain pending; they never count as analyzed or verified.
    """
    from extraction import r2_registry
    from integrity import file_digest
    root=Path(root).resolve();failures=[];checked=0;verified=0
    try:
        all_entries=entries(root);data=read(root)
        rows=r2_registry(root,root/'docs/source_registry.json')
        used=set()
        for k,v in all_entries.items():
            if v['cik']:
                if not re.fullmatch(r'\d{10}',v['cik']) or v['cik'] in used:raise ValueError('Duplicate or invalid issuer CIK')
                used.add(v['cik'])
            if k in SEEDS:continue
            if v['verification']=='SEC_VERIFIED':
                r=v['receipt'];folder=(root/r['path']).resolve()
                if not folder.is_relative_to(root/'output/workspace/issuer_receipts'/k):raise ValueError('SEC receipt outside identity store')
                for field in ('ticker_sha256','submission_sha256'):
                    if not re.fullmatch(r'[a-f0-9]{64}',r[field]):raise ValueError('Invalid identity receipt hash')
                ticker=(folder/'raw'/r['ticker_sha256']).read_bytes();submission=(folder/'raw'/r['submission_sha256']).read_bytes()
                if hashlib.sha256(ticker).hexdigest()!=r['ticker_sha256'] or hashlib.sha256(submission).hexdigest()!=r['submission_sha256']:raise ValueError('SEC identity receipt hash changed')
                rebuilt=verified_sec_entry(v,ticker,submission,v['cik'],r)
                for field in ('name','ticker','cik','domains','indexes'):
                    if rebuilt[field]!=v[field]:raise ValueError('SEC identity registry differs from receipt: '+k)
                expected={TICKERS_URL:r['ticker_sha256'],'https://data.sec.gov/submissions/CIK'+v['cik']+'.json':r['submission_sha256']}
                if not all(any(e.get('url')==u and e.get('status')=='OK' and e.get('sha256')==h for e in r['events']) for u,h in expected.items()):raise ValueError('Missing exact SEC HTTP receipt')
                verified+=1
            elif v['verification']!='USER_CONFIRMED' or v['cik'] or v['domains'] or v['indexes'] or v['receipt']:raise ValueError('Unverified issuer granted official source authority')
        for r in rows:
            if r['issuer_id'] not in all_entries:raise ValueError('Source assigned to unknown issuer')
            if r['file_sha256'] in data['sources']:
                item=data['sources'][r['file_sha256']]
                if item['row']!=r or file_digest(root/r['path'])!=r['file_sha256']:raise ValueError('Registered dynamic source bytes changed')
                checked+=1
        if checked!=len(data['sources']):raise ValueError('Dynamic source catalog coverage mismatch')
    except (OSError,ValueError,TypeError,KeyError,AttributeError) as exc:failures.append(str(exc))
    return {'passed':not failures,'dynamic_sources_checked':checked,'dynamic_sec_identities_checked':verified,'failures':failures,'api_calls':0}
