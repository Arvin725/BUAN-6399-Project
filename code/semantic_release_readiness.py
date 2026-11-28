"""Canonical product-wide, read-only progress and FOLLOWUP planning audit.
No approval, dispatch, research promotion, or alternative analysis engine.
"""
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
import json, sqlite3, zipfile
import semantic_product_store as p
import semantic_product_decisions as d
import semantic_app_run as app
import semantic_reviewed_pair as pair
from semantic_resolution import canonical,digest,RequestCapacityError
from semantic_product_tracking_audit import endpoint,report_order

BANKS=('Bank_of_America','Citi','US_Bancorp','Wells_Fargo')

def document_queue(db,h):
    ids=set()
    for row in db.execute('SELECT payload FROM product_read_disposition WHERE document_id=?',(h,)):
        ids.update(json.loads(row[0])['claim_ids'])
    decisions={r[0]:r[1] for r in db.execute('SELECT fact_id,status FROM integration_decision') if r[0] in ids}
    # Historical key 'plannable' means eligible for planning, NOT a successful
    # provider plan. Counts must never require constructing a billable packet.
    plans=[x for x in d.eligible_document_facts(db,h) if x in ids]
    if len(plans)!=len(set(plans)) or set(plans)&set(decisions):raise ValueError('Candidate lifecycle partition differs')
    remainder=ids-set(decisions)-set(plans)
    out=dict(total=len(ids),accepted=0,excluded=0,held=0,plannable=len(plans),other_unresolved=len(remainder))
    for val in decisions.values():
        key={'ACCEPTED':'accepted','EXCLUDED':'excluded','PENDING':'held'}.get(val)
        if key is None:raise ValueError('Unexpected candidate status')
        out[key]+=1
    if sum(v for k,v in out.items() if k!='total')!=out['total']:raise ValueError('Incomplete candidate partition')
    return out


def document_planning(db,h):
    """Independent capacity diagnostic. Not a grant, nor evidence of coverage."""
    ids=d.eligible_document_facts(db,h)
    out=dict(eligible_candidates=len(ids),capacity_verified=False,dispatch_authorized=False)
    if not ids:return dict(out,status='NO_ELIGIBLE_CANDIDATES',groups=[])
    try:
        groups=d.plan_document(db,h)
        flat=[x for group in groups for x in group]
        if len(flat)!=len(set(flat)) or set(flat)!=set(ids):raise ValueError('Planned candidate identity inventory differs')
        # A base RESOLVE_BATCH packet can fit while the wrapped group does not.
        # Check the native group contract for each current-state forecast too.
        from semantic_group_plan import journal_request,V2,V4
        revision=db.execute('SELECT 1 FROM product_identity_revision WHERE document_id=?',(h,)).fetchone()
        forecasts=[]
        for g in groups:
            prepare=p.prepare_group_batch if d.catalog_group(db,h) else p.prepare_batch
            q=journal_request(prepare(db,g),V2 if revision else V4)
            size=len(canonical(d.wire_for(q, pair.MODEL)).encode('utf-8'))
            forecasts.append(dict(facts=len(g),request_id=q['request_id'],wire_bytes=size,within_wire_limit=size<=pair.MAX_WIRE))
        within=all(g['within_wire_limit'] for g in forecasts)
        return dict(out,status='CURRENT_CONTEXT_PLANNED_NOT_AUTHORIZED' if within else 'BLOCKED_WIRE_CAPACITY',capacity_verified=within,groups=forecasts)
    except RequestCapacityError:
        return dict(out,status='BLOCKED_REQUEST_CAPACITY',groups=[],reason='Full provider context exceeds unchanged limit; candidates retained')


