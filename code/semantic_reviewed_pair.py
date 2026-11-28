"""Reusable local operator entry point for a reviewed multi-run document.

A single explicitly approved frozen GROUP and its conditional QUALITY request
use the native grant, worker lock, reader and journal. No automatic approval,
retry, visual clearance or use of old residual capacity. Scope verification
and a conservative planning reserve supplement the canonical validation.
"""
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
import argparse, hashlib, json, os, re, sqlite3, zipfile
from decimal import Decimal
import semantic_app_run as app
import semantic_product_decisions as d
import semantic_product_reader as reader
import semantic_product_store as p
from semantic_group_plan import V4
from semantic_pilot import worker_lock
from semantic_resolution import canonical, digest

MODEL='gpt-6-luna'
MAX_WIRE=200000
MAX_OUTPUT=10000
BUDGET=Decimal('0.10')
APPROVAL='APPROVE REVIEWED GROUP QUALITY 2 CALLS $0.10'
_SECRET=re.compile(r'(?:sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{24,}|gh[pousr]_[A-Za-z0-9_]{30,}|github_pat_[A-Za-z0-9_]{30,}|-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----)')
_LOCAL=re.compile(r'(?i)(?:[a-z]:[\\/]+(?:users|projects|windows)[\\/]|/(?:home|mnt/data|Users)/)')


def need(ok,msg):
    if not ok:raise ValueError(msg)


def egress(v):
    if isinstance(v,str):
        need(not _SECRET.search(v) and not _LOCAL.search(v),'Potential secret/local path in request; no dispatch')
        if v[:1] in ('{','['):
            try:obj=json.loads(v)
            except ValueError:return
            egress(obj)
    elif isinstance(v,dict):
        for k,x in v.items():egress(k);egress(x)
    elif isinstance(v,list):
        for x in v:egress(x)


def scope(db,root,h,body):
    """Verify exact original bytes, every cited reference and registry source."""
    from semantic_registry_context import verify_original_support
    issuer=p.store._row(db,'document',h)['issuer'];docs={h}
    need(issuer in {'Bank_of_America','Citi','US_Bancorp','Wells_Fargo'},'Outside four-bank source scope')
    for item in body['sources']:docs.add(item['document']['id'])
    for ref in body['refs'].values():
        did,bid=ref['document_id'],ref['block_id'];docs.add(did)
        block=db.execute('SELECT text,block_sha FROM source_block WHERE document_id=? AND block_id=?',(did,bid)).fetchone()
        need(block is not None and hashlib.sha256(block['text'].encode()).hexdigest()==block['block_sha'],'Original block binding differs')
        if ref['type']=='anchor':
            a=p.store._row(db,'anchor',ref['id'])
            need((a['document_id'],a['block_id'],a['block_sha'],a['quote'])==(did,bid,block['block_sha'],ref['text']) and block['text'][a['start']:a['end']]==ref['text'],'Original anchor binding differs')
        else:
            need(ref['type']=='block' and block['text']==ref['text'],'Original context differs')
    docs.update(verify_original_support(db,body['registry']))
    for did in sorted(docs):
        row=p.store._row(db,'document',did)
        need(row['issuer']==issuer,'Cross-bank source in this proposal')
        if did==h:reader._original(root,db,h)
        else:p.original_bytes(root,row['path'],did)
    return sorted(docs)


def checked_wire(db,root,h,q,model,allowed=None):
    need(model==MODEL and q['stage'] in ('EVENT_GROUP','EVENT_QUALITY'),'Unexpected model or stage')
    body=q['group'] if q['stage']=='EVENT_GROUP' else q['payload']
    docs=scope(db,root,h,body)
    if allowed is not None:need(set(docs)<=set(allowed),'Source scope expanded; no dispatch')
    wire=d.wire_for(q,model);egress(wire);size=len(canonical(wire).encode('utf-8'))
    need(wire['model']==MODEL and wire['store'] is False and wire['max_output_tokens']==MAX_OUTPUT and 0<size<=MAX_WIRE and not wire.get('tools') and not wire.get('service_tier'),'Wire exceeds authorized bounds')
    # Twice the uncached Standard planning rate, serialized bytes as a
    # conservative input estimate; this is NOT a server-side dollar cap.
    reserve=2*(Decimal(size)*Decimal('0.10')+Decimal(MAX_OUTPUT)*Decimal('0.50'))/Decimal(1000000)
    return dict(request_id=q['request_id'],wire_sha=digest(wire),wire_bytes=size,source_documents=docs,reserve_usd=str(reserve))


