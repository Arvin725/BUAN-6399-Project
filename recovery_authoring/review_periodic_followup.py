"""Scoped offline review of retrieved leads, not exhaustive source recall or approval."""
import io,json,hashlib,zipfile,re,unicodedata
from pathlib import Path
from collections import Counter
from datetime import date
from review_periodic_return import extract
ROOT=Path(__file__).resolve().parents[1]; E=ROOT/'docs/corpus_review_evidence'; BASE=ROOT.parent
sha=lambda b:hashlib.sha256(b if isinstance(b,bytes) else b.encode()).hexdigest()
def read(name): return json.loads((E/name).read_bytes())
def words(s): return ' '.join(re.findall(r'[^\W_]+',unicodedata.normalize('NFKC',s).casefold()))
# Passage-level judgments for the pinned review, keyed by original accession:block ordinal.
# The numerical labels below are authoring indices only, resolved to actual source refs
# and validated against the full pinned review. Not a runtime classifier.
GROUPS=[
('ACCOUNTING_OR_OTHER_SCOPE',[1,15,22,38,47],'Capital accounting or cross-border reporting, not the regulatory-remediation initiative.'),
('GENERAL_RISK_CONTEXT',[2,6,16,20,23,28,39,41,42,43,46],'Risk factors, potential consequences or broad risk framework; no realized initiative-specific value.'),
('GOVERNANCE_TRACKING_CONTEXT',[3,12,13,14,17,24,35,36,37,44,49],'Programme oversight, reporting, incentives or role evidence disclosed after origin proxy; no baseline backfill or realized value.'),
('LEGACY_ORDER_CONTEXT',[4,18],'Reports the 2020 consent orders; predates this case baseline, not a new follow-up event.'),
('ADVERSE_REPEAT_GROUP',[5,11,25,27,32,45,50],'July 2024 consent-order/deficiency disclosure; same event cluster, not independent positive or negative endpoint.'),
('CONTINUATION_OR_TARGET',[7,9,10,21,29,31],'Target or continuing forward action; not achieved value. Adjacent fragments 9 and 10 form one statement.'),
('INVESTMENT_CONTEXT',[8,19],'Programme investments or expenses; not realized financial benefit or initiative failure.'),
('MIXED_PROGRESS_AND_ADVERSE_CONTEXT',[26],'Programme progress plus need to accelerate after July orders; not a new independent event or quantified value.'),
('DEPLOYMENT_PROGRESS',[30,33,34],'Implementation progress, data onboarding coverage, or platform launch; capability/coverage is not measured improvement.'),
('SCOPE_PENDING_RESOLUTION_PLAN',[40],'Resolution-plan shortcomings and data context; specific regulatory-reporting commitment attribution unresolved; not merged into July consent-order event.'),
('HEADING_OR_REFERENCE',[48,51],'Programme heading or exhibit reference alone; no realized value.'),
('ISSUER_NAME_FALSE_HIT',list(range(52,78)),'Wells Fargo issuer name or general capital, staff or corporate context; not the Fargo customer assistant rollout.'),
('PRE_ORIGIN_UNRELATED_ORDER',[78,98,119],'December 2022 auto/deposit/mortgage consent order is earlier than the platform-refresh baseline and does not identify the refreshed platform.'),
('PORTFOLIO_METRIC_SCOPE_MISMATCH',[*range(79,89),*range(99,110),*range(120,130)],'Auto portfolio credit losses, balances, delinquency or securitization; does not identify the decisioning platform or its attributable value.'),
('ACCOUNT_SWEEP_SCOPE_MISMATCH',[89,110,130],'Investment-advisory cash sweep at account opening is not digital onboarding in branches.'),
('LENDING_SCOPE_MISMATCH',[*range(90,98),*range(111,119),*range(131,141)],'Mortgage origination revenue, interest-rate risk, FICO process or general lending business; no attributable business-lending digitization result.'),
]
def main():
    r=read('periodic_return_review.json');prior=read('periodic_targeted_adjudication.json');study=read('study_review_reconstructed_result.json');plan=read('periodic_acquisition_plan.json')
    review_hash=sha((E/'periodic_return_review.json').read_bytes());assert review_hash==prior['review_sha256'];assert len(r['leads'])==140
    source={f['accession']:f for f in r['filings']};cases={x['origin_fact_id']:x for x in study['rows']}
    old={(x['case_id'],x['block_ref']):x for x in prior['reviewed_passages']};rows={}
    for cat,indices,reason in GROUPS:
        for i in indices:
            assert i not in rows
            l=r['leads'][i-1];b=r['block_index'][l['block_ref']];f=source[b['accession']];c=cases[l['case_id']]
            assert sha(b['text'])==b['text_sha256'] and b['file_sha256']==f['sha256'] and c['issuer_id']==f['issuer_id']
            row={'case_id':l['case_id'],'block_ref':l['block_ref'],'text_sha256':b['text_sha256'],'source_sha256':b['file_sha256'],'filing_date':f['filing_date'],'days_from_origin_proxy':(date.fromisoformat(f['filing_date'])-date.fromisoformat(c['source_date_proxy'])).days,'category':cat,'reason':reason,'review_status':'AI_ASSISTED_SCOPED_PASSAGE_REVIEW','formal_approved':False,'positive_value_signal':None}
            if (l['case_id'],l['block_ref']) in old:
                prev=old[(l['case_id'],l['block_ref'])]; assert prev['text_sha256']==b['text_sha256'];row['prior_detailed_review']=prev
            if i==33:row['specific_note']='Approximately 76% of all product data onboarded to redistribution platforms with stronger controls: adoption/coverage, not measured data-quality improvement.'
            if i==34:row['specific_note']='New regulatory reporting platform launched with advanced capabilities: deployment, not observed quality or efficiency gains.'
            if i==32:row['specific_note']='Also reports governance/structure changes and increased investment in response to earlier shortcomings.'
            if i in [5,11,25,27,32,45,50]:row['event_cluster']='citi-july-2024-consent-orders'
            rows[i]=row
    assert set(rows)==set(range(1,141)); reviewed=[rows[i] for i in sorted(rows)];assert len({(x['case_id'],x['block_ref']) for x in reviewed})==140
    # Same fiscal-period earlier filings: literal text checks, not a proof of earliest disclosure.
    uat=BASE/'BankAI_Integration_UAT_Results.zip';assert sha(uat.read_bytes())==r['uat_sha256'];checks=[]
    with zipfile.ZipFile(uat) as outer, zipfile.ZipFile(io.BytesIO(outer.read('BankAI_Periodic_Acquisition_Results.zip'))) as a:
        for f in plan['records']:
            if f['form']!='10-K':continue
            eligible=[c for c in cases.values() if c['baseline_anchors'][0]['file_sha256']==f['existing_ars']['local_sha256']]
            if not eligible:continue
            ref=source[f['accession']];raw=a.read(ref['file']);assert sha(raw)==ref['sha256'];tree,blocks,fields=extract(raw)
            txt=' '+words(' '.join(t for _,t in blocks))+' '
            for c in eligible:
                anchor=c['baseline_anchors'][0]; phrase=words(anchor['quote']); assert phrase
                # Check the actual original span AND largest contemporaneous excerpt (when available).
                context=max((a for a in c['baseline_anchors'] if a['file_sha256']==anchor['file_sha256']),key=lambda a:len(a['quote']))
                needle=' '+phrase+' '; hits=txt.count(needle);ctx_hits=txt.count(' '+words(context['quote'])+' ')
                matches=[]
                if hits:
                    for j,(node,t) in enumerate(blocks):
                        if needle in ' '+words(t)+' ':
                            matches.append({'block_ordinal':j+1,'xpath':tree.getroottree().getpath(node),'text':t,'text_sha256':sha(t)})
                checks.append({'case_id':c['origin_fact_id'],'scope':c['scope'],'ars_proxy':c['source_date_proxy'],'earlier_filing_date':f['filing_date'],'earlier_accession':f['accession'],'earlier_file_sha256':ref['sha256'],'origin_quote':anchor['quote'],'origin_quote_normalized_occurrences':hits,'longer_context_quote':context['quote'],'longer_context_occurrences':ctx_hits,'single_block_matches':matches,'decision':'REVIEW_MATCH_SCOPE_BEFORE_ANY_PROXY_CHANGE' if hits else 'NO_LITERAL_MATCH_IN_PRIMARY_HTML_NOT_ABSENCE','formal_date_changed':False})
    assert len(checks)==8
    out={'version':'periodic-followup-review-1','input_review_sha256':review_hash,'prior_adjudication_sha256':sha((E/'periodic_targeted_adjudication.json').read_bytes()),'reviewed':reviewed,'category_counts':dict(Counter(x['category'] for x in reviewed)),'earlier_filing_origin_checks':checks,'limitations':['AI-assisted bounded passage review of retrieved leads only, not comprehensive review of 28 filings or proof of no outcome. Grouped judgments are research notes, not production rules.','Literal normalized matching may miss paraphrase, formatting differences or linked exhibits; a hit does not establish identical scope or earliest publication.','No approval, no new formal endpoints or changes to the original 22 cases.'],'model_calls':0,'formal_approvals':0}
    (E/'periodic_followup_review.json').write_text(json.dumps(out,ensure_ascii=False,indent=2)+'\n',encoding='utf-8');print(json.dumps(out['category_counts'],indent=2));print([(x['scope'],x['origin_quote_normalized_occurrences'],x['longer_context_occurrences']) for x in checks])
if __name__=='__main__':main()
