"""Read-only exploratory study preparation. Explicit AI review decisions are data,
not automatic identity resolution, formal approval, or a new statistical endpoint.
"""
from __future__ import annotations
import argparse, calendar, hashlib, json
from collections import Counter
from datetime import date
from pathlib import Path
from baseline import coding_context, sha
from models import R1ResearchSnapshot, R1Code, R1_CODING_VALUES


def read(p): return json.loads(Path(p).read_bytes())
def add_months(d, n):
    y,m=divmod(d.year*12+d.month-1+n,12)
    return date(y,m+1,min(d.day,calendar.monthrange(y,m+1)[1]))


def build(root, plan):
    root=Path(root); raw=(root/'combined_candidate_review.json').read_bytes()
    snapshot=R1ResearchSnapshot.model_validate_json(raw).model_dump(mode='json')
    context=read(root/'baseline_context.json'); official=read(root/'source_qualification_return.json'); review=read(root/'source_qualification_return_review.json')
    if any(x['snapshot_sha256']!=sha(raw) for x in (context,official,review,plan)): raise ValueError('Snapshot mismatch')
    if plan['context_sha256']!=sha((root/'baseline_context.json').read_bytes()) or plan['qualification_sha256']!=sha((root/'source_qualification_return.json').read_bytes()): raise ValueError('Stale review inputs')
    sources={s['file_sha256']:s for s in snapshot['sources']}; facts={f['fact_id']:f for f in snapshot['facts']}; anchors={a['anchor_id']:a for a in snapshot['anchors']}; packets={p['fact_id']:p for p in context['packets']}; qualification={r['local_sha256']:r for r in official['records']}; origins={r['fact_id']:r for r in review['commitment_origin_review']}
    def dated(h):
        s=sources[h]; r=qualification.get(h)
        if r and r.get('sec_record') and r['status'] in ('EXACT_BYTES_MATCH','DISTINCT_PDF_QUOTE_CHECK_ONLY'):
            return r['sec_record']['filingDate'],'SEC_FILING_DATE_PROXY_NOT_FIRST_PUBLICATION'
        p=s.get('publication')
        if p and p['earliest']==p['latest']:
            return p['earliest'],'LOCAL_DATELINE_PROVENANCE_PENDING'
        return None,'UNKNOWN'
    def source_support(h, aa):
        r=qualification.get(h)
        if not r: return 'NON_ANNUAL_NOT_CHECKED'
        if r['status']=='EXACT_BYTES_MATCH' and r.get('official_pdf_sha256')==h: return 'REPORTED_EXACT_BYTES'
        checks={a['anchor_id']:a for a in r.get('anchor_checks',[])}
        statuses=[]
        for a in aa:
            check=checks.get(a['anchor_id'])
            if not check or check.get('quote_sha256')!=sha(a['quote']): statuses.append('UNCHECKED')
            else: statuses.append(check['status'])
        return 'REPORTED_ALL_QUOTE_MATCHES' if statuses and all(s in ('ONE_PAGE_MATCH','MULTIPLE_PAGES') for s in statuses) else 'UNLOCATED_OR_UNCHECKED'
    def anchor_check(a):
        b=context['blocks'].get(a['file_sha256']+':'+a['block_id'])
        if b is not None and (sha(b['text'])!=a['block_sha256'] or b['text'][a['start']:a['end']]!=a['quote'] or b['locator']!=a['locator']): raise ValueError('Source span mismatch')
    cutoff=date.fromisoformat(plan['cutoff']); seen=set(); rows=[]
    for case in plan['cases']:
        fid=case['origin_fact_id']; p=packets[fid]; h=p['origin_file_sha256']; issuer=p['issuer_id']
        if fid in seen or facts[fid]['kind']!='COMMITMENT' or not case['scope'].strip() or not case['reason'].strip(): raise ValueError('Invalid or duplicate origin')
        seen.add(fid); d,basis=dated(h); d0=date.fromisoformat(d) if d else None
        if d0 and d0>cutoff: raise ValueError('Future origin')
        # Original source only in this pilot; no inferred temporal qualification for other sources.
        if any(context['blocks'][s['block_ref']]['file_sha256']!=h for s in case['selections']): raise ValueError('Pilot coding restricted to original source')
        base=coding_context(context,fid,case['selections']); aa={a['anchor_id']:a for a in base['anchors']}
        codes={}
        if not set(case['codes'])<=set(R1_CODING_VALUES): raise ValueError('Unknown code dimension')
        for field,valid in R1_CODING_VALUES.items():
            item=case['codes'].get(field)
            if item is None:
                code=R1Code(value=None,status='UNASSESSABLE',rationale='Insufficient reviewed contemporaneous scope-specific evidence; absence not established.',anchor_ids=[])
            else:
                val=item['value']; indices=item['selection_indices']
                if not indices or len(set(indices))!=len(indices) or any(type(i) is not int or not 0<=i<len(base['scope_suggestions']) for i in indices): raise ValueError('Invalid selection indices')
                ids=[base['scope_suggestions'][i]['anchor_id'] for i in indices]
                if val is None or type(val) is not type(valid[0]) or val not in valid or val in (0,'NOT_STATED') or not ids: raise ValueError('Pilot only admits positive, source-supported stated values')
                code=R1Code(value=val,status='STATED',rationale=item['rationale'],anchor_ids=ids)
                if not set(code.anchor_ids)<=aa.keys(): raise ValueError('Unknown baseline anchor')
            codes[field]=code.model_dump(mode='json')
        links=[]; seen_links=set()
        for link in case['followups']:
            f=facts[link['fact_id']]; fa=[anchors[i] for i in f['anchor_ids']]; hs={a['file_sha256'] for a in fa}
            if len(hs)!=1 or f['issuer_id']!=issuer or f['fact_id']==fid or f['fact_id'] in seen_links: raise ValueError('Invalid followup')
            seen_links.add(f['fact_id']); eh=next(iter(hs)); ed,eb=dated(eh); e=date.fromisoformat(ed) if ed else None
            for a in fa: anchor_check(a)
            if link['assessment'] not in ('PROGRESS','PARTIAL_REPORTED_VALUE','REPORTED_ADVERSE_RELATED','RELATED_NOT_ATTRIBUTABLE','BASELINE_OR_EARLIER','UNRESOLVED'): raise ValueError('Unknown relation assessment')
            if not link['reason'].strip(): raise ValueError('Relation rationale required')
            window='UNKNOWN'
            if d0 and e:
                window='NOT_LATER' if e<=d0 else ('AFTER_CUTOFF' if e>cutoff else ('WITHIN_12_MONTH_PROXY' if e<=add_months(d0,12) else ('WITHIN_24_MONTH_PROXY_ONLY' if e<=add_months(d0,24) else 'AFTER_24_MONTH_PROXY')))
            links.append({**link,'fact_kind':f['kind'],'modality':f['modality'],'source_type':sources[eh]['source_type'],'source_date_proxy':ed,'source_date_basis':eb,'source_support':source_support(eh,fa),'disclosure_window_proxy':window,'event_period':f['event_period'],'event_chronology_verified':False,'anchors':fa,'formal_pair':False})
        for a in aa.values(): anchor_check(a)
        rows.append({'origin_fact_id':fid,'issuer_id':issuer,'scope':case['scope'],'reason':case['reason'],'source_type':sources[h]['source_type'],'source_url':sources[h]['source_url'],'source_date_proxy':d,'source_date_basis':basis,'origin_source_support':origins[fid]['category'],'mature_12_month_proxy':bool(d0 and add_months(d0,12)<=cutoff),'mature_24_month_proxy':bool(d0 and add_months(d0,24)<=cutoff),'coding':codes,'baseline_anchors':list(aa.values()),'followups':links,'formal_eligible':False,'positive_value_signal':None,'review_status':'AI_ASSISTED_EXPLORATORY_NOT_INDEPENDENT','limitations':case['limitations']})
    # Explicit deferrals do not remove original records or merge identities automatically.
    dispositions={p['fact_id']:{'fact_id':p['fact_id'],'prior_triage':p['triage'],'status':'PENDING_FULL_REVIEW'} for p in packets.values()}
    for r in rows: dispositions[r['origin_fact_id']]['status']='PILOT_CODED_EXPLORATORY'
    for g in plan['groups']:
        ids=g['fact_ids'];
        if len(ids)<2 or len(set(ids))!=len(ids) or any(i not in dispositions or i in seen for i in ids) or len({facts[i]['issuer_id'] for i in ids})!=1 or not g['reason'].strip(): raise ValueError('Invalid deduplication proposal')
        for i in ids:
            if dispositions[i]['status']!='PENDING_FULL_REVIEW': raise ValueError('Overlapping group')
            dispositions[i].update(status='PENDING_GROUP_REVIEW',group_id=g['group_id'])
    for item in plan['reclassification']:
        fid=item['fact_id']
        if dispositions[fid]['status']!='PENDING_FULL_REVIEW' or not item['reason'].strip(): raise ValueError('Conflicting reclassification suggestion')
        dispositions[fid].update(status='RECLASSIFICATION_PROPOSED',reason=item['reason'])
    return {'version':'study-review-1' ,'snapshot_sha256':sha(raw),'cutoff':plan['cutoff'],'review_method':'AI_ASSISTED_EXPLORATORY_NOT_INDEPENDENT','rows':rows,'groups':plan['groups'],'reclassification':plan['reclassification'],'dispositions':list(dispositions.values()),'summary':{'pilot_rows':len(rows),'stated_fields':sum(c['status']=='STATED' for r in rows for c in r['coding'].values()),'total_fields':6*len(rows),'mature_12_month_proxy':sum(r['mature_12_month_proxy'] for r in rows),'mature_24_month_proxy':sum(r['mature_24_month_proxy'] for r in rows),'reviewed_links':sum(len(r['followups']) for r in rows),'dispositions':dict(Counter(r['status'] for r in dispositions.values())),'formal_rows':0,'new_model_calls':0},'limitations':['Pilot selection for workflow development, not representative or independent validation. No confirmed independent commitments, formal dates, or search completeness.','Filing and local dateline proxies are not verified event dates. No binary outcomes or association estimates.','Prior source context does not enter coding without explicit temporal eligibility. All unassessed fields remain null.']}

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--root',type=Path,required=True);ap.add_argument('--plan',type=Path,required=True);ap.add_argument('--out',type=Path,required=True);args=ap.parse_args(); result=build(args.root,read(args.plan));args.out.parent.mkdir(parents=True,exist_ok=True);args.out.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(result['summary'],indent=2))