def prepare(db,root,h):
    state=app.snapshot(db,h)
    need(state.get('reviewed_resume') and state['reason']=='CONTINUATION_AVAILABLE' and state['used']==state['cap'],'No eligible reviewed continuation; reconcile existing state first')
    q=d.next_quality_group(db,h)
    need(q is not None and q['group']['version']==V4 and q['request_id']==state['request_id'],'Current V4 plan differs')
    need(not db.execute('SELECT 1 FROM semantic_proposal WHERE request_id=?',(q['request_id'],)).fetchone(),'Already journaled; no resend')
    model=p.store._row(db,'semantic_run',state['run_id'])['model']
    group=checked_wire(db,root,h,q,model)
    worst_quality=2*(Decimal(MAX_WIRE)*Decimal('0.10')+Decimal(MAX_OUTPUT)*Decimal('0.50'))/Decimal(1000000)
    need(Decimal(group['reserve_usd'])+worst_quality<=BUDGET,'Insufficient reserve for bounded pair')
    return dict(document=h,run_id=state['run_id'],ticket=state['ticket'],used=state['used'],cap=state['cap'],visual_pending=state['visual_pending'],group=group,facts=len(q['fact_ids']),planning_ceiling_usd=str(BUDGET),max_new_attempts=2,formal_research_approval=False)


def preview_remaining(db,root,h,approved_sources):
    """No-cost queue forecast against the CURRENT registry, not a paid grant.

    Every actual pair must be rebuilt and checked after the preceding explicit
    review. This exposes future scope/size obstacles together rather than after
    one paid dispatch at a time. Does not create proposals or change the DB.
    """
    from semantic_group_plan import journal_request
    state=app.snapshot(db,h)
    result=dict(state=state,groups=[],forecast_only=True,paid_calls=0,
                requires_replan_after_review=True)
    allowed=set(approved_sources)
    worst_quality=2*(Decimal(MAX_WIRE)*Decimal('0.10')+Decimal(MAX_OUTPUT)*Decimal('0.50'))/Decimal(1000000)
    model=reader._job(db,h)['model']
    groups=d.plan_document(db,h)
    for ordinal,ids in enumerate(groups,1):
        item=dict(ordinal=ordinal,facts=len(ids),fact_ids=list(ids),eligible=False)
        try:
            q=journal_request((p.prepare_group_batch if d.catalog_group(db,h) else p.prepare_batch)(db,ids),V4)
            wire=checked_wire(db,root,h,q,model,allowed)
            reserve=Decimal(wire['reserve_usd'])+worst_quality
            item.update(wire,planning_reserve_usd=str(reserve),eligible=reserve<=BUDGET)
            if reserve>BUDGET:item['blocker']='Insufficient reserve for bounded pair'
        except (ValueError,KeyError,TypeError,sqlite3.Error) as exc:
            item['blocker']=type(exc).__name__+': '+str(exc)[:500]
        result['groups'].append(item)
    return result


def state_metrics(db):
    return dict(metrics=p.product_metrics(db),relations=db.execute('SELECT COUNT(*) FROM product_relation').fetchone()[0])


def prior_rows(db,h):
    return {row['request_id']:dict(row) for row in db.execute('SELECT j.* FROM semantic_proposal j JOIN product_document_run b ON b.run_id=j.run_id WHERE b.document_id=?',(h,))}


def run_pair(db,root,plan,allowed,*,confirmed=False,send=None,record=None):
    """Call under the canonical worker lock, with explicit owner approval.

    `send` exists only for native engineering fixtures. Production passes None.
    `record` records each completed phase in the operator's recovery archive.
    """
    need(confirmed is True,'Explicit fresh pair authorization required')
    h=plan['document'];root=Path(root).resolve()
    need(prepare(db,root,h)==plan and set(plan['group']['source_documents'])==set(allowed),'Exact plan or source allowlist changed')
    before=state_metrics(db);old=prior_rows(db,h);run=plan['run_id'];initial=plan['cap']
    rid=plan['group']['request_id'];q=d.next_quality_group(db,h)
    d.authorize_continuation(db,h,run,'reviewed-pair-'+plan['ticket'],initial,expected_request_id=rid,text_layer_only=plan['visual_pending'])
    cap=d.effective_cap(db,run);need(cap==initial+2,'Unexpected continuation cap')
    results=[]
    def phase(request,info,used):
        need(not db.execute('SELECT 1 FROM semantic_proposal WHERE request_id=?',(request['request_id'],)).fetchone(),'Already journaled; no resend')
        if record:record('DISPATCH_INTENDED',dict(used_before=used,**info))
        reader.advance(db,root,h,run,cap,send=send,stop_at=used+1,expected_request_id=request['request_id'],expected_wire_sha=info['wire_sha'])
        row=d._get(db,request['request_id']);need(row['run_id']==run and row['wire_sha']==info['wire_sha'],'New journal differs')
        result=dict(info,status=row['status'],error=row['error'],usage=None)
        if row['receipt']:
            env=json.loads(row['receipt']);need(env['request_sha256']==row['wire_sha'],'Receipt binding differs');result['usage']=env['provider'].get('usage')
        results.append(result)
        if record:record('RECEIPT_STATE',result)
        return row
    g=phase(q,plan['group'],initial)
    stop='GROUP_REVIEW_REQUIRED'
    if g['status']=='PENDING_REVIEW':
        from semantic_product_quality import prepare as prepare_quality
        k=prepare_quality(db,rid)
        need(k['parent_id']==rid and k['document_id']==h,'Quality parent differs')
        info=checked_wire(db,root,h,k,MODEL,allowed)
        need(Decimal(plan['group']['reserve_usd'])+Decimal(info['reserve_usd'])<=BUDGET,'Quality reserve exceeds approval')
        current=app.snapshot(db,h)
        need(current['stage']=='EVENT_QUALITY' and current['request_id']==k['request_id'],'Native quality state differs')
        qr=phase(k,info,initial+1)
        stop='QUALITY_PENDING_REVIEW' if qr['status']=='QUALITY_PENDING_REVIEW' else 'QUALITY_REVIEW_REQUIRED'
    need(state_metrics(db)==before and all(d._get(db,key)==val for key,val in old.items()),'Existing product or journal changed')
    return dict(status=stop,attempts=results,paid_calls=len(results),metrics=before,app=app.snapshot(db,h),visual_clearance=False,formal_research_approval=False,product_approved=False)


