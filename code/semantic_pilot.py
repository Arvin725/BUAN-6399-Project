"""Resume the first paid semantic pilot, without paying twice for its receipt.
Only isolated projections. Journal files are immutable; a request without a
receipt is an uncertain charge and is never sent again automatically.
"""
from __future__ import annotations
import argparse
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import zipfile
from datetime import datetime, timezone
from initiative_store import open_store, import_snapshot, metrics
from semantic_resolution import canonical, digest, followup_request, recover_followups
from semantic_batch import batch_request, recover_batch
from semantic_contract import validate, provider_format

# Regression inputs only. No expected decisions sent to the provider.
SPECIMENS = [
 ['r2f_de5abd000621b2bcfc37','r2f_31804606ab634996a1c2','r2f_05ba422951f55490b681',
  'r2f_ac306db405b5019b18c4','r2f_786c440211769523bdb4','r2f_7009b7cf07fe14bac2bb'],
 ['r2f_9530cb21a954b4aa2f82','r2f_20144feae3c4d471a26c','r2f_d21c2cb124be3eae2449','r2f_474b857e2f6e584d5e07'],
]
# Previously untested plans, same-brand features, digital versus AI and ambiguous risk language.
NOVEL = [
 ['r2f_70484648bfec452bb2f5','r2f_90cd066b0eb0b8975a56','r2f_65797406604898424acd','r2f_49a451b9fea2d160608c','r2f_9ea92674a000781f7db6','r2f_13cd2a4c4d5af3c34a66'],
 ['r2f_8800a3c989240a814926','r2f_09ad2fa4dd580ab7ea3b','r2f_dcdc550dd1d84d874068','r2f_27b0aaf1762388936e68','r2f_67bfaa49b6ce94652047'],
]
CAP=6  # cumulative across original and continuation
MAX_OUTPUT_TOKENS=10000
ACTOR='Unreviewed provider pilot; isolated trial only'
RECOVERY=Path('docs/corpus_review_evidence/semantic_pilot/reviewed_recovery.json')
OUT='BankAI_Semantic_Continuation_Results'
VERIFICATION_OUT='BankAI_Semantic_Verification_Results'
PAIRING_OUT='BankAI_Semantic_Pairing_Results'
PRIOR=RECOVERY.parent/'BankAI_Semantic_Continuation_Results.zip'
PRIOR_REVIEW=RECOVERY.parent/'reviewed_continuation.json'
ORIGINAL=RECOVERY.parent/'BankAI_Semantic_Pilot_Results.zip'
THIRD=RECOVERY.parent/'BankAI_Semantic_Verification_Results.zip'
THIRD_REVIEW=RECOVERY.parent/'reviewed_verification.json'

def write_new(path,data):
    # Atomic publication; process lock guards concurrent writers. A leftover
    # temp is not treated as a usable receipt or proof of no charge.
    path=Path(path); tmp=path.with_name(path.name+'.tmp')
    if path.exists(): raise FileExistsError(path)
    with tmp.open('x',encoding='utf-8') as f:
        json.dump(data,f,ensure_ascii=False,indent=2); f.flush(); os.fsync(f.fileno())
    os.replace(tmp,path)

def read(path): return json.loads(Path(path).read_text(encoding='utf-8'))

def sha_file(path):
    with Path(path).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

