"""Stage 2: complete one bank's historical candidates, isolated, resumable.
Provider requests are immutable and never retried automatically. Prior paid reads
are replayed only after exact request/source comparison. No production writes.
"""
from __future__ import annotations
import argparse,json,os,zipfile,re
from pathlib import Path
from contextlib import closing
from initiative_store import open_store,import_snapshot,metrics
from semantic_resolution import canonical,digest
import semantic_intake as s
import semantic_bank as b
import semantic_intake_pilot as old
from semantic_pilot import worker_lock,write_new,read,sha_file,package

OUT='BankAI_Bank_Scale_Results'
BANK='Wells_Fargo'
CAP=24
REVIEW_OUT='BankAI_Bank_Source_Bound_Results'
RECOVERED_OUT='BankAI_Bank_Integrated_Results'
BOUND_RESULT=REVIEW_OUT+'.zip'
BOUND_SHA='266d8fcd6b355c82da36e52f315ef6a400cfb00cd4cb1e435c4b7454ed3c2af7'
BANK_RESULT=OUT+'.zip'
BANK_SHA='a278fbc24940733fa9c3a1bdd8c0f85b824cf40a772e7f22458afd397ba877e3'
PREVIOUS='BankAI_Source_First_Integration_Results.zip'
PREVIOUS_SHA='627889f2b869a7c06de8fa1a4855dba50f88762dde3746431f9ebb916b673406'


def history(root):
    hist=old.historical_receipts(root);extra,reads=old.source_receipts(root,hist);hist+=extra
    path=root/old.EVIDENCE/PREVIOUS
    if sha_file(path)!=PREVIOUS_SHA:raise ValueError('Prior integration evidence changed')
    with zipfile.ZipFile(path) as z:
        if z.testzip():raise ValueError('Corrupt prior integration evidence')
        run=json.loads(z.read('run.json'))
        if run['history']!=hist:raise ValueError('Prior integration history mismatch')
        seen={x['provider_response_id'] for x in hist}
        for n,stage in enumerate(('GROUP','TRACK','GROUP','TRACK'),1):
            name=f'requests/{n:02}.json';q=json.loads(z.read(name));r=json.loads(z.read(name.replace('requests/','receipts/')));p=r['provider'];sig=digest(q['wire']);req=q['request']
            if sig!=q['request_sha256'] or sig!=r['request_sha256'] or digest({k:v for k,v in req.items() if k!='request_id'})!=req['request_id'] or req['stage']!=stage or p['status']!='completed' or not p['provider_response_id'] or p['provider_response_id'] in seen:raise ValueError('Prior integration receipt mismatch')
            seen.add(p['provider_response_id']);hist.append(dict(file=PREVIOUS,request=name,request_sha256=sig,provider_response_id=p['provider_response_id'],usage=p['usage'],reported_model=p['reported_model']))
    return hist,reads


def plan(db,paid):
    q,resp,sig=paid
    prior=list(q['binding']['facts'].values())
    if canonical(s.read_request(db,prior))!=canonical(q):raise ValueError('Paid READ source/request changed; do not resend')
    rows=db.execute('''SELECT f.id,MIN(a.document_id) doc,MIN(b.ordinal) ordinal FROM raw_fact f JOIN fact_anchor x ON x.fact_id=f.id JOIN anchor a ON a.id=x.anchor_id JOIN source_block b ON b.document_id=a.document_id AND b.block_id=a.block_id AND b.block_sha=a.block_sha WHERE f.issuer=? GROUP BY f.id ORDER BY doc,ordinal,f.id''',(BANK,)).fetchall()
    all_ids=[r['id'] for r in rows]
    if len(all_ids)!=db.execute('SELECT COUNT(*) FROM raw_fact WHERE issuer=?',(BANK,)).fetchone()[0] or not set(prior)<=set(all_ids):raise ValueError('Incomplete bank/source coverage')
    remaining=[i for i in all_ids if i not in set(prior)]
    def split(ids):
        try:yield s.read_request(db,ids)
        except ValueError as e:
            if 'too large' not in str(e) or len(ids)<2:raise
            mid=len(ids)//2;yield from split(ids[:mid]);yield from split(ids[mid:])
    requests=[r for i in range(0,len(remaining),s.MAX_FACTS) for r in split(remaining[i:i+s.MAX_FACTS])]
    if sorted(prior+[i for r in requests for i in r['binding']['facts'].values()])!=sorted(all_ids):raise ValueError('Plan coverage mismatch')
    return all_ids,requests