def followup_inventory(db,root,*,verify_originals=True):
    journal=defaultdict(set)
    for row in db.execute('SELECT request_id,request,status FROM semantic_proposal'):
        q=json.loads(row['request'])
        if q.get('stage')=='FOLLOWUP':
            for x in q['pairs']:journal[(x['earlier_id'],x['later_id'])].add(row['status'])
    result=[];checked={}
    for rec in p.product_records(db):
        item=dict(issuer=rec['issuer'],initiative=rec['name'],initiative_id=rec['id'],details=len(rec['details']),existing_relations=len(rec['links']),pairs=0,journaled=0,unjournaled=0,source_verified=False,eligible_for_new_dispatch=False)
        try:
            q=p.prepare_followups(db,rec['id']);pairs=[(x['earlier_id'],x['later_id']) for x in q['pairs']]
            if len(pairs)!=len(set(pairs)):raise ValueError('Repeated planned pair')
            item.update(pairs=len(pairs),journaled=sum(x in journal for x in pairs),unjournaled=sum(x not in journal for x in pairs),journal_statuses=dict(Counter(s for x in pairs for s in journal[x])),request_id=q['request_id'])
            if not pairs:result.append(item);continue
            if d.fresh_request(db,q)!=q:raise ValueError('Stale canonical FOLLOWUP plan')
            ends={x['id']:endpoint(db,x) for x in rec['details']}
            item['report_order_hints']=dict(Counter(report_order(ends[a],ends[b]) for a,b in pairs))
            wire=d.wire_for(q,pair.MODEL);pair.egress(wire)
            size=len(canonical(wire).encode('utf-8'));item.update(wire_bytes=size,wire_sha=digest(wire),source_count=len(q['sources']))
            for src in q['sources']:
                h=src['document']['id'];doc=p.store._row(db,'document',h)
                if doc['issuer']!=rec['issuer']:raise ValueError('Cross-bank source in tracking plan')
                if verify_originals and h not in checked:
                    try:p.original_bytes(root,doc['path'],h);checked[h]=True
                    except (ValueError,OSError,KeyError):checked[h]=False
                if verify_originals and not checked[h]:raise ValueError('Original source unavailable or changed')
            item['source_verified']=verify_originals
            # An inventory is not a grant. Mixed old/new plans require explicit
            # selection rather than silently charging again for historical pairs.
            item['planning_blocker']=('ALREADY_JOURNALED_PAIRS_PRESENT' if item['journaled'] else 'WIRE_LIMIT' if size>pair.MAX_WIRE else 'REQUIRES_FRESH_APPROVAL')
        except (ValueError,KeyError,TypeError,OSError,sqlite3.Error) as exc:
            item['planning_blocker']=type(exc).__name__+': '+str(exc)[:180]
            try:pair.egress(item['planning_blocker'])
            except ValueError:item['planning_blocker']='Local evidence unavailable; inspect local archive'
        result.append(item)
    return result

def historical_inventory(db,root):
    """Mechanical corpus coverage, not semantic completeness or research qualification."""
    out={b:dict(documents=[],candidate_states=[],candidate_total=0,unreviewed_keep_proposed=0,held=0) for b in BANKS}
    for r in db.execute("""SELECT f.issuer,c.input_status,c.origin,COALESCE(d.status,'UNREVIEWED') AS state,COUNT(*) AS n
        FROM candidate_input c JOIN raw_fact f ON f.id=c.fact_id LEFT JOIN integration_decision d ON d.fact_id=f.id
        GROUP BY f.issuer,c.input_status,c.origin,state ORDER BY f.issuer,c.input_status,c.origin,state"""):
        if r['issuer'] not in out:continue
        b=out[r['issuer']];b['candidate_states'].append(dict(input_status=r['input_status'],origin=r['origin'],state=r['state'],count=r['n']));b['candidate_total']+=r['n']
        if r['state']=='UNREVIEWED' and r['input_status'] in ('KEEP','PROPOSED'):b['unreviewed_keep_proposed']+=r['n']
        if r['state']=='PENDING':b['held']+=r['n']
    rows=db.execute("""SELECT doc.id,doc.issuer,doc.path,
        (SELECT COUNT(*) FROM source_block s WHERE s.document_id=doc.id) AS blocks,
        (SELECT COUNT(DISTINCT fa.fact_id) FROM fact_anchor fa JOIN anchor a ON a.id=fa.anchor_id WHERE a.document_id=doc.id) AS bound_candidates,
        (SELECT COUNT(DISTINCT e.detail_id) FROM detail_evidence e JOIN anchor a ON a.id=e.anchor_id JOIN detail d ON d.id=e.detail_id JOIN initiative i ON i.id=d.initiative_id WHERE a.document_id=doc.id AND i.scope='AI') AS accepted_ai_details
        FROM document doc ORDER BY doc.issuer,doc.id""").fetchall()
    for r in rows:
        if r['issuer'] not in out:continue
        item=dict(document=r['id'],blocks=r['blocks'],bound_candidates=r['bound_candidates'],accepted_ai_details=r['accepted_ai_details'])
        try:p.original_bytes(root,r['path'],r['id']);item['original_verified']=True
        except (ValueError,KeyError,OSError,zipfile.BadZipFile):item['original_verified']=False
        out[r['issuer']]['documents'].append(item)
    for b in out.values():
        b['registered_documents']=len(b['documents']);b['originals_verified']=sum(x['original_verified'] for x in b['documents'])
        b['documents_without_blocks']=sum(not x['blocks'] for x in b['documents'])
        b['review_queue_complete']=b['unreviewed_keep_proposed']==0 and b['held']==0
    return dict(status='MECHANICAL_COVERAGE_NOT_SEMANTIC_COMPLETENESS',by_bank=out,semantic_acceptance=False,formal_research_approval=False)

