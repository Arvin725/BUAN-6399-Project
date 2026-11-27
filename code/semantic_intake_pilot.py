"""Bounded source-first pilot. Six NEW calls maximum; previous six are immutable.
No automatic retries, no live DB, no fabricated model responses.
"""
from __future__ import annotations
import argparse,json,os,zipfile,time
from pathlib import Path
from contextlib import closing
from datetime import datetime,timezone
from initiative_store import open_store,import_snapshot,metrics
from semantic_intake import (read_request,validate_readings,group_request,apply_grouping,track_request,apply_tracking,strict_format)
from semantic_resolution import digest,canonical
from semantic_pilot import write_new,read,sha_file,worker_lock,package

OUT='BankAI_Source_First_Results'
RESUME_OUT='BankAI_Source_First_Integration_Results'
SOURCE_RESULT='BankAI_Source_First_Results.zip'
SOURCE_SHA='e057947405f6eae9766c9a7e9e7d382480df19cd85ad9b3b43bc93a7bc71ee12'
RESUME_CAP=4
EVIDENCE=Path('docs/corpus_review_evidence/semantic_pilot')
ARCHIVES=('Pilot','Continuation','Verification','Pairing')
# Deliberately selected actual source cases (not a representative statistical sample).
# 23 unseen by prior paid resolution; one prior USB code-use anchor is a regression.
SAMPLES=[['r2f_503c650de92cd6206a13','r2f_df042765d609f800d29c','r2f_16f68fa1c44eea1f12ec','r2f_fc5eb456b9dd78868436','r2f_5b0b6f6e37c1df0b8ee3','r2f_e01d1ffd579fbd9824ea','r2f_314a1be78cd3bc3d5166','r2f_6305fd8a6251e994ac6e','r2f_0dd9c8f1abe305643c56','r2f_4417765081edffa88e3f','r2f_092199278edd80abcdfa','r2f_e377b32cab815c1d2b93'],
['r2f_3fd20fe7c127cc7f6162','r2f_5c5211c99510f48c5e21','r2f_f627cbac0b0aabaa0c23','r2f_f459dc6304cdf7515c25','r2f_878c915f067935e4b265','r2f_5eb7e81147b321a75d99','r2f_5085876d267a194728ce','r2f_9ea92674a000781f7db6','r2f_62eddfb519ae0db275d3','r2f_1f4e8aff734cf52df8ef','r2f_596cfc786052b1d0e77b','r2f_a0506e2ff7ed5197533f']]
CAP=6
TOKENS=12000

# Audit native receipts without changing old request/response bytes or re-paying.
def historical_receipts(root):
    manifest=read(root/EVIDENCE/'source_first_history.json');out=[];seen=set()
    for name,expected in manifest.items():
        path=root/EVIDENCE/name
        if sha_file(path)!=expected:raise ValueError('Historical evidence hash mismatch: '+name)
        with zipfile.ZipFile(path) as z:
            if z.testzip():raise ValueError('Corrupt historical evidence')
            for n in sorted(x for x in z.namelist() if x.startswith('requests/') and x.endswith('.json')):
                q=json.loads(z.read(n));r=json.loads(z.read(n.replace('requests/','receipts/')));p=r['provider'];sig=digest(q['wire'])
                if sig!=q['request_sha256'] or sig!=r['request_sha256'] or p['provider_response_id'] in seen:raise ValueError('Historical receipt binding mismatch')
                seen.add(p['provider_response_id']);out.append(dict(file=name,request=n,request_sha256=sig,provider_response_id=p['provider_response_id'],usage=p['usage'],reported_model=p['reported_model']))
    if len(out)!=6:raise ValueError('Expected six historical attempts')
    return out