class Journal:
    def __init__(self,out,model,cap,hist,summary,send):
        self.out=out;self.model=model;self.cap=cap;self.summary=summary;self.send=send;self.used=set();self.seen={h['provider_response_id'] for h in hist};self.old_hashes={h['request_sha256'] for h in hist}
    def request(self,req):
        n=len(self.summary['attempts'])+1
        if n>self.cap:raise old.Halt('BUDGET_LIMIT')
        wire=old.wire_for(req,self.model);sig=digest(wire);record=dict(request_sha256=sig,request=req,wire=wire)
        if sig in self.old_hashes:raise old.Halt('PRIOR_PAID_WIRE_REQUIRES_REPLAY')
        name=f'{n:02}.json';rp=self.out/'requests'/name;cp=self.out/'receipts'/name;self.used.add(name)
        attempt=dict(number=n,stage=req['stage'],bank=req['issuer'],request_sha256=sig);self.summary['attempts'].append(attempt)
        if rp.exists():
            if canonical(read(rp))!=canonical(record):raise old.Halt('REQUEST_CHANGED')
            if not cp.exists():raise old.Halt('UNKNOWN_DISPATCH')
            r=read(cp)
        else:
            if cp.exists() or any(p.exists() for p in (rp.with_name(name+'.tmp'),cp.with_name(name+'.tmp'))):raise old.Halt('INCOMPLETE_JOURNAL')
            if {p.name for p in (self.out/'requests').glob('*.json')}-self.used:raise old.Halt('UNCONSUMED_JOURNAL')
            if any(read(p)['request_sha256']==sig for p in (self.out/'requests').glob('*.json')):raise old.Halt('DUPLICATE_WIRE')
            write_new(rp,record);print(f'[{n}/{self.cap}] {req["stage"]}: {len(wire["input"]):,} chars',flush=True)
            try:r=dict(request_sha256=sig,provider=self.send(wire))
            except Exception as e:r=dict(request_sha256=sig,status='UNKNOWN_DISPATCH',error_type=type(e).__name__)
            write_new(cp,r)
        if r['request_sha256']!=sig:raise old.Halt('RECEIPT_HASH_MISMATCH')
        p=r.get('provider')
        if not p:raise old.Halt('UNKNOWN_DISPATCH')
        attempt.update({k:p.get(k) for k in ('status','usage','provider_response_id','reported_model','seconds','http_status','error_code','error_param','incomplete_reason')})
        if p.get('status')!='completed':raise old.Halt('PROVIDER_'+str(p.get('status')))
        if not p.get('provider_response_id') or p['provider_response_id'] in self.seen:raise old.Halt('DUPLICATE_OR_MISSING_PROVIDER_ID')
        self.seen.add(p['provider_response_id'])
        try:return json.loads(p['raw'])
        except (ValueError,TypeError,KeyError) as e:attempt['parse_error']=str(e)[:500];return None
    def check(self):
        if {p.name for p in (self.out/'requests').glob('*.json')}-self.used:raise old.Halt('UNCONSUMED_JOURNAL')


def tracking_batches(db,*,rich_context=False):
    ids=[r[0] for r in db.execute('SELECT id FROM initiative WHERE issuer=? ORDER BY id',(BANK,))];batch=[];count=0
    for i in ids:
        n=db.execute('SELECT COUNT(*) FROM detail WHERE initiative_id=?',(i,)).fetchone()[0]
        if not n:continue
        try:
            if batch and count+n>50:raise ValueError('Batch target')
            s.track_request(db,BANK,batch+[i],rich_context=rich_context)
        except ValueError:
            if not batch:raise
            yield s.track_request(db,BANK,batch,rich_context=rich_context);batch=[i];count=n;s.track_request(db,BANK,batch,rich_context=rich_context)
        else:batch.append(i);count+=n
    if batch:yield s.track_request(db,BANK,batch,rich_context=rich_context)