def audit_snapshot(db,root):
    if db.execute('PRAGMA query_only').fetchone()[0]!=1:raise ValueError('Read-only snapshot required')
    if db.execute('PRAGMA quick_check').fetchone()[0]!='ok' or db.execute('PRAGMA foreign_key_check').fetchone():raise ValueError('Product integrity failure')
    by_bank={b:p.product_metrics(db,b) for b in BANKS}
    jobs=[]
    for row in db.execute('SELECT document_id FROM product_read_job ORDER BY document_id'):
        h=row[0];item=dict(document=h,issuer=p.store._row(db,'document',h)['issuer'])
        item['queue']=document_queue(db,h)
        try:item['planning']=document_planning(db,h)
        except (ValueError,KeyError,TypeError,sqlite3.Error) as exc:item['planning']=dict(status='BLOCKED_PLANNING_INTEGRITY',error_type=type(exc).__name__,dispatch_authorized=False)
        try:
            s=app.snapshot(db,h);item.update(reason=s['reason'],stage=s['stage'],visual_pending=bool(s.get('visual_pending')))
        except (ValueError,KeyError,TypeError,sqlite3.Error) as exc:
            item['blocker']=type(exc).__name__
        jobs.append(item)
    research={'status':'SOURCE_TRACEABILITY_ONLY_NOT_FORMAL_APPROVAL'}
    try:
        from product_release_audit import research_crosswalk
        r=research_crosswalk(db,root)
        research.update({k:r[k] for k in ('origin_leads','exploratory_rows','prior_formal_rows','exact_candidate_matches','exact_accepted_matches','unmatched','candidate_inventory')})
    except (FileNotFoundError,ValueError,KeyError,TypeError,sqlite3.Error) as exc:research['blocker']=type(exc).__name__
    plans=followup_inventory(db,root)
    return dict(status='READ_ONLY_PRODUCT_READINESS_NOT_FORMAL_APPROVAL',metrics=pair.state_metrics(db),by_bank=by_bank,jobs=jobs,followup=plans,followup_totals={k:sum(i[k] for i in plans) for k in ('pairs','journaled','unjournaled')},journal_statuses=dict(db.execute('SELECT status,COUNT(*) FROM semantic_proposal GROUP BY status')),research=research,historical=historical_inventory(db,root),paid_calls=0,formal_research_approval=False)

def main():
    import argparse
    a=argparse.ArgumentParser(description=__doc__);a.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1]);a.add_argument('--out',type=Path,required=True);x=a.parse_args()
    root=x.root.resolve();path=root/p.AREA
    with closing(pair.read_only(path)) as db:
        db.execute('BEGIN');result=audit_snapshot(db,root)
    pair.save_json(x.out,result);print('RETURN:',x.out)
if __name__=='__main__':main()