def source_receipts(root,history):
    """Return exact already-paid READ responses and all six original receipts.
    Never ask a model to re-read the same sample. Bind to actual source on replay.
    """
    path=root/EVIDENCE/SOURCE_RESULT
    if sha_file(path)!=SOURCE_SHA:raise ValueError('Source-first evidence hash mismatch')
    seen={h['provider_response_id'] for h in history};out=[];reads={}
    with zipfile.ZipFile(path) as z:
        if z.testzip():raise ValueError('Corrupt source-first evidence')
        config=json.loads(z.read('run.json'))
        if config['history']!=history or config['samples']!=SAMPLES:raise ValueError('Prior run identity mismatch')
        for i,stage in enumerate(('READ','GROUP','TRACK','READ','GROUP','TRACK'),1):
            name=f'requests/{i:02}.json';q=json.loads(z.read(name));r=json.loads(z.read(name.replace('requests/','receipts/')));p=r['provider'];sig=digest(q['wire'])
            if sig!=q['request_sha256'] or sig!=r['request_sha256'] or q['request']['stage']!=stage or p['status']!='completed' or not p['provider_response_id'] or p['provider_response_id'] in seen:raise ValueError('Source-first receipt mismatch')
            req=q['request'];
            if digest({k:v for k,v in req.items() if k!='request_id'})!=req['request_id']:raise ValueError('Source-first request identity mismatch')
            seen.add(p['provider_response_id']);out.append(dict(file=SOURCE_RESULT,request=name,request_sha256=sig,provider_response_id=p['provider_response_id'],usage=p['usage'],reported_model=p['reported_model']))
            if stage=='READ':reads[req['issuer']]=(req,json.loads(p['raw']),sig)
    if len(reads)!=2 or len(out)!=6:raise ValueError('Incomplete source-first evidence')
    return out,reads

def wire_for(req,model):
    return dict(model=model,instructions=req['instructions'],input=canonical(dict(bank=req['issuer'],**req['payload'])),text={'format':strict_format(req['stage'])},max_output_tokens=req.get('max_output_tokens',TOKENS),store=False)

def dispatch(wire):
    from openai import OpenAI,APIStatusError
    t=time.monotonic();client=OpenAI(timeout=120,max_retries=0)
    try:r=client.responses.create(**wire)
    except APIStatusError as e:return dict(status='HTTP_ERROR',http_status=e.status_code,provider_request_id=e.request_id,error_code=getattr(e,'code',None),error_param=getattr(e,'param',None),seconds=time.monotonic()-t,usage=None)
    u=getattr(r,'usage',None);refused=any(getattr(p,'type',None)=='refusal' for i in (r.output or []) for p in (getattr(i,'content',None) or []))
    return dict(status='REFUSED' if refused else r.status,raw=r.output_text,provider_response_id=r.id,reported_model=r.model,usage={k:getattr(u,k,None) for k in ('input_tokens','output_tokens','total_tokens')},seconds=time.monotonic()-t,incomplete_reason=getattr(getattr(r,'incomplete_details',None),'reason',None))

class Halt(Exception):pass