def run(root,out,model,send,*,cap=CAP,db_factory=open_store):
    root=Path(root);out=Path(out);result=out.parent/(out.name+'.zip')
    if not 1<=cap<=CAP:raise ValueError('Invalid call cap')
    with worker_lock(out):
        if result.exists():print('Existing result; return '+str(result));return result
        hist,reads=history(root);paid=reads[BANK]
        with closing(db_factory()) as db:
            imported=import_snapshot(db,root);all_ids,requests=plan(db,paid)
            config=dict(version='bank-scale-1',model=model,cap=cap,tokens=old.TOKENS,bank=BANK,history=hist,source_batch=imported['batch_id'],facts=all_ids,read_request_ids=[q['request_id'] for q in requests],reused_read=paid[2])
            if not out.exists():
                out.mkdir();(out/'requests').mkdir();(out/'receipts').mkdir();write_new(out/'run.json',config)
            elif read(out/'run.json')!=config:raise ValueError('Run configuration changed; do not resend')
            if (out/'summary.json').exists():return package(out,result)
            summary=dict(history=hist,attempts=[],bank=BANK,imported_facts=imported['facts'],bank_fact_count=len(all_ids),read_batches=[],dedup_batches=[],tracking_batches=[],notes='Isolated proposals, not formal research or confirmed product metrics. Pending duplicates are preserved separately but are not resolved counts.')
            j=Journal(out,model,cap,hist,summary,send);cards=[];status='COMPLETED_PROPOSALS'
            try:
                q,resp,sig=paid;rr=s.validate_readings(db,q,resp);summary['read_batches'].append(dict(reused_read_sha256=sig,**rr));cards.extend(rr['cards'])
                for q in requests:
                    rr=s.validate_readings(db,q,j.request(q));summary['read_batches'].append(rr);cards.extend(rr['cards'])
                if not cards:raise old.Halt('NO_VALID_CARDS')
                iq=b.identity_request(db,cards);ident=b.identities(cards,j.request(iq));summary['identity']=ident
                groups=ident['groups'];all_grouped=[];pending=[]
                for req in b.batch_groups(groups,lambda gs:b.dedup_request(db,cards,gs)):
                    d=b.duplicate_decisions(cards,req['binding']['groups'],j.request(req));summary['dedup_batches'].append(d);all_grouped.extend(d['groups']);pending.extend(d['pending'])
                # Only once all dedup decisions are collected: bank-global slot IDs retained.
                uncertain=[x['slot'] for x in ident['dispositions'] if x['status']!='IDENTIFIED']
                summary['grouping']=s.apply_grouping(db,dict(binding=dict(cards=cards),issuer=BANK),dict(groups=all_grouped,uncertain=uncertain))
                summary['pending_duplicate_slots']=sorted(pending)
                summary['pending_duplicate_detail_ids']=sorted({x['detail_id'] for x in summary['grouping']['dispositions'] if x['slot'] in pending and x['status']=='GROUPED'})
                for req in tracking_batches(db):
                    t=s.apply_tracking(db,req,j.request(req));summary['tracking_batches'].append(dict(detail_ids=req['binding']['detail_ids'],**t))
                j.check()
                if pending or any(x['status']!='IDENTIFIED' for x in ident['dispositions']) or any(x['status']=='QUARANTINED' for r in summary['read_batches'] for x in r['dispositions']) or any(x['status'] in {'QUARANTINED','UNASSIGNED'} for x in summary['grouping']['dispositions']) or any(x['status']=='QUARANTINED' for r in summary['tracking_batches'] for x in r['links']) or any(x['status']=='UNRESOLVED' for r in summary['tracking_batches'] for x in r['dispositions']):status='PARTIAL_PROPOSALS'
            except old.Halt as e:status=str(e)
            except Exception as e:status='LOCAL_ERROR';summary.update(error_type=type(e).__name__,error=str(e)[:3000])
            summary['projection']={t:[dict(r) for r in db.execute('SELECT * FROM '+t)] for t in ('initiative','feature','detail','detail_evidence','followup','decision')}
            anchors={r['anchor_id'] for r in summary['projection']['detail_evidence']}
            for d in summary['projection']['decision']:anchors.update(json.loads(d['evidence']))
            summary['projection']['anchors']=[dict(db.execute('SELECT * FROM anchor WHERE id=?',(a,)).fetchone()) for a in sorted(anchors)]
            summary['metrics_provisional']={scope:metrics(db,issuer=BANK,scope=scope) for scope in ('AI','DIGITAL')}
            summary['metrics_excluding_pending_duplicates']=filtered_metrics(summary)
            summary['status']=status
        write_new(out/'summary.json',summary);return package(out,result)