def read_only(path):
    db=sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True);db.row_factory=sqlite3.Row;db.execute('PRAGMA query_only=ON');return db


def save_json(path,obj):
    with path.open('x',encoding='utf-8') as f:
        json.dump(obj,f,ensure_ascii=False,indent=2);f.flush();os.fsync(f.fileno())


def validate_preauthorization(plan, allowed, authorization):
    """Check the owner-approved routine policy against the exact current plan.

    The local caller records the real owner's instruction, not a fabricated
    typed confirmation. This is scope checking, not user authentication.
    No new authority arises from old run capacity or previous receipts.
    """
    need(isinstance(authorization,dict),'Missing explicit owner preauthorization')
    need(authorization.get('kind')=='OWNER_PREAUTHORIZED_ROUTINE_PAIR' and authorization.get('owner_instruction') and authorization.get('recorded_date'),'Owner preauthorization evidence required')
    need(authorization.get('document')==plan['document'] and authorization.get('model')==MODEL,'Preauthorized document or model differs')
    need(authorization.get('max_new_attempts')==2 and Decimal(str(authorization.get('planning_ceiling_usd','0')))==BUDGET,'Preauthorized pair ceiling differs')
    need(plan['max_new_attempts']==2 and Decimal(plan['planning_ceiling_usd'])==BUDGET,'Current plan exceeds routine pair ceiling')
    need(authorization.get('request_id')==plan['group']['request_id'] and authorization.get('wire_sha')==plan['group']['wire_sha'],'Preauthorized request binding differs')
    need(set(allowed)==set(plan['group']['source_documents']) and set(allowed)<=set(authorization.get('approved_source_ids',[])),'Preauthorized source scope expanded')
    return dict(authorization)