def run(root,out,model,send,*,max_calls=CAP,resume=False):
    root=Path(root);out=Path(out);result=out.parent/(out.name+'.zip')
    if type(max_calls) is not int or not 1<=max_calls<=(RESUME_CAP if resume else CAP):raise ValueError('Invalid call budget')
    hist=historical_receipts(root);paid_reads={}
    if resume:
        extra,paid_reads=source_receipts(root,hist);hist=hist+extra
    with worker_lock(out):
        if result.exists():print('Existing result; return '+str(result));return result
        config=dict(version='source-first-integration-1' if resume else 'source-first-1',model=model,max_calls=max_calls,max_output_tokens=TOKENS,samples=SAMPLES,history=hist)
        if not out.exists():
            out.mkdir();(out/'requests').mkdir();(out/'receipts').mkdir();write_new(out/'run.json',config)
        elif read(out/'run.json')!=config:raise ValueError('Run configuration differs; do not resend')
        if (out/'summary.json').exists():return package(out,result)
        summary=dict(history=hist,attempts=[],banks=[],notes='Isolated provider proposals, not independently approved or representative corpus metrics.')
        used=set();seen={x['provider_response_id'] for x in hist};status='COMPLETED'
        def request(req):
            n=len(summary['attempts'])+1
            if n>max_calls:raise Halt('BUDGET_LIMIT')
            wire=wire_for(req,model);sig=digest(wire);record=dict(request_sha256=sig,request=req,wire=wire)
            name=f'{n:02}.json';rp=out/'requests'/name;cp=out/'receipts'/name;used.add(name)
            attempt=dict(number=n,stage=req['stage'],bank=req['issuer'],request_sha256=sig);summary['attempts'].append(attempt)
            if rp.exists():
                if canonical(read(rp))!=canonical(record):raise Halt('REQUEST_CHANGED')
                if not cp.exists():raise Halt('UNKNOWN_DISPATCH')
                r=read(cp)
            else:
                if cp.exists() or any(p.exists() for p in (rp.with_name(name+'.tmp'),cp.with_name(name+'.tmp'))):raise Halt('INCOMPLETE_JOURNAL')
                # Refuse duplicate wires or unexplained later journals before dispatch.
                other={p.name for p in (out/'requests').glob('*.json')}
                if other-used:raise Halt('UNCONSUMED_JOURNAL')
                if any(read(p)['request_sha256']==sig for p in (out/'requests').glob('*.json')):raise Halt('DUPLICATE_WIRE')
                write_new(rp,record);print(f'[{n}/{max_calls}] {req["issuer"]} {req["stage"]}: {len(wire["input"]):,} chars',flush=True)
                try:r=dict(request_sha256=sig,provider=send(wire))
                except Exception as e:r=dict(request_sha256=sig,status='UNKNOWN_DISPATCH',error_type=type(e).__name__)
                write_new(cp,r)
            if r['request_sha256']!=sig:raise Halt('RECEIPT_HASH_MISMATCH')
            p=r.get('provider')
            if not p:raise Halt('UNKNOWN_DISPATCH')
            attempt.update({k:p.get(k) for k in ('status','usage','provider_response_id','reported_model','seconds','http_status','error_code','error_param','incomplete_reason')})
            if p.get('status')!='completed':raise Halt('PROVIDER_'+str(p.get('status')))
            if not p.get('provider_response_id') or p['provider_response_id'] in seen:raise Halt('DUPLICATE_OR_MISSING_PROVIDER_ID')
            seen.add(p['provider_response_id'])
            try:return json.loads(p['raw'])
            except (ValueError,TypeError,KeyError) as e:attempt['parse_error']=str(e)[:500];return None
        with closing(open_store()) as db:
            try:
                summary['import']=import_snapshot(db,root)
                # Preflight ALL reading requests before first paid call.
                reads=[read_request(db,ids) for ids in SAMPLES]
                if resume:
                    # Request identity includes the exact bound parser text, not merely fact IDs.
                    for req in reads:
                        if canonical(req)!=canonical(paid_reads[req['issuer']][0]):raise Halt('PAID_READ_SOURCE_CHANGED')
                for req in reads:
                    bank=dict(issuer=req['issuer']);summary['banks'].append(bank)
                    if resume:
                        _,response,sig=paid_reads[req['issuer']];bank['reused_read_sha256']=sig
                    else:response=request(req)
                    bank['reading']=validate_readings(db,req,response)
                    cards=bank['reading']['cards']
                    if not cards:bank['status']='NO_VALID_CARDS';continue
                    g=group_request(db,cards);response=request(g);bank['grouping']=apply_grouping(db,g,response)
                    t=track_request(db,req['issuer'])
                    if not t['binding']['detail_ids']:bank['status']='NO_GROUPED_DETAILS';continue
                    response=request(t);bank['tracking']=apply_tracking(db,t,response);bank['status']='PROPOSALS_PROCESSED'
                if {p.name for p in (out/'requests').glob('*.json')}-used:raise Halt('UNCONSUMED_JOURNAL')
            except Halt as e:status=str(e)
            except Exception as e:status='LOCAL_ERROR';summary.update(error_type=type(e).__name__,error=str(e)[:3000])
            if status=='COMPLETED' and any(any(d['status']=='QUARANTINED' for d in b.get('reading',{}).get('dispositions',[])) or any(d['status']!='GROUPED' for d in b.get('grouping',{}).get('dispositions',[])) or any(d['status']=='UNRESOLVED' for d in b.get('tracking',{}).get('dispositions',[])) or any(d['status']=='QUARANTINED' for d in b.get('tracking',{}).get('links',[])) for b in summary['banks']):status='PARTIAL_PROPOSALS'
            summary['projection']={table:[dict(r) for r in db.execute('SELECT * FROM '+table)] for table in ('initiative','feature','detail','detail_evidence','followup','decision')}
            anchors={r['anchor_id'] for r in summary['projection']['detail_evidence']}
            for d in summary['projection']['decision']:anchors.update(json.loads(d['evidence']))
            summary['projection']['anchors']=[dict(db.execute('SELECT * FROM anchor WHERE id=?',(a,)).fetchone()) for a in sorted(anchors)]
            summary['metrics']={s:metrics(db,scope=s) for s in ('AI','DIGITAL')};summary['status']=status
        write_new(out/'summary.json',summary);return package(out,result)