def filtered_metrics(summary):
    """Projection-only counts excluding unresolved duplicate endpoints. These
    are still model proposals, never an independently approved product total.
    """
    p=summary['projection'];pending=set(summary.get('pending_duplicate_detail_ids',[]));out={}
    for scope in ('AI','DIGITAL'):
        initiatives={i['id'] for i in p['initiative'] if i['scope']==scope};details={d['id']:d['initiative_id'] for d in p['detail'] if d['initiative_id'] in initiatives and d['id'] not in pending};followed={f['earlier_id'] for f in p['followup'] if f['earlier_id'] in details and f['later_id'] in details}
        out[scope]=dict(initiatives=len(set(details.values())),details=len(details),followed_initiatives=len({details[i] for i in followed}),followed_details=len(followed))
    return out


def reviewed_bank_history(root,db):
    """Reconstruct paid source reads from immutable receipts, never trust a
    projected count or a manually corrected response as new model output."""
    hist,reads=history(root);paid=reads[BANK];ids,requests=plan(db,paid)
    path=root/old.EVIDENCE/BANK_RESULT
    if sha_file(path)!=BANK_SHA:raise ValueError('Bank-scale evidence hash mismatch')
    with zipfile.ZipFile(path) as z:
        if z.testzip():raise ValueError('Corrupt bank-scale evidence')
        config=json.loads(z.read('run.json'));saved=json.loads(z.read('summary.json'))
        if config['history']!=hist or config['facts']!=ids or config['read_request_ids']!=[q['request_id'] for q in requests] or config['reused_read']!=paid[2]:raise ValueError('Bank-scale source plan mismatch')
        seen={h['provider_response_id'] for h in hist};hashes={h['request_sha256'] for h in hist};replayed=[]
        rr=s.validate_readings(db,paid[0],paid[1]);replayed.append((paid[0],rr,paid[2]))
        for a in saved['attempts']:
            n=a['number'];name=f'requests/{n:02}.json';q=json.loads(z.read(name));r=json.loads(z.read(name.replace('requests/','receipts/')));provider=r['provider'];req=q['request'];sig=digest(q['wire'])
            if sig!=q['request_sha256'] or sig!=r['request_sha256'] or sig!=a['request_sha256'] or sig in hashes or digest({k:v for k,v in req.items() if k!='request_id'})!=req['request_id'] or provider['status']!='completed' or not provider['provider_response_id'] or provider['provider_response_id'] in seen or provider['provider_response_id']!=a['provider_response_id']:raise ValueError('Bank-scale receipt mismatch')
            seen.add(provider['provider_response_id']);hashes.add(sig);hist.append(dict(file=BANK_RESULT,request=name,request_sha256=sig,provider_response_id=provider['provider_response_id'],usage=provider['usage'],reported_model=provider['reported_model']))
            if req['stage']=='READ':
                if canonical(req)!=canonical(requests[len(replayed)-1]):raise ValueError('Paid source binding differs')
                rr=s.validate_readings(db,req,json.loads(provider['raw']));replayed.append((req,rr,sig))
        if len(replayed)!=len(requests)+1:raise ValueError('Incomplete prior reading evidence')
        for (_,rr,_),prior in zip(replayed,saved['read_batches'],strict=True):
            # Pydantic inserts its installed version in diagnostic help URLs.
            # Compare all actual dispositions, anchors and claims, ignoring only that URL version.
            def stable(x):return re.sub(r'errors\.pydantic\.dev/\d+\.\d+/', 'errors.pydantic.dev/VERSION/',canonical(x))
            if stable(rr)!=stable({k:v for k,v in prior.items() if k!='reused_read_sha256'}):raise ValueError('Paid reading replay differs from returned result')
    return hist,ids,replayed