def operator(root,h,*,expected=None,allow_sources=None,execute=False,installation=None,preauthorization=None):
    """Use typed approval, or an explicit scoped owner preauthorization."""
    root=Path(root).resolve();path=(root/p.AREA).resolve(strict=True)
    need(path.is_relative_to(root),'Unsafe product path')
    with worker_lock(path),closing(read_only(path)) as db:
        plan=prepare(db,root,h)
        if expected is not None:
            need(all(plan['group'][k]==v for k,v in expected.items()),'Initial frozen group changed; no dispatch')
        print('PLAN:',json.dumps(plan,ensure_ascii=False),flush=True)
        if not execute:return plan
        need(allow_sources is not None and set(allow_sources)==set(plan['group']['source_documents']),'Explicit approved source IDs required')
        for did in plan['group']['source_documents']:
            doc=p.store._row(db,'document',did)
            labels=[json.loads(x[0]) for x in db.execute('SELECT metadata FROM disclosure WHERE document_id=?',(did,))]
            print('SOURCE:',did,doc['issuer'],json.dumps([{k:m.get(k) for k in ('source_name','source_type','fiscal_year','publication')} for m in labels],ensure_ascii=False),flush=True)
        print('Exact new group and only its conditional quality review; at most two attempts, each <=200,000 serialized bytes, 10,000 output tokens, same listed public original/excerpts and registry only. No retry, no auto approval; visual review remains pending if flagged. The USD ceiling is a planning reserve, not a provider hard cap.',flush=True)
        if preauthorization is None:
            try:answer=input('Confirm these are approved public sources. Type '+APPROVAL+' or Enter to stop: ').strip()
            except EOFError:answer=''
            if answer!=APPROVAL:
                print('CANCELLED: no new authorization or calls.',flush=True);return plan
            approval_basis=dict(kind='TYPED_OWNER_APPROVAL',approval=APPROVAL)
        else:
            approval_basis=validate_preauthorization(plan,allow_sources,preauthorization)
            approval_basis['approval']='OWNER_PREAUTHORIZED_ROUTINE_PAIR'
            print('PREAUTHORIZED: exact bounded pair, no additional input required.',flush=True)
        # Configuration checked before reservation; never print credentials.
        from dotenv import load_dotenv
        load_dotenv(root/'.env',override=False)
        ep=urlsplit(os.getenv('OPENAI_BASE_URL') or 'https://api.openai.com/v1')
        need(bool(os.getenv('OPENAI_API_KEY')) and ep.scheme=='https' and ep.netloc=='api.openai.com' and ep.path.rstrip('/')=='/v1' and not ep.query and not ep.fragment,'Local API configuration unavailable or unexpected endpoint')
        archive=(root/'BankAI_Archive').resolve(strict=True);need(archive.is_relative_to(root),'Unsafe archive')
        stamp=datetime.now().strftime('%Y%m%d_%H%M%S_%f');work=archive/('reviewed-pair-'+stamp);work.mkdir()
        with closing(sqlite3.connect(work/'production-before.sqlite3')) as dest:db.backup(dest)
        approval=dict(plan,approval=approval_basis['approval'],authorization_basis=approval_basis,approved_at=datetime.now(timezone.utc).isoformat(),approved_source_ids=sorted(allow_sources))
        save_json(work/'APPROVAL.json',approval)
        events=[]
        def record(stage,event):
            events.append(dict(stage=stage,**event));save_json(work/f'event-{len(events):02}.json',events[-1])
        report=dict(status='STOP_NO_RETRY',document=h,visual_clearance=False,formal_research_approval=False,product_approved=False)
        if installation is not None:report['installation']=installation
        # One writer and the same worker lock for all native operations.
        with closing(p.open_product(path)) as writable:
            try:
                reader.prepare_workspace(writable,root)
                need(prepare(writable,root,h)==plan,'Historical sync or source changed; no dispatch')
                report.update(run_pair(writable,root,plan,allow_sources,confirmed=True,record=record))
            except Exception as exc:
                message=str(exc)[:1200]
                if _SECRET.search(message) or _LOCAL.search(message):message='Local diagnostic detail omitted from export'
                report.update(status='STOP_NO_RETRY',error_type=type(exc).__name__,error=message)
                print('STOP_NO_RETRY:',type(exc).__name__,flush=True)
            report['new_journal_attempts']=writable.execute('SELECT COUNT(*) FROM semantic_proposal WHERE run_id=?',(plan['run_id'],)).fetchone()[0]-plan['used']
            report['current_state']=app.snapshot(writable,h)
            report['metrics']=state_metrics(writable)
            report['events']=events
            save_json(work/'RESULT.json',report)
            with closing(sqlite3.connect(work/'production-after.sqlite3')) as dest:writable.backup(dest)
            out=Path.home()/'Downloads'/('BankAI_Reviewed_Pair_Result_'+stamp+'.zip')
            reader.export(writable,root,h,out)
            with zipfile.ZipFile(out,'a',zipfile.ZIP_DEFLATED) as z:
                z.writestr('reviewed_pair_approval.json',json.dumps(approval,ensure_ascii=False,indent=2))
                z.writestr('reviewed_pair_result.json',json.dumps(report,ensure_ascii=False,indent=2))
            with zipfile.ZipFile(out) as z:
                need(z.testzip() is None,'Export integrity failure')
                for name in z.namelist():
                    if name.endswith('.json'):egress(json.loads(z.read(name)))
            print('RESULT:',json.dumps(report,ensure_ascii=False),flush=True);print('RETURN:',out,flush=True)
            return report


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1]);ap.add_argument('--document',required=True);ap.add_argument('--execute',action='store_true');ap.add_argument('--expected-request');ap.add_argument('--expected-wire');ap.add_argument('--allow-source',action='append')
    args=ap.parse_args();expected=None
    if args.execute:
        if not args.expected_request or not args.expected_wire or not args.allow_source:ap.error('Run a free plan first; execute requires exact request, wire hash and approved source IDs')
        expected=dict(request_id=args.expected_request,wire_sha=args.expected_wire)
    operator(args.root,args.document,expected=expected,allow_sources=args.allow_source,execute=args.execute)

if __name__=='__main__':main()
