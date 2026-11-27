"""Offline research authoring, not the production parser or an eligibility decision."""
import io,json,zipfile,hashlib,gzip,re,unicodedata,sys
from pathlib import Path
from datetime import datetime
from collections import Counter
from lxml import html
ROOT=Path(__file__).resolve().parents[1]; E=ROOT/'docs/corpus_review_evidence'; BASE=Path(sys.argv[1]) if len(sys.argv)>1 else ROOT.parent
sha=lambda b:hashlib.sha256(b if isinstance(b,bytes) else b.encode()).hexdigest()
norm=lambda s:' '.join(s.split())
# Explicit case-specific lexical probes, defined by pre-existing scopes, not outcomes.
PATTERNS={
'r2f_93cde205030b3e190a20':r'digital(?:ly)? (?:account opening|open accounts)|(?:open|opening) (?:new )?accounts? (?:digitally|online)|digital account.opening',
'r2f_fa4cd73324d377a1087e':r'cashpro chat|credit inquir',
'r2f_702b95e583a2411971bb':r'token services|tokeniz(?:ed|ation)|smart contracts?',
'r2f_f627cbac0b0aabaa0c23':r'contact cent(?:er|re)|call cent(?:er|re)',
'r2f_f459dc6304cdf7515c25':r'code.review|code writing|software develop|developer productivity|engineers? use ai|coding assistant',
'r2f_7e4f91ad71007f98e37c':r'personali[sz](?:ation|ed|ing)|targeted marketing',
'r2f_878c915f067935e4b265':r'fraud (?:identification|detection|prevention)|detect(?:ing|ion of)? fraud',
'r2f_4c3321e4915cc592c052':r'\bfargo\b(?!\s*(?:&|and|company|bank|securities))|virtual assistant',
'r2f_64a39a1a05f328f09c2e':r'cashpro search|cashpro|investigation function',
'r2f_1d13a4ae921995ef94f3':r'regulatory reporting|data quality|data remediation|transformation (?:program|initiative|effort)',
'r2f_b695518b68466c35d2c8':r'fraud prevention|fraud detection|fraud mitigation|fraud technology',
'r2f_01cda3ecf7c5787c0d15':r'auto.lending|auto loan|auto decision|auto lending platform',
'r2f_9af3f0cd527f7c14a5a7':r'digital onboarding|digital account.opening|digitally open|account opening|branch onboarding',
'r2f_36a2fad9f919456d1b60':r'\bvantage\b|commercial electronic office',
'r2f_b3667ecbf75e278e25f8':r'business lending|loan origination|loan servicing|lending platform',
}
GENERAL=re.compile(r'\b(?:generative ai|genai|artificial intelligence|machine learning|digital transformation|automat(?:ion|ed|ing)|tokeni[sz]\w+|blockchain|virtual assistant)\b',re.I)
BLOCKS=set('p li blockquote h1 h2 h3 h4 h5 h6 td th caption dt dd div section article main header footer nav aside pre body'.split())
SKIP={'script','style','template','ix:header','ix:hidden','head','noscript'}
def extract(raw):
    tree=html.fromstring(raw); groups=[]; last=None
    def add(owner,txt):
        nonlocal last
        if not txt or not txt.strip():return
        if owner is not last:groups.append([owner,[]]);last=owner
        groups[-1][1].append(txt)
    def walk(node,owner):
        if not isinstance(node.tag,str):return
        tag=node.tag.lower();style=re.sub(r'\s+','',node.get('style','').lower())
        if tag in SKIP or 'display:none' in style or 'visibility:hidden' in style or node.get('hidden') is not None:return
        if tag in BLOCKS:owner=node
        add(owner,node.text)
        for child in node:
            walk(child,owner);add(owner,child.tail)
    body=tree.find('body');body=body if body is not None else tree
    walk(body,body)
    blocks=[]
    for node,parts in groups:
        t=norm(' '.join(parts))
        if t:blocks.append((node,t))
    fields={k:sorted({norm(' '.join(n.itertext())) for n in tree.xpath('//*[@name]') if n.get('name','').lower()==k}) for k in ('dei:entitycentralindexkey','dei:documenttype','dei:documentperiodenddate')}
    return tree,blocks,fields

def shingles(text,n=8):
    tokens=re.findall(r'[^\W_]+',unicodedata.normalize('NFKC',text).casefold())
    return set(zip(*(tokens[i:] for i in range(n))))