def source_bound_plan(db,replayed):
    """If a response refers to a different candidate, the entire original
    batch is suspect, including exclusions with no anchor. For other batches
    retain valid prior proposals, selectively re-read rejected records."""
    keep=[];retry=[];audit=[]
    for req,r,sig in replayed:
        drift=any(x['status']=='QUARANTINED' and x.get('reason')=='Source outside original candidate' for x in r['dispositions'])
        chosen={x['fact_id'] for x in r['dispositions'] if drift or x['status']=='QUARANTINED'}
        retry.extend(x['fact_id'] for x in r['dispositions'] if x['fact_id'] in chosen)
        keep.append(dict(reused_read_sha256=sig,cards=[c for c in r['cards'] if c['fact_id'] not in chosen],dispositions=[dict(x,contract='legacy-read-proposal') for x in r['dispositions'] if x['fact_id'] not in chosen],unexpected_slots=[]))
        if chosen:audit.append(dict(request_sha256=sig,batch_source_mismatch=drift,reconsidered=[x['fact_id'] for x in r['dispositions'] if x['fact_id'] in chosen]))
    def split(xs):
        try:yield s.bound_read_request(db,xs)
        except ValueError as e:
            if 'too large' not in str(e) or len(xs)<2:raise
            mid=len(xs)//2;yield from split(xs[:mid]);yield from split(xs[mid:])
    qs=[q for i in range(0,len(retry),6) for q in split(retry[i:i+6])]
    return keep,retry,qs,audit


def reviewed_identity_request(db,cards):
    q=b.identity_request(db,cards);q.pop('request_id')
    q['instructions']+='\nA feature is a substantive capability or distinct functional scope, NOT an evidence type or lifecycle stage. Overall initiative planning, building, deployment, customer introduction, overall adoption and overall measured benefit belong to the initiative-level null feature, when source scope supports this. Do not label launch, rollout, usage or measurement as separate features just because the statements describe different stages. Different populations remain visible on the details; they are not made equivalent by grouping. For all-UNVERIFIED groups put slots in uncertain; a familiar product name alone is not direct AI or DIGITAL scope evidence.'
    if len(canonical(q['payload']))+len(q['instructions'])+len(canonical(s.strict_format('IDENTITY')))>s.MAX_CHARS:raise ValueError('Request too large; whole identity coverage required')
    return dict(q,request_id=digest(q))