def archive_retired(root,*,include_source=False,additional=None):
    """Only exact copies of four reviewed old runs, and unused retired lock files.
    Old CLI is disabled in this release. New run's lock remains until reviewed.
    Never delete paid receipts, mismatched directories, or unknown files.
    """
    manifest=read(root/EVIDENCE/'source_first_history.json')
    hist=historical_receipts(root)
    if include_source:
        source_receipts(root,hist);manifest={**manifest,SOURCE_RESULT:SOURCE_SHA}
    if additional:
        for name,expected in additional.items():
            if sha_file(root/EVIDENCE/name)!=expected:raise ValueError("Additional evidence hash mismatch: "+name)
        manifest={**manifest,**additional}
    for name,expected in manifest.items():
        evidence=root/EVIDENCE/name;zpath=root/name;folder=root/evidence.stem;lock=root/('.'+evidence.stem+'.lock')
        if not (zpath.exists() or folder.exists() or lock.exists()):continue
        try:
            if lock.is_symlink() or (lock.exists() and lock.read_bytes()!=b'0'):print('Keep unexpected lock:',lock);continue
            with worker_lock(folder):
                paths=[]
                if zpath.is_file() and not zpath.is_symlink() and sha_file(zpath)==expected:paths.append(zpath)
                if folder.is_dir() and not folder.is_symlink():
                    with zipfile.ZipFile(evidence) as z:
                        files=list(folder.rglob('*'));members={i.filename for i in z.infolist() if not i.is_dir()}
                        if not any(p.is_symlink() for p in files) and {p.relative_to(folder).as_posix() for p in files if p.is_file()}==members and all((folder/n).read_bytes()==z.read(n) for n in members):paths.append(folder)
                if paths:
                    dest=root/'BankAI_Archive'/('Retired_Semantic_'+datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S_%f'));dest.mkdir(parents=True,exist_ok=False)
                    for source in paths:
                        target=dest/source.name
                        if target.exists():raise FileExistsError(target)
                        source.rename(target)
                        if source.exists() or not target.exists():raise ValueError('Archive move failed')
                        if target.is_file() and sha_file(target)!=expected:raise ValueError('Archived ZIP hash mismatch')
                        if target.is_dir():
                            with zipfile.ZipFile(evidence) as z:
                                if any((target/n).read_bytes()!=z.read(n) for n in z.namelist() if not n.endswith('/')):raise ValueError('Archived folder mismatch')
                        print('Archived:',target,flush=True)
                if zpath.exists() or folder.exists():print('Keep unmatched/additional run files:',evidence.stem)
            # The old CLI is retired, all its evidence is saved, and the OS lock
            # was acquired/released. Do not remove a lock if unmatched run remains.
            if not zpath.exists() and not folder.exists() and lock.is_file() and lock.read_bytes()==b'0':lock.unlink();print('Removed retired lock:',lock.name,flush=True)
        except (OSError,ValueError) as e:print('Cleanup skipped:',e,flush=True)


def main():
    raise SystemExit('This pilot is retired. Use the current START_HERE.md bank-scale command; no calls sent.')
if __name__=='__main__':main()