def main():
    uat=BASE/'BankAI_Integration_UAT_Results.zip'; z=zipfile.ZipFile(uat); assert z.testzip() is None
    a=zipfile.ZipFile(io.BytesIO(z.read('BankAI_Periodic_Acquisition_Results.zip'))); assert a.testzip() is None
    planraw=a.read('plan.json');assert planraw==(E/'periodic_acquisition_plan.json').read_bytes();plan=json.loads(planraw);acq=json.loads(a.read('acquisition.json'));assert sha(planraw)==acq['plan_sha256']
    assert len(plan['records'])==len(acq['records'])==29
    prov=json.loads((E/'baseline_cache_provenance.json').read_bytes());study=json.loads((E/'study_review_reconstructed_result.json').read_bytes());cases={r['origin_fact_id']:r for r in study['rows']}; assert sha((E/'study_review_reconstructed_result.json').read_bytes())==plan['study_sha256']
    assert set(PATTERNS)=={r['origin_fact_id'] for r in study['rows'] if r['mature_12_month_proxy']}
    results=[];leads=[];block_index={};
    for rec,pl in zip(acq['records'],plan['records']):
        assert all(rec[k]==v for k,v in pl.items())
        if 'file' not in rec:
            assert rec['status']=='EXCLUDED_DOCUMENTED_SCOPE';continue
        raw=a.read(rec['file']);assert sha(raw)==rec['sha256'] and len(raw)==rec['bytes'];tree,blocks,fields=extract(raw)
        assert fields['dei:documenttype']==[rec['form']];assert {int(x) for x in fields['dei:entitycentralindexkey']}=={int(rec['cik'])}
        periods={datetime.strptime(re.sub(r'\s*,\s*',', ',p),'%B %d, %Y').date().isoformat() for p in fields['dei:documentperiodenddate']};assert periods=={rec['report_date']}
        report={'accession':rec['accession'],'issuer_id':rec['issuer_id'],'form':rec['form'],'filing_date':rec['filing_date'],'report_date':rec['report_date'],'sha256':rec['sha256'],'url':rec['url'],'file':rec['file'],'bytes':len(raw),'embedded_identity':fields,'block_count':len(blocks),'general_keyword_blocks':sum(bool(GENERAL.search(t)) for _,t in blocks),'case_matches':[],'formal_approved':False}
        all_text='\n'.join(t for _,t in blocks)
        if rec['form']=='10-K':
            h=rec['existing_ars']['local_sha256'];pinned,archive,member=prov[h][0];b=gzip.decompress(zipfile.ZipFile(BASE/archive).read(member));assert sha(b)==pinned;ars=json.loads(b);assert ars['file_sha256']==h
            x=shingles(all_text);y=shingles('\n'.join(k['text'] for k in ars['blocks']));shared=len(x&y)
            report['overlap']={'method':'unique normalized contiguous 8-word shingles, full extracted text; order, PDF/OCR and tables affect results; not semantic equivalence','ars_sha256':h,'cache_payload_sha256':pinned,'filing_shingles':len(x),'ars_shingles':len(y),'shared':shared,'filing_fraction':shared/len(x),'ars_fraction':shared/len(y)}
        for fid in rec['mature_12_case_ids']:
            assert fid in cases and cases[fid]['issuer_id']==rec['issuer_id'];pattern=re.compile(PATTERNS[fid],re.I)
            hits=[i for i,(node,t) in enumerate(blocks) if pattern.search(t)]
            # Fargo is also part of issuer name: narrow this probe to assistant-related passages, keep all lexical count.
            if fid=='r2f_4c3321e4915cc592c052':hits=[i for i in hits if re.search(r'virtual assistant|\bFargo[™®]|(?:assistant|launch|roll|app|customer|interaction).{0,60}\bFargo\b|\bFargo\b.{0,60}(?:assistant|launch|roll|app|customer|interaction)',blocks[i][1],re.I)]
            report['case_matches'].append({'case_id':fid,'scope':cases[fid]['scope'],'hit_count':len(hits),'review_status':'LEXICAL_NAVIGATION_ONLY'})
            for i in hits:
                node,t=blocks[i];key=rec['accession']+':'+str(i+1)
                if key not in block_index:
                    block_index[key]={'accession':rec['accession'],'file_sha256':rec['sha256'],'block_ordinal':i+1,'xpath':tree.getroottree().getpath(node),'text':t,'text_sha256':sha(t),'previous_text':blocks[i-1][1] if i else '', 'next_text':blocks[i+1][1] if i+1<len(blocks) else ''}
                leads.append({'case_id':fid,'block_ref':key,'status':'PENDING_SEMANTIC_REVIEW'})
        results.append(report); print(rec['issuer_id'],rec['accession'],len(blocks),report['general_keyword_blocks'],sum(k['hit_count'] for k in report['case_matches']),round(report.get('overlap',{}).get('filing_fraction',0),3),flush=True)
    out={'version':'periodic-offline-review-1','uat_sha256':sha(uat.read_bytes()),'plan_sha256':sha(planraw),'installation':json.loads(z.read('integration_report.json')),'smoke':json.loads(z.read('smoke.json')),'filings':results,'patterns':PATTERNS,'general_probe':GENERAL.pattern,'block_index':block_index,'leads':leads,'limitations':['Lexical probes are not exhaustive; no hit is not no outcome. HTML text grouping is exploratory; images, CSS rendering and table context require separate review.','Filing dates are proxy disclosure dates, not event dates; no baseline or formal outcome changed.','8-word overlap uses unique shingles from extracted text, not percentage duplicate pages or semantic equivalence.'],'model_calls':0,'formal_approvals':0}
    dest=E/'periodic_return_review.json';dest.write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding='utf-8');print('TOTAL',len(results),sum(r['block_count'] for r in results),sum(len(r['case_matches']) for r in results),len(leads),len(block_index))
if __name__=='__main__':main()