def recover_paid_bound_history(root,db,hist,ids,prior,retry,qs):
    """Verify immutable source-bound requests and receipts, then normalize only
    source-coordinate enclosure errors. No new provider calls here."""
    path=root/old.EVIDENCE/BOUND_RESULT
    if sha_file(path)!=BOUND_SHA:raise ValueError('Source-bound evidence hash mismatch')
    hist=list(hist);seen={h['provider_response_id'] for h in hist};hashes={h['request_sha256'] for h in hist};recovered=[]
    with zipfile.ZipFile(path) as z:
        if z.testzip():raise ValueError('Corrupt source-bound evidence')
        config=json.loads(z.read('run.json'));saved=json.loads(z.read('summary.json'))
        if config['history']!=hist or config['facts']!=ids or config['reconsidered']!=retry or config['read_request_ids']!=[q['request_id'] for q in qs] or config['prior_bank_sha256']!=BANK_SHA:raise ValueError('Source-bound plan mismatch')
        if canonical(saved['read_batches'][:len(prior)])!=canonical(prior):raise ValueError('Prior reused readings differ')
        attempts=saved['attempts']
        if sorted(a['number'] for a in attempts)!=list(range(1,len(attempts)+1)):raise ValueError('Incomplete source-bound receipt sequence')
        for a in attempts:
            name=f'{a["number"]:02}.json';q=json.loads(z.read('requests/'+name));r=json.loads(z.read('receipts/'+name));req=q['request'];p=r['provider'];sig=digest(q['wire'])
            if sig!=q['request_sha256'] or sig!=r['request_sha256'] or sig!=a['request_sha256'] or sig in hashes or digest({k:v for k,v in req.items() if k!='request_id'})!=req['request_id'] or p['status']!='completed' or not p['provider_response_id'] or p['provider_response_id'] in seen or p['provider_response_id']!=a['provider_response_id'] or p['usage']!=a['usage']:raise ValueError('Source-bound receipt mismatch')
            seen.add(p['provider_response_id']);hashes.add(sig);hist.append(dict(file=BOUND_RESULT,request='requests/'+name,request_sha256=sig,provider_response_id=p['provider_response_id'],usage=p['usage'],reported_model=p['reported_model']))
            if req['stage']=='READ_BOUND':
                idx=len(recovered)
                if idx>=len(qs) or canonical(req)!=canonical(qs[idx]):raise ValueError('Paid bound reading source mismatch')
                raw=json.loads(p['raw']);rr=s.validate_bound_readings(db,req,raw)
                if canonical(rr)!=canonical(saved['read_batches'][len(prior)+idx]):raise ValueError('Paid bound reading replay differs')
                recovered.append(dict(reused_read_sha256=sig,**s.recover_bound_context(db,req,raw)))
    if len(recovered)!=len(qs):raise ValueError('Incomplete source-bound reading evidence')
    return hist,prior+recovered