@contextmanager
def worker_lock(out):
    # OS releases after crash; never unlink lock inode. Same directory and name
    # on each resume. No second concurrent invocation can dispatch.
    out.parent.mkdir(parents=True,exist_ok=True)
    with (out.parent/('.'+out.name+'.lock')).open('a+b') as f:
        if f.seek(0,os.SEEK_END)==0: f.write(b'0');f.flush()
        f.seek(0)
        if os.name=='nt':
            import msvcrt
            msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            try: yield
            finally: f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
        else:
            import fcntl
            fcntl.flock(f.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
            try: yield
            finally: fcntl.flock(f.fileno(),fcntl.LOCK_UN)

def wire_for(req,model,*,structured=True):
    if req.get('version','').endswith('-integration3-local-review'):
        raise ValueError('Local explicit review packet cannot be dispatched to provider')
    payload={k:v for k,v in req.items() if k!='instructions'}
    wire=dict(model=model,instructions=req['instructions'],input=json.dumps(payload,ensure_ascii=False,separators=(',',':')),max_output_tokens=MAX_OUTPUT_TOKENS,store=False)
    if req.get('version','').endswith(('-integration3','-integration4-compact')):
        # Schema is already sent in text.format; retain it in the frozen request,
        # not twice in the provider input. Old wires remain byte-equivalent.
        payload.pop('response_contract',None)
        wire['input']=json.dumps(payload,ensure_ascii=False,separators=(',',':'))
        if not structured:raise ValueError('Integration3 requires structured output')
        fmt=provider_format(req['stage'],bounded_arrays=True)
        fmt['name']='bankai_resolve_batch_integration4_compact' if req.get('version','').endswith('-integration4-compact') else 'bankai_resolve_batch_integration3'
        fmt['schema']['properties']['decisions'].update(minItems=len(req['fact_ids']),maxItems=len(req['fact_ids']))
        wire['text']={'format':fmt}
    elif structured:wire['text']={'format':provider_format(req['stage'],version=req.get('version'))}
    return wire

def structured_provider(model,prompt,payload,max_tokens):
    import time
    from openai import OpenAI, APIStatusError
    if max_tokens!=MAX_OUTPUT_TOKENS:raise ValueError('Unexpected token limit')
    wire=wire_for(dict(payload,instructions=prompt),model)
    client=OpenAI(timeout=90,max_retries=0);start=time.perf_counter()
    try:r=client.responses.create(**wire)
    except APIStatusError as e:
        # An explicit provider HTTP failure is distinguishable from a lost
        # network response. Never auto-fallback or retry, retain request ID.
        return dict(status='HTTP_ERROR',http_status=e.status_code,provider_request_id=e.request_id,error_type=type(e).__name__,error_code=getattr(e,'code',None),error_param=getattr(e,'param',None),seconds=time.perf_counter()-start,usage=None)
    usage=getattr(r,'usage',None)
    refused=any(getattr(part,'type',None)=='refusal' for item in (getattr(r,'output',None) or []) for part in (getattr(item,'content',None) or []))
    return dict(status='REFUSED' if refused else r.status,raw=r.output_text,provider_response_id=r.id,reported_model=r.model,usage={k:getattr(usage,k,None) for k in ('input_tokens','output_tokens','total_tokens')},seconds=time.perf_counter()-start,incomplete_reason=getattr(getattr(r,'incomplete_details',None),'reason',None))


def recover_original(db,root,original):
    """Audit a source-reviewed derivative against the immutable old receipt.
    Old schema is rejected; the corrected proposal gets a NEW request ID after
    source/registry equivalence, not a forged echo of the old request.
    """
    from b2 import parse_reply
    patch=read(Path(root)/RECOVERY)
    if sha_file(original)!=patch['original_zip_sha256']: raise ValueError('Original result ZIP hash differs from reviewed evidence')
    with zipfile.ZipFile(original) as z:
        if z.testzip() or set(z.namelist())!={'run.json','summary.json','requests/01.json','receipts/01.json'}: raise ValueError('Unexpected original result members')
        run,summary,record,receipt=(json.loads(z.read(p)) for p in ('run.json','summary.json','requests/01.json','receipts/01.json'))
    old=record['request']; wire=record['wire']; provider=receipt['provider']; raw=parse_reply(provider['raw'])
    if len(summary['attempts'])!=1 or provider['status']!='completed' or provider['provider_response_id']!=patch['original_response_id'] or record['request_sha256']!=digest(wire) or receipt['request_sha256']!=digest(wire) or old['request_id']!=digest({k:v for k,v in old.items() if k!='request_id'}) or raw['request_id']!=old['request_id'] or old['request_id']!=patch['original_request_id']:
        raise ValueError('Historical receipt binding mismatch')
    if wire['instructions']!=old['instructions'] or json.loads(wire['input'])!={k:v for k,v in old.items() if k!='instructions'}: raise ValueError('Historical wire mismatch')
    req=batch_request(db,SPECIMENS[0],policy="legacy");
    for field in ('stage','target','fact_ids','window','packets','refs','sources','registry'):
        if req[field]!=old[field]: raise ValueError('Historical source/registry changed: '+field)
    try: validate('RESOLVE_BATCH',raw)
    except ValueError as e: rejection=str(e)[:6000]
    else: raise ValueError('Expected original contract failure was not reproduced')
    if [d['fact_id'] for d in patch['decisions']]!=req['fact_ids']: raise ValueError('Derivative fact mismatch')
    revised=dict(request_id=req['request_id'],decisions=patch['decisions'])
    out=recover_batch(db,req,revised,reviewer=patch['actor'])
    if not all(d['status']=='APPLIED' for d in out): raise ValueError('Reviewed derivative failed: '+canonical(out))
    return dict(original_request=record,original_receipt=receipt,original_run=run,original_summary=summary,original_rejection=rejection,derived_request=req,derived_response=revised,review=patch,applied=out)

def recover_prior(db,root,prior):
    """Explicitly reviewed recovery from the second paid attempt, not auto-repair."""
    from b2 import parse_reply
    patch=read(Path(root)/PRIOR_REVIEW)
    if sha_file(prior)!=patch['zip_sha256']:raise ValueError('Prior ZIP hash mismatch')
    with zipfile.ZipFile(prior) as z:
        if z.testzip() or set(z.namelist())!={'run.json','summary.json','recovery.json','requests/02.json','receipts/02.json'}:raise ValueError('Invalid prior archive')
        summary,record,receipt=(json.loads(z.read(p)) for p in ('summary.json','requests/02.json','receipts/02.json'))
    req=batch_request(db,SPECIMENS[1],policy="legacy");wire=wire_for(req,record['wire']['model'],structured=False);p=receipt['provider']
    if req!=record['request'] or req['request_id']!=patch['request_id'] or wire!=record['wire'] or digest(wire)!=record['request_sha256'] or receipt['request_sha256']!=digest(wire) or p['status']!='completed' or p['provider_response_id']!=patch['response_id'] or len(summary['attempts'])!=2 or summary['attempts'][1]['provider_response_id']!=p['provider_response_id'] or summary['results'][0]['error_type']!='JSONDecodeError':raise ValueError('Prior receipt/source binding mismatch')
    raw=p['raw']
    try:parse_reply(raw)
    except json.JSONDecodeError as e:
        if e.pos!=patch['syntax_offset'] or raw[e.pos:e.pos+1]!=patch['syntax_deleted']:raise ValueError('Prior syntax differs')
        syntax_only=parse_reply(raw[:e.pos]+raw[e.pos+1:]);validate('RESOLVE_BATCH',syntax_only)
    else:raise ValueError('Prior syntax failure not reproduced')
    proposal=patch['reviewed_response'];validate('RESOLVE_BATCH',proposal)
    if proposal['request_id']!=req['request_id'] or [x['fact_id'] for x in proposal['decisions']]!=req['fact_ids']:raise ValueError('Reviewed prior binding mismatch')
    applied=recover_batch(db,req,proposal,reviewer=patch['actor'])
    if not all(x['status']=='APPLIED' for x in applied):raise ValueError('Prior reviewed recovery failed: '+canonical(applied))
    return dict(original_request=record,original_receipt=receipt,original_summary=summary,syntax_only=syntax_only,review=patch,applied=applied)


def recover_third(db,root,third):
    """Third paid receipt remains immutable; replay only its separately source-reviewed derivative."""
    patch=read(Path(root)/THIRD_REVIEW)
    if sha_file(third)!=patch['zip_sha256']:raise ValueError('Third ZIP hash mismatch')
    with zipfile.ZipFile(third) as z:
        if z.testzip() or set(z.namelist())!={'run.json','summary.json','recovery.json','prior_recovery.json','requests/03.json','receipts/03.json'}:raise ValueError('Invalid third archive')
        summary,record,receipt=(json.loads(z.read(p)) for p in ('summary.json','requests/03.json','receipts/03.json'))
    req=batch_request(db,NOVEL[0],policy='legacy');old=record['request'];wire=wire_for(old,record['wire']['model']);p=receipt['provider']
    if old['request_id']!=digest({k:v for k,v in old.items() if k!='request_id'}) or old['request_id']!=patch['request_id'] or wire!=record['wire'] or digest(wire)!=record['request_sha256'] or receipt['request_sha256']!=digest(wire) or p['status']!='completed' or p['provider_response_id']!=patch['response_id'] or len(summary['attempts'])!=3 or summary['attempts'][2]['provider_response_id']!=p['provider_response_id'] or summary['status']!='PARTIAL_BATCH_QUARANTINED':raise ValueError('Third receipt/source binding mismatch')
    # Byte-identical source duplicates may reside in different local paths on Windows and Linux.
    # All content identity, source metadata, anchors, registry and instructions must match.
    from copy import deepcopy
    def comparable(request):
        result=deepcopy(request);result.pop('request_id')
        for source in result['sources']:source['document'].pop('path',None)
        return result
    if comparable(req)!=comparable(old):raise ValueError('Third source content/registry differs')
    raw=json.loads(p['raw'])
    if raw['request_id']!=old['request_id'] or [x['fact_id'] for x in raw['decisions']]!=req['fact_ids']:raise ValueError('Third raw response binding mismatch')
    # Reproduce actual rejection in a separate savepoint; never commit an unreviewed projection.
    db.execute('SAVEPOINT replay_third')
    try:
        rejected=recover_batch(db,req,dict(raw,request_id=req['request_id']),reviewer=ACTOR)
        if rejected!=summary['results'][0]['applied']:raise ValueError('Third rejection changed')
    finally:
        db.execute('ROLLBACK TO replay_third');db.execute('RELEASE replay_third')
    proposal=patch['reviewed_response'];validate('RESOLVE_BATCH',proposal)
    if proposal['request_id']!=old['request_id'] or [x['fact_id'] for x in proposal['decisions']]!=req['fact_ids']:raise ValueError('Reviewed third binding mismatch')
    derived=dict(proposal,request_id=req['request_id'])
    applied=recover_batch(db,req,derived,reviewer=patch['actor'])
    if not all(x['status']=='APPLIED' for x in applied):raise ValueError('Reviewed third recovery failed: '+canonical(applied))
    return dict(original_request=record,original_receipt=receipt,original_summary=summary,review=patch,derived_request=req,derived_response=derived,reproduced_rejection=rejected,applied=applied)


def run(root,out,original,model,budget,dispatch,*,prior=None,third=None):
    """Fixed cumulative cap; reconstruct projection from immutable journals on resume.
    Unknown dispatch, schema/source failure or partial batch stops further calls.
    Accepted prefix and raw results remain available; no silent semantic retries.
    """
    from b2 import parse_reply
    root,out,original=Path(root),Path(out),Path(original)
    if third and not prior:raise ValueError("Third recovery requires earlier evidence")
    if type(budget) is not int or not (4 if third else 3 if prior else 2)<=budget<=CAP: raise ValueError('Invalid cumulative call budget')
    with worker_lock(out):
        result=out.parent/(out.name+'.zip')
        if result.exists():
            print(f'Existing result: {result}. Return this ZIP; no calls sent.',flush=True)
            return result
        config=dict(model=model,max_calls=budget,max_output_tokens=MAX_OUTPUT_TOKENS,original_sha256=sha_file(original),mode='isolated continuation; cap includes original paid attempt')
        if prior:config.update(prior_sha256=sha_file(prior),transport='strict_json_schema_v1')
        if third:config.update(third_sha256=sha_file(third),sequence='Citi and BofA pairing, then novel Wells Fargo; atomic2')
        if not out.exists():
            out.mkdir();(out/'requests').mkdir();(out/'receipts').mkdir();write_new(out/'run.json',config)
        elif read(out/'run.json')!=config: raise ValueError('Resume config differs; no calls sent')
        if (out/'summary.json').exists():
            # A crash after summary publication but before ZIP completion must not dispatch.
            return package(out,result)
        attempts=[];results=[];status='COMPLETED';summary={};used_slots=set()
        def request(req,apply):
            n=len(attempts)+1 # numbering includes prior charge (slot 01 in recovery.json)
            if n>budget: return 'BUDGET_LIMIT_REACHED'
            wire=wire_for(req,model);sig=digest(wire)
            record=dict(request_sha256=sig,wire=wire,request=req)
            rp=out/'requests'/f'{n:02}.json';cp=out/'receipts'/f'{n:02}.json'
            used_slots.add(rp.name)
            attempt=dict(attempt=n,stage=req['stage'],request_id=req['request_id'],request_sha256=sig);attempts.append(attempt)
            if rp.exists():
                if read(rp)!=record: raise ValueError('Resume request differs; no new dispatch')
                if not cp.exists(): attempt['status']='UNKNOWN_DISPATCH';return 'UNKNOWN_DISPATCH'
                receipt_record=read(cp)
            else:
                if cp.exists() or rp.with_name(rp.name+'.tmp').exists() or cp.with_name(cp.name+'.tmp').exists(): raise ValueError('Incomplete journal; no dispatch')
                # Refuse duplicate wire across all previously journaled slots.
                if any(read(p)['request_sha256']==sig for p in (out/'requests').glob('*.json')):raise ValueError('Duplicate paid wire')
                write_new(rp,record)
                print(f'[{n}/{budget}] {req["stage"]}: {len(wire["input"]):,} characters',flush=True)
                try:
                    payload={k:v for k,v in req.items() if k!='instructions'}
                    receipt_record=dict(request_sha256=sig,provider=dispatch(model,req['instructions'],payload,MAX_OUTPUT_TOKENS))
                except Exception as e:
                    receipt_record=dict(request_sha256=sig,status='UNKNOWN_DISPATCH',error_type=type(e).__name__)
                write_new(cp,receipt_record)
            if receipt_record['request_sha256']!=sig:raise ValueError('Receipt hash mismatch')
            receipt=receipt_record.get('provider')
            if not receipt: attempt['status']='UNKNOWN_DISPATCH';return 'UNKNOWN_DISPATCH'
            attempt.update(status=receipt.get('status'),usage=receipt.get('usage'),provider_response_id=receipt.get('provider_response_id'),reported_model=receipt.get('reported_model'),seconds=receipt.get('seconds'))
            if receipt.get('status')=='HTTP_ERROR':attempt.update(http_status=receipt.get('http_status'),provider_request_id=receipt.get('provider_request_id'),error_type=receipt.get('error_type'))
            if receipt.get('status')!='completed':return 'STOPPED_AFTER_UNACCEPTED_RESPONSE'
            if not receipt.get('provider_response_id') or any(a.get('provider_response_id')==receipt['provider_response_id'] for a in attempts[:-1]):raise ValueError('Missing or duplicate provider response ID')
            try:
                proposal=parse_reply(receipt['raw']); applied=apply(proposal)
                results.append(dict(attempt=n,stage=req['stage'],applied=applied))
                if any(x['status']!='APPLIED' for x in applied):return 'PARTIAL_BATCH_QUARANTINED'
                return 'COMPLETED'
            except Exception as e:
                results.append(dict(attempt=n,stage=req['stage'],error_type=type(e).__name__,error=str(e)[:6000]));return 'STOPPED_AFTER_UNACCEPTED_RESPONSE'
        try:
            with closing(open_store()) as db:
                summary['import']=import_snapshot(db,root)
                recovery=recover_original(db,root,original)
                if (out/'recovery.json').exists():
                    if read(out/'recovery.json')!=recovery:raise ValueError('Recovery replay differs')
                else:write_new(out/'recovery.json',recovery)
                p=recovery['original_receipt']['provider']; attempts.append(dict(attempt=1,stage='HISTORICAL_RESOLVE_BATCH',status='REUSED_REVIEWED_DERIVATIVE',provider_response_id=p['provider_response_id'],usage=p['usage'],reported_model=p['reported_model'],seconds=p['seconds']))
                if prior:
                    previous=recover_prior(db,root,prior)
                    target=out/'prior_recovery.json'
                    if target.exists():
                        if read(target)!=previous:raise ValueError('Prior replay differs')
                    else:write_new(target,previous)
                    p=previous['original_receipt']['provider']
                    attempts.append(dict(attempt=2,stage='HISTORICAL_RESOLVE_BATCH',status='REUSED_REVIEWED_DERIVATIVE',provider_response_id=p['provider_response_id'],usage=p['usage'],reported_model=p['reported_model'],seconds=p['seconds']))
                if third:
                    third_recovery=recover_third(db,root,third)
                    target=out/'third_recovery.json'
                    if target.exists():
                        if read(target)!=third_recovery:raise ValueError('Third replay differs')
                    else:write_new(target,third_recovery)
                    p=third_recovery['original_receipt']['provider'];attempts.append(dict(attempt=3,stage='HISTORICAL_RESOLVE_BATCH',status='REUSED_REVIEWED_DERIVATIVE',provider_response_id=p['provider_response_id'],usage=p['usage'],reported_model=p['reported_model'],seconds=p['seconds']))
                first_slot=len(attempts)+1
                # Verify there are no orphan/future journal entries before sending anything.
                request_names={p.name for p in (out/'requests').glob('*.json')}; receipt_names={p.name for p in (out/'receipts').glob('*.json')}
                if receipt_names-request_names or request_names!={f'{i:02}.json' for i in range(first_slot,first_slot+len(request_names))} or len(request_names)>budget-first_slot+1:raise ValueError('Invalid journal sequence')
                if any(p.suffix=='.tmp' for folder in ('requests','receipts') for p in (out/folder).iterdir()):raise ValueError('Incomplete journal; inspect before any new dispatch')
                # Test the still-unverified relation mechanism BEFORE another discovery call.
                # Each bank's pairing request is independent; no answers or prior reviewer labels passed.
                if third:
                    rows=db.execute("SELECT id FROM initiative WHERE issuer IN ('Citi','Bank_of_America') ORDER BY CASE issuer WHEN 'Citi' THEN 0 ELSE 1 END,id").fetchall()
                    for row in rows:
                        req=followup_request(db,row['id'])
                        if not req['pairs']:continue
                        if len(attempts)>=budget:status='BUDGET_LIMIT_REACHED';break
                        status=request(req,lambda p:recover_followups(db,req,p,reviewer=ACTOR))
                        if status!='COMPLETED':break
                    if status=='COMPLETED' and len(attempts)<budget:
                        req=batch_request(db,NOVEL[1])
                        status=request(req,lambda p:recover_batch(db,req,p,reviewer=ACTOR))
                    summary['notes_pairing_sequence']='Citi and Bank of America eligible pairs first, then novel Wells Fargo. Remaining pairs deferred for review.'
                else:
                    for fids in (NOVEL if prior else [SPECIMENS[1],*NOVEL]):
                        req=batch_request(db,fids)
                        status=request(req,lambda p:recover_batch(db,req,p,reviewer=ACTOR))
                        if status!='COMPLETED':break
                    if status=='COMPLETED':
                        # Prioritize Citi regression and Erica uncertainty; then other
                        # eligible pairs deterministically. No answer labels passed.
                        rows=db.execute('SELECT id,issuer FROM initiative ORDER BY CASE issuer WHEN ? THEN 0 WHEN ? THEN 1 ELSE 2 END,id',('Citi','Bank_of_America')).fetchall()
                        deferred=[]
                        for row in rows:
                            req=followup_request(db,row['id'])
                            if not req['pairs']:continue
                            if len(attempts)>=budget:deferred.append(dict(initiative_id=row['id'],pairs=len(req['pairs'])));continue
                            status=request(req,lambda p:recover_followups(db,req,p,reviewer=ACTOR))
                            if status!='COMPLETED':break
                        summary['deferred_followups']=deferred
                        if deferred and status=='COMPLETED':status='BUDGET_LIMIT_REACHED'
                if request_names-used_slots:raise ValueError('Unconsumed prior request journals; inspect before further dispatch')
                summary['projection']={table:[dict(r) for r in db.execute('SELECT * FROM '+table)] for table in ('initiative','feature','detail','detail_evidence','followup','decision','semantic_fact_disposition','semantic_batch_recovery')}
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='semantic_followup_recovery'").fetchone():summary['projection']['semantic_followup_recovery']=[dict(r) for r in db.execute('SELECT * FROM semantic_followup_recovery')]
                anchors={r['anchor_id'] for r in summary['projection']['detail_evidence']}
                for d in summary['projection']['decision']:anchors.update(json.loads(d['evidence']))
                summary['projection']['anchors']=[dict(db.execute('SELECT * FROM anchor WHERE id=?',(a,)).fetchone()) for a in sorted(anchors)]
                summary['metrics']={scope:metrics(db,scope=scope) for scope in ('AI','DIGITAL')}
        except Exception as e:
            status='LOCAL_ERROR';summary.update(error_type=type(e).__name__,error=str(e)[:6000])
        summary.update(status=status,attempts=attempts,results=results,remaining_budget=budget-len(attempts),notes='Historical source-reviewed derivative and new unreviewed provider proposals are separate. No live DB or formal research changes. No automatic retry.')
        write_new(out/'summary.json',summary)
        return package(out,result)

def package(out,result):
    temp=result.with_name(result.name+'.tmp')
    # Only package after a completed summary. A stale temp archive is preserved,
    # not overwritten or mistaken for a complete archive.
    with zipfile.ZipFile(temp,'x',zipfile.ZIP_DEFLATED) as z:
        for p in sorted(out.rglob('*')):
            if p.is_file() and (p.suffix=='.json' or p.name.endswith('.json.tmp')): z.write(p,p.relative_to(out))
    with zipfile.ZipFile(temp) as z:
        if z.testzip():raise ValueError('Result archive failed')
    if result.exists():raise FileExistsError(result)
    os.replace(temp,result)
    print(f'{read(out/"summary.json")["status"]}; return {result}',flush=True)
    return result

def archive_reviewed_inputs(root, *, include_third=False):
    """Only retire known identical root copies after the reviewed run exists.
    Embedded originals stay in the project evidence directory; skip extras.
    No deletion, no movement of current verification results or locks.
    """
    root=Path(root);archive=root/'BankAI_Archive'
    for rel in (ORIGINAL,PRIOR,THIRD) if include_third else (ORIGINAL,PRIOR):
        evidence=root/rel;name=evidence.stem
        expected=read(root/(RECOVERY if rel==ORIGINAL else PRIOR_REVIEW if rel==PRIOR else THIRD_REVIEW))['original_zip_sha256' if rel==ORIGINAL else 'zip_sha256']
        if sha_file(evidence)!=expected:raise ValueError('Embedded evidence changed: '+name)
        zpath=root/evidence.name;folder=root/name
        if not zpath.exists() and not folder.exists():continue
        with worker_lock(root/name):
            paths=[]
            if zpath.is_file():
                if sha_file(zpath)==expected:paths.append(zpath)
                else:print(f'Keep unmatched root ZIP: {zpath}',flush=True)
            if folder.is_dir():
                with zipfile.ZipFile(evidence) as z:
                    files=[p for p in folder.rglob('*') if p.is_file() or p.is_symlink()]
                    members={i.filename for i in z.infolist() if not i.is_dir()}
                    if not folder.is_symlink() and not any(p.is_symlink() for p in folder.rglob('*')) and {p.relative_to(folder).as_posix() for p in files}==members and all(p.read_bytes()==z.read(p.relative_to(folder).as_posix()) for p in files):paths.append(folder)
                    else:print(f'Keep unmatched or additional run files: {folder}',flush=True)
            if not paths:continue
            dest=archive/('Reviewed_Semantic_'+datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S_%f'))
            dest.mkdir(parents=True,exist_ok=False)
            for source in paths:
                target=dest/source.name
                if target.exists():raise FileExistsError(target)
                source.rename(target)
                if source.exists() or not target.exists():raise ValueError('Archive move failed: '+str(source))
                if target.is_file() and sha_file(target)!=expected:raise ValueError('Archived ZIP changed: '+str(target))
                if target.is_dir():
                    with zipfile.ZipFile(evidence) as z:
                        if any(not (target/i.filename).is_file() or (target/i.filename).read_bytes()!=z.read(i) for i in z.infolist() if not i.is_dir()):raise ValueError('Archived run differs: '+str(target))
                print(f'Archived reviewed input: {target}',flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1]);p.add_argument('--model',default='gpt-6-luna');p.add_argument('--max-calls',type=int,default=0);p.add_argument('--execute',action='store_true');p.add_argument('--resume-reviewed',action='store_true');p.add_argument('--resume-third-reviewed',action='store_true');a=p.parse_args()
    if not a.execute or not a.resume_third_reviewed or a.resume_reviewed or not 4<=a.max_calls<=CAP:p.error('Use --execute --resume-third-reviewed --max-calls 4..6; old paid runs are retired; no calls sent')
    result=a.root/(PAIRING_OUT+'.zip')
    if result.exists():print(f'Existing result: {result}. Return this ZIP; no calls sent.');return
    # Validate required immutable evidence before reading key or creating a run directory.
    for path in (ORIGINAL,RECOVERY,PRIOR,PRIOR_REVIEW,THIRD,THIRD_REVIEW):
        if not (a.root/path).is_file():p.error(f'Missing required evidence: {path}; no calls sent. Restore the update, not a new pilot.')
    from dotenv import load_dotenv
    load_dotenv(a.root/'.env',override=False)
    if not os.getenv('OPENAI_API_KEY'):p.error('Existing OPENAI_API_KEY unavailable; no calls sent. Do not share your key.')
    result=run(a.root,a.root/PAIRING_OUT,a.root/ORIGINAL,a.model,a.max_calls,structured_provider,prior=a.root/PRIOR,third=a.root/THIRD)
    with zipfile.ZipFile(result) as z:
        if z.testzip() or not {'recovery.json','prior_recovery.json','third_recovery.json'}.issubset(z.namelist()):return
    try:archive_reviewed_inputs(a.root,include_third=True)
    except (OSError,ValueError) as e:print(f'Archive skipped: {e}. Result retained.',flush=True)

if __name__=='__main__':
    raise SystemExit('Historical six-call pilot retired. Use code/semantic_intake_pilot.py; no API requests sent.')