def run_source_bound(root,out,model,send,*,cap=CAP,db_factory=open_store,recover_paid=False):
    root=Path(root);out=Path(out);result=out.parent/(out.name+'.zip')
    if not 1<=cap<=CAP:raise ValueError('Invalid call cap')
    with worker_lock(out):
        if result.exists():print('Existing result; return '+str(result));return result
        with closing(db_factory()) as db:
            imported=import_snapshot(db,root);hist,ids,replayed=reviewed_bank_history(root,db)
            prior,retry,qs,audit=source_bound_plan(db,replayed)
            retained=[x['fact_id'] for r in prior for x in r['dispositions']]
            if sorted(retained+retry)!=sorted(ids):raise ValueError('Incomplete selective read plan')
            config=dict(version='bank-source-bound-1',model=model,cap=cap,tokens=old.TOKENS,bank=BANK,history=hist,source_batch=imported['batch_id'],facts=ids,reconsidered=retry,read_request_ids=[q['request_id'] for q in qs],prior_bank_sha256=BANK_SHA)
            if recover_paid:
                hist,prior=recover_paid_bound_history(root,db,hist,ids,prior,retry,qs)
                gap_qs=s.gap_requests(db,BANK)
                config.update(version='bank-integrated-2',history=hist,replayed_read_request_ids=config.pop('read_request_ids'),read_request_ids=[],prior_bound_sha256=BOUND_SHA,gap_request_ids=[q['request_id'] for q in gap_qs])
                qs=[]
                if sorted(x['fact_id'] for r in prior for x in r['dispositions'])!=sorted(ids):raise ValueError('Recovered reading coverage mismatch')
            if not out.exists():
                out.mkdir();(out/'requests').mkdir();(out/'receipts').mkdir();write_new(out/'run.json',config)
            elif read(out/'run.json')!=config:raise ValueError('Run configuration changed; do not resend')
            if (out/'summary.json').exists():return package(out,result)
            summary=dict(history=hist,attempts=[],bank=BANK,imported_facts=imported['facts'],bank_fact_count=len(ids),read_batches=prior,selective_read_audit=audit,dedup_batches=[],tracking_batches=[],notes='Isolated proposals, not formal research or approved metrics. Legacy exclusions without binding remain proposals.')
            j=Journal(out,model,cap,hist,summary,send);cards=[c for r in prior for c in r['cards']];status='COMPLETED_PROPOSALS'
            try:
                for q in qs:
                    rr=s.validate_bound_readings(db,q,j.request(q));summary['read_batches'].append(rr);cards.extend(rr['cards'])
                if recover_paid:
                    summary['gap_batches']=[]
                    for gq in gap_qs:
                        gap=s.apply_gap_scan(db,gq,j.request(gq));summary['gap_batches'].append(gap);cards.extend(gap['cards'])
                if not cards:raise old.Halt('NO_VALID_CARDS')
                iq=b.flat_identity_request(db,cards) if recover_paid else reviewed_identity_request(db,cards)
                ident=(b.flat_identities if recover_paid else b.identities)(cards,j.request(iq));summary['identity']=ident
                all_grouped=[];pending=[]
                for req in b.batch_groups(ident['groups'],lambda gs:b.dedup_request(db,cards,gs)):
                    d=b.duplicate_decisions(cards,req['binding']['groups'],j.request(req));summary['dedup_batches'].append(d);all_grouped.extend(d['groups']);pending.extend(d['pending'])
                uncertain=[x['slot'] for x in ident['dispositions'] if x['status']!='IDENTIFIED']
                summary['grouping']=s.apply_grouping(db,dict(binding=dict(cards=cards),issuer=BANK),dict(groups=all_grouped,uncertain=uncertain))
                summary['pending_duplicate_slots']=sorted(pending)
                summary['pending_duplicate_detail_ids']=sorted({x['detail_id'] for x in summary['grouping']['dispositions'] if x['slot'] in pending and x['status']=='GROUPED'})
                for req in tracking_batches(db,rich_context=recover_paid):
                    t=s.apply_tracking(db,req,j.request(req));summary['tracking_batches'].append(dict(detail_ids=req['binding']['detail_ids'],**t))
                j.check()
                if any(x['status'] in {'PARTIAL','UNRESOLVED'} for r in summary.get('gap_batches',[]) for x in r['dispositions']) or pending or any(x['status']!='IDENTIFIED' for x in ident['dispositions']) or any(x['status'] in {'QUARANTINED','UNCERTAIN'} for r in summary['read_batches'] for x in r['dispositions']) or any(x['status'] in {'QUARANTINED','UNASSIGNED'} for x in summary['grouping']['dispositions']) or any(x['status']=='QUARANTINED' for r in summary['tracking_batches'] for x in r['links']) or any(x['status']=='UNRESOLVED' for r in summary['tracking_batches'] for x in r['dispositions']):status='PARTIAL_PROPOSALS'
            except old.Halt as e:status=str(e)
            except Exception as e:status='LOCAL_ERROR';summary.update(error_type=type(e).__name__,error=str(e)[:3000])
            summary['projection']={t:[dict(r) for r in db.execute('SELECT * FROM '+t)] for t in ('initiative','feature','detail','detail_evidence','followup','decision')}
            anchors={r['anchor_id'] for r in summary['projection']['detail_evidence']}
            for d in summary['projection']['decision']:anchors.update(json.loads(d['evidence']))
            for r in summary['read_batches']+summary.get('gap_batches',[]):
                for d in r['dispositions']:
                    anchors.update(d.get('basis_anchors',[]));anchors.update(d.get('basis_context_anchors',[]))
                for c in r['cards']:anchors.update(c['claim']+c['scope_support']+c['context'])
            summary['projection']['anchors']=[dict(db.execute('SELECT * FROM anchor WHERE id=?',(a,)).fetchone()) for a in sorted(anchors)]
            summary['metrics_provisional']={scope:metrics(db,issuer=BANK,scope=scope) for scope in ('AI','DIGITAL')}
            summary['metrics_excluding_pending_duplicates']=filtered_metrics(summary);summary['status']=status
        write_new(out/'summary.json',summary);return package(out,result)

def main():
    raise SystemExit('This pilot is retired. Use current START_HERE.md corpus command; no calls sent.')
if __name__=='__main__':main()
