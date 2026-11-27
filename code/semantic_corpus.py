"""Isolated cross-bank extension of the source-bound pipeline.
No production writes. Replays original paid evidence and preserves prior links
only when the same source-bound claims and new model proposal agree.
"""
from __future__ import annotations
import argparse, json, os, zipfile, re
from pathlib import Path
from contextlib import closing
from initiative_store import open_store,import_snapshot,metrics,_row
from semantic_resolution import canonical,digest
import semantic_intake as s
import semantic_bank as b
import semantic_bank_pilot as p
from semantic_pilot import worker_lock,write_new,read,sha_file,package

EVIDENCE=p.old.EVIDENCE
LATEST='BankAI_Bank_Integrated_Results.zip'
LATEST_SHA='3eac564492faa7a1374a634abab2d9258c103e3e4811043cc81a71b7fe1b6d0a'
OUT='BankAI_Corpus_US_Bancorp_Results'
BANK='US_Bancorp'
CAP=48
USB_RESULT=OUT+'.zip'
USB_SHA='5ac396d26699dcd4f91855b04e70dfcd9a62c4e4643413f957bb722cb421711f'
USB_NEXT='BankAI_Corpus_US_Bancorp_Refined_Results'
CITI_NEXT='BankAI_Corpus_Citi_Results'
BOFA_NEXT='BankAI_Corpus_BofA_Results'
BOFA_BANK='Bank_of_America'
REFINED_SHA='4aaf47698285d61639257843ee766e0536ab1d2d2682dbc9fe9968d5cc2b9fec'
CITI_SHA='523c79661d0ce321dc704dd205b4ef9c0bd309d6b9344d9a17c1ebb927051170'
FINAL_CAP=120


def evidence_records(path,expected):
    if sha_file(path)!=expected:raise ValueError('Evidence ZIP hash mismatch: '+path.name)
    with zipfile.ZipFile(path) as z:
        if z.testzip():raise ValueError('Evidence ZIP CRC failure')
        config=json.loads(z.read('run.json'));summary=json.loads(z.read('summary.json'));records=[]
        seen={x['provider_response_id'] for x in config['history']};hashes={x['request_sha256'] for x in config['history']}
        for i,a in enumerate(summary['attempts'],1):
            name=f'requests/{i:02}.json';q=json.loads(z.read(name));r=json.loads(z.read(name.replace('requests/','receipts/')));provider=r['provider'];req=q['request'];sig=digest(q['wire'])
            if a['number']!=i or sig!=q['request_sha256'] or sig!=r['request_sha256'] or sig!=a['request_sha256'] or sig in hashes or digest({k:v for k,v in req.items() if k!='request_id'})!=req['request_id'] or provider['status']!='completed' or provider['provider_response_id']!=a['provider_response_id'] or provider['provider_response_id'] in seen or provider['usage']!=a['usage']:raise ValueError('Paid receipt mismatch')
            records.append((name,q,r));seen.add(provider['provider_response_id']);hashes.add(sig)
        if len(records)!=len([n for n in z.namelist() if n.startswith('requests/')]) or len(records)!=len([n for n in z.namelist() if n.startswith('receipts/')]):raise ValueError('Extra or missing paid record')
    return config,summary,records


def history(root,db):
    hist,ids,replayed=p.reviewed_bank_history(root,db);prior,retry,qs,audit=p.source_bound_plan(db,replayed)
    hist,_=p.recover_paid_bound_history(root,db,hist,ids,prior,retry,qs)
    cfg,saved,records=evidence_records(root/EVIDENCE/LATEST,LATEST_SHA)
    if cfg['history']!=hist:raise ValueError('Latest history differs')
    for name,q,r in records:
        v=r['provider'];hist.append(dict(file=LATEST,request=name,request_sha256=q['request_sha256'],provider_response_id=v['provider_response_id'],usage=v['usage'],reported_model=v['reported_model']))
    return hist,saved


def detail_signature(d):
    return {k:v for k,v in d.items() if k not in {'id','initiative_id','feature_id','decision_id'}}


def retain_prior_agreement(db,prior_summary,prior_records,current_batches):
    """No new semantic decision: match identical claims, then replay an old
    accepted link if a current proposal agrees on direction/type/time basis.
    Re-verify both source quotes with current authorized context. A disagreement,
    ambiguous remap or changed detail is left pending; never bypass add_followup.
    """
    prior=prior_summary['projection'];old_details={d['id']:d for d in prior['detail']}
    old_scopes={i['id']:i['scope'] for i in prior['initiative']}
    old_evidence={d['id']:sorted((e['fact_id'],e['anchor_id']) for e in prior['detail_evidence'] if e['detail_id']==d['id']) for d in prior['detail']}
    current=[dict(d) for d in db.execute('SELECT * FROM detail')]
    current_evidence={d['id']:sorted(tuple(r) for r in db.execute('SELECT fact_id,anchor_id FROM detail_evidence WHERE detail_id=?',(d['id'],))) for d in current}
    def remap(oid):
        old=old_details[oid];matches=[d['id'] for d in current if current_evidence[d['id']]==old_evidence[oid] and detail_signature(d)==detail_signature(old) and _row(db,'initiative',d['initiative_id'])['scope']==old_scopes[old['initiative_id']]]
        return matches[0] if len(matches)==1 else None
    # Match original paid TRACK response to the independently replayed accepted edge.
    accepted={(x['earlier_id'],x['later_id'],x['kind'],x['time_basis']) for x in prior['followup']};audit=[]
    for name,rec,receipt in prior_records:
        q=rec['request']
        if q['stage']!='TRACK':continue
        ids=q['binding']['detail_ids'];raw=json.loads(receipt['provider']['raw'])
        for proposal in raw.get('links',[]):
            try:
                link=s.LinkProposal.model_validate(proposal);oa,ob=ids[link.earlier-1],ids[link.later-1]
            except (ValueError,IndexError):continue
            if (oa,ob,link.kind,link.time_basis) not in accepted:continue
            a,c=remap(oa),remap(ob)
            record=dict(prior_request=rec['request_sha256'],prior_provider=receipt['provider']['provider_response_id'],prior_pair=[oa,ob],current_pair=[a,c],kind=link.kind)
            if not a or not c:record.update(status='PENDING_CHANGED_ENDPOINT');audit.append(record);continue
            if db.execute('SELECT 1 FROM followup WHERE earlier_id=? AND later_id=?',(a,c)).fetchone():record.update(status='ALREADY_PRESENT');audit.append(record);continue
            agreement=False
            for t in current_batches:
                for x in t['links']:
                    prop=x.get('proposal')
                    if not prop:continue
                    try:
                        u,v=(t['detail_ids'][prop[k]-1] for k in ('earlier','later'))
                        if (u,v,prop['kind'],prop['time_basis'])==(a,c,link.kind,link.time_basis):agreement=True
                    except (KeyError,IndexError,TypeError):continue
            if not agreement:record.update(status='PENDING_NO_CURRENT_AGREEMENT');audit.append(record);continue
            issuer=_row(db,'initiative',_row(db,'detail',a)['initiative_id'])['issuer'];iid=_row(db,'detail',a)['initiative_id']
            req=s.track_request(db,issuer,[iid],rich_context=True);slots=req['binding']['detail_ids']
            if c not in slots:record.update(status='PENDING_CHANGED_INITIATIVE');audit.append(record);continue
            prop=link.model_dump();prop.update(earlier=slots.index(a)+1,later=slots.index(c)+1)
            out=s.apply_tracking(db,req,dict(links=[prop],no_link=[]));record.update(result=out['links'][0],status='REPLAYED_AGREEMENT' if out['links'][0]['status']=='LINKED' else 'PENDING_REVALIDATION');audit.append(record)
    return audit


def plan(db,bank,paid):
    if paid is not None:
        req,response,sig=paid
        old_ids=list(req['binding']['facts'].values())
        if req['issuer']!=bank or canonical(s.read_request(db,old_ids))!=canonical(req):raise ValueError('Prior paid source differs')
        r=s.validate_readings(db,req,response);dis={x['fact_id']:x for x in r['dispositions']}
        reuse={x['fact_id'] for x in r['dispositions'] if x['status']=='KEEP'}
        if any(x.get('reason')=='Source outside original candidate' for x in r['dispositions']):reuse=set()
        prior=dict(reused_read_sha256=sig,cards=[x for x in r['cards'] if x['fact_id'] in reuse],dispositions=[dict(dis[x],contract='legacy-source-validated-keep-proposal') for x in old_ids if x in reuse])
    else:
        old_ids=[];reuse=set();prior=dict(reused_read_sha256=None,cards=[],dispositions=[])
    ids=[x[0] for x in db.execute('''SELECT f.id FROM raw_fact f JOIN fact_anchor fa ON fa.fact_id=f.id JOIN anchor a ON a.id=fa.anchor_id JOIN source_block b ON b.document_id=a.document_id AND b.block_id=a.block_id AND b.block_sha=a.block_sha WHERE f.issuer=? GROUP BY f.id ORDER BY MIN(a.document_id),MIN(b.ordinal),f.id''',(bank,))]
    if len(ids)!=db.execute('SELECT COUNT(*) FROM raw_fact WHERE issuer=?',(bank,)).fetchone()[0] or not set(old_ids)<=set(ids):raise ValueError('Incomplete bank source coverage')
    left=[x for x in ids if x not in reuse]
    def split(batch):
        try:yield s.bound_read_request(db,batch)
        except ValueError as e:
            if 'too large' not in str(e) or len(batch)<2:raise
            m=len(batch)//2;yield from split(batch[:m]);yield from split(batch[m:])
    qs=[q for i in range(0,len(left),6) for q in split(left[i:i+6])]
    gaps=s.gap_requests(db,bank)
    if sorted(list(reuse)+[i for q in qs for i in q['binding']['facts'].values()])!=sorted(ids):raise ValueError('Coverage mismatch')
    return ids,prior,qs,gaps


def tracking_requests(db,bank,*,report_status=False):
    # Review each initiative independently (not long lists of unrelated plans).
    # Distinct-source eligibility is a data check, not a semantic judgment.
    for row in db.execute("SELECT id FROM initiative WHERE issuer=? ORDER BY CASE scope WHEN 'AI' THEN 0 ELSE 1 END,id",(bank,)).fetchall():
        iid=row[0];docs={x[0] for x in db.execute('SELECT DISTINCT a.document_id FROM detail d JOIN detail_evidence e ON e.detail_id=d.id JOIN anchor a ON a.id=e.anchor_id WHERE d.initiative_id=?',(iid,))}
        if len(docs)<2:continue
        yield s.report_track_request(db,bank,[iid]) if report_status else s.track_request(db,bank,[iid],rich_context=True)


def append_history(root,hist,path,expected):
    cfg,saved,records=evidence_records(path,expected)
    if cfg['history']!=hist:raise ValueError('Prior corpus history mismatch')
    for name,q,r in records:
        v=r['provider'];hist.append(dict(file=path.name,request=name,request_sha256=q['request_sha256'],provider_response_id=v['provider_response_id'],usage=v['usage'],reported_model=v['reported_model']))
    return saved,records


def replay_usb_reading(db,qs,gaps,prior,saved,records):
    """Revalidate the original paid READ and GAP records before using them.
    All later identity/dedup/tracking receipts remain immutable history."""
    rb=[prior];gb=[];scanned=set()
    jobs=qs+gaps
    if len(records)<len(jobs):raise ValueError('Prior run did not finish source reading')
    for q,(_,rec,receipt) in zip(jobs,records):
        if canonical(q)!=canonical(rec['request']):raise ValueError('Prior source request differs; do not resend')
        result=json.loads(receipt['provider']['raw'])
        if q['stage']=='READ_BOUND':rb.append(s.recover_bound_context(db,q,result))
        elif q['stage']=='GAP_SCAN':
            gb.append(s.apply_gap_scan(db,q,result));scanned.update((v['document_id'],v['block_id']) for v in q['binding']['blocks'].values())
        else:raise ValueError('Unexpected prior source stage')
    def comparable(value):
        # Pydantic diagnostic links embed the installed minor version; preserve
        # exact diagnostics in the journal but ignore that suffix for replay.
        return re.sub(r'https://errors\.pydantic\.dev/2\.\d+/v/', 'https://errors.pydantic.dev/2.x/v/',canonical(value))
    if comparable(rb)!=comparable(saved['read_batches']) or comparable(gb)!=comparable(saved['gap_batches']):raise ValueError('Source replay differs from paid result')
    return rb,gb,scanned


def nearby_blocks(db,cards):
    """A bounded, source-based expansion around concrete AI claims. Do not
    scan arbitrary financial pages. On HTML use neighboring blocks; on PDF
    use up to two neighboring blocks on the same physical page. Every block
    still needs an independent model decision and exact source quotation."""
    out=set()
    for c in cards:
        if c['scope']!='AI' or c.get('original_value_missing'):continue
        for aid in c['claim']:
            a=_row(db,'anchor',aid)
            r=db.execute('SELECT * FROM source_block WHERE document_id=? AND block_id=? AND block_sha=?',(a['document_id'],a['block_id'],a['block_sha'])).fetchone()
            for x in db.execute('SELECT * FROM source_block WHERE document_id=? AND ordinal BETWEEN ? AND ?',(a['document_id'],r['ordinal']-2,r['ordinal']+2)):
                if x['page']!=r['page'] or len(x['text'].strip())<60:continue
                out.add((x['document_id'],x['block_id']))
    return out


class ReuseJournal(p.Journal):
    def __init__(self,*args,reusable=(),**kwargs):
        super().__init__(*args,**kwargs)
        self.reusable={q['request_sha256']:(name,q,r) for name,q,r in reusable}
        self.reused=set()
    def request(self,req):
        sig=digest(p.old.wire_for(req,self.model))
        if sig not in self.reusable:return super().request(req)
        name,q,r=self.reusable[sig]
        if sig in self.reused or canonical(q['request'])!=canonical(req):raise p.old.Halt('PRIOR_PAID_BINDING_MISMATCH')
        self.reused.add(sig)
        self.summary.setdefault('reused_requests',[]).append(dict(file=USB_RESULT,request=name,request_sha256=sig,provider_response_id=r['provider']['provider_response_id'],stage=req['stage']))
        return json.loads(r['provider']['raw'])


def review_ai_identity(db,cards,initial,j):
    """A focused second identity review, not a new document read or a merge by name.
    Include every direct AI proposal (also previously excluded/uncertain), plus
    its previously grouped UNVERIFIED companions. No cross-bank or DIGITAL merges.
    Rebuild the full partition from per-card decisions; invalid/missing responses
    remain unresolved, not silently treated as good. Original first pass retained.
    """
    selected={i for i,c in enumerate(cards,1) if c['scope']=='AI'}
    for g in initial['groups']:
        members={n for f in g['features'] for n in f['members']}
        if members & selected:selected.update(n for n in members if cards[n-1]['scope']=='UNVERIFIED')
    slots=sorted(selected)
    if not slots:return initial,dict(status='NO_AI_CARDS',slots=[],original=initial)
    subset=[cards[n-1] for n in slots]
    req=b.flat_identity_request(db,subset,wide=True)
    prior={x['slot']:x for x in initial['dispositions']}
    req['payload']['previous_assignments']=[dict(slot=i,**{k:prior[n].get(k) for k in ('status','initiative','feature')}) for i,n in enumerate(slots,1)]
    req['instructions']+='\nThis is an independent cross-report identity review of AI-related claims only. Previous assignments are fallible hints, not evidence. Compare ALL reports before assigning names. Look for the same program or function described in different years by a changed name, a rollout versus usage versus reported benefit, or a named platform versus an explicitly supported unnamed description. Use a single identical initiative name only when the source establishes the same concrete program or use case. Do not merge merely because both use GenAI or concern employees; keep different products, customer/employee populations and functions distinct. Do not count broad strategy or mixed savings as a separate concrete AI plan. Preserve all distinct events; do not infer a numerical trend. Reconsider exclusions from source evidence. If identity is unclear, mark UNCERTAIN.'
    req['version']='bank-flat-ai-review-1';req.pop('request_id');req['request_id']=digest(req)
    if len(canonical(req['payload']))+len(req['instructions'])+len(canonical(s.strict_format('IDENTITY_FLAT')))>360000:raise ValueError('AI identity review request too large')
    response=j.request(req)
    local=b.flat_identities(subset,response)
    # Preserve every original non-AI decision. Restore global slots; local
    # rejected/missing rows are intentionally UNCERTAIN, not dropped.
    merged={n:dict(x) for n,x in prior.items()}
    for d in local['dispositions']:
        n=slots[d['slot']-1]
        item={k:d.get(k) for k in ('status','initiative','feature','reason')}
        if item['status']=='UNRESOLVED':item.update(status='UNCERTAIN',initiative=None,feature=None)
        merged[n]=dict(slot=n,**item)
    for n,d in list(merged.items()):
        if d['status']=='UNRESOLVED':merged[n]=dict(slot=n,status='UNCERTAIN',initiative=None,feature=None,reason=d['reason'])
    combined=b.flat_identities(cards,dict(assignments=list(merged.values())))
    return combined,dict(status='REVIEWED_PROPOSALS',slots=slots,original=initial,review=local,request_id=req['request_id'])


def run(root,out,model,send,*,cap=CAP,bank=BANK,db_factory=open_store,next_version=False,prior_extra=None,final_bank=False):
    root=Path(root);out=Path(out);result=out.parent/(out.name+'.zip')
    if not 1<=cap<=(FINAL_CAP if final_bank else 100 if next_version else CAP):raise ValueError('Invalid cap')
    with worker_lock(out):
        if result.exists():print('Return existing',result);return result
        with closing(db_factory()) as db:
            imported=import_snapshot(db,root);hist,wf=history(root,db);_,reads=p.history(root);ids,prior,qs,gaps=plan(db,bank,reads.get(bank))
            rb=[prior];gb=[];scanned=set();reusable=[]
            if next_version:
                usb,records=append_history(root,hist,root/EVIDENCE/USB_RESULT,USB_SHA)
                if bank==BANK:
                    rb,gb,scanned=replay_usb_reading(db,qs,gaps,prior,usb,records);qs=[];gaps=[];reusable=records
                if final_bank:
                    if bank!=BOFA_BANK or prior_extra is not None:raise ValueError('Invalid final tranche')
                    append_history(root,hist,root/EVIDENCE/(USB_NEXT+'.zip'),REFINED_SHA)
                    append_history(root,hist,root/EVIDENCE/(CITI_NEXT+'.zip'),CITI_SHA)
                elif prior_extra is not None:append_history(root,hist,Path(prior_extra),sha_file(prior_extra))
            config=dict(version='corpus-bank-2' if next_version else 'corpus-bank-1',bank=bank,model=model,cap=cap,tokens=p.old.TOKENS,source_batch=imported['batch_id'],history=hist,facts=ids,read_request_ids=[q['request_id'] for q in qs],gap_request_ids=[q['request_id'] for q in gaps],reused=prior['reused_read_sha256'])
            if next_version:config.update(identity_max_tokens=32000,neighbor_policy='same-page +-2 blocks around AI claims; not previously scanned')
            if final_bank:config.update(version='corpus-bank-3',identity_review='AI-only cross-report reconciliation')
            if len(qs)+len(gaps)+1>cap:raise ValueError('Call cap cannot cover reading and identity; no calls sent')
            if not out.exists():
                out.mkdir();(out/'requests').mkdir();(out/'receipts').mkdir();write_new(out/'run.json',config)
            elif read(out/'run.json')!=config:raise ValueError('Run configuration changed; no calls sent')
            if (out/'summary.json').exists():return package(out,result)
            summary=dict(history=hist,attempts=[],bank=bank,imported_facts=imported['facts'],bank_fact_count=len(ids),read_batches=rb,gap_batches=gb,dedup_batches=[],tracking_batches=[],notes='Isolated corpus tranche; not formal or approved metrics. Single-document initiatives not sent to cross-document tracking.')
            j=ReuseJournal(out,model,cap,hist,summary,send,reusable=reusable);cards=[c for r in rb+gb for c in r['cards']];status='PARTIAL_PROPOSALS'
            try:
                for q in qs:
                    response=j.request(q);rr=s.recover_bound_context(db,q,response);summary['read_batches'].append(rr);cards.extend(rr['cards'])
                if sorted(x['fact_id'] for r in summary['read_batches'] for x in r['dispositions'])!=sorted(ids):raise ValueError('Incomplete reading disposition')
                for q in gaps:
                    rr=s.apply_gap_scan(db,q,j.request(q));summary['gap_batches'].append(rr);cards.extend(rr['cards']);scanned.update((v['document_id'],v['block_id']) for v in q['binding']['blocks'].values())
                if next_version:
                    extra=nearby_blocks(db,cards)-scanned
                    requests=s.gap_requests(db,bank,extra_blocks=extra,only_extra=True)
                    summary['neighbor_scan']=dict(block_count=len(extra),request_count=len(requests),requests=[q['request_id'] for q in requests])
                    for q in requests:
                        rr=s.apply_gap_scan(db,q,j.request(q));summary['gap_batches'].append(rr);cards.extend(rr['cards'])
                if not cards:raise p.old.Halt('NO_VALID_CARDS')
                iq=b.flat_identity_request(db,cards,wide=next_version);ident=b.flat_identities(cards,j.request(iq));summary['identity']=ident
                if final_bank:
                    ident,audit=review_ai_identity(db,cards,ident,j);summary['identity_review']=audit;summary['identity']=ident
                all_grouped=[];pending=[]
                for req in b.batch_groups(ident['groups'],lambda gs:b.dedup_request(db,cards,gs)):
                    d=b.duplicate_decisions(cards,req['binding']['groups'],j.request(req));summary['dedup_batches'].append(d);all_grouped.extend(d['groups']);pending.extend(d['pending'])
                summary['grouping']=s.apply_grouping(db,dict(binding=dict(cards=cards),issuer=bank),dict(groups=all_grouped,uncertain=[x['slot'] for x in ident['dispositions'] if x['status']!='IDENTIFIED']))
                summary['pending_duplicate_slots']=sorted(pending);summary['pending_duplicate_detail_ids']=sorted({x['detail_id'] for x in summary['grouping']['dispositions'] if x['slot'] in pending and x['status']=='GROUPED'})
                for req in tracking_requests(db,bank,report_status=next_version):
                    t=s.apply_tracking(db,req,j.request(req));summary['tracking_batches'].append(dict(detail_ids=req['binding']['detail_ids'],**t))
                j.check();status='PROPOSALS_PROCESSED_NOT_APPROVED'
            except p.old.Halt as e:status=str(e)
            except Exception as e:status='LOCAL_ERROR';summary.update(error_type=type(e).__name__,error=str(e)[:3000])
            summary['tracking_coverage']={'reviewed_detail_ids':sorted({d for t in summary['tracking_batches'] for d in t['detail_ids']}),'not_reviewed_detail_ids':sorted({r[0] for r in db.execute('SELECT id FROM detail')}-{d for t in summary['tracking_batches'] for d in t['detail_ids']})}
            summary['projection']={t:[dict(r) for r in db.execute('SELECT * FROM '+t)] for t in ('initiative','feature','detail','detail_evidence','followup','decision')};anchors={r['anchor_id'] for r in summary['projection']['detail_evidence']}
            for d in summary['projection']['decision']:anchors.update(json.loads(d['evidence']))
            for r in summary['read_batches']+summary['gap_batches']:
                for d in r['dispositions']:anchors.update(d.get('basis_anchors',[]));anchors.update(d.get('basis_context_anchors',[]))
                for c in r['cards']:anchors.update(c['claim']+c['scope_support']+c['context'])
            summary['projection']['anchors']=[dict(_row(db,'anchor',a)) for a in sorted(anchors)];summary['metrics_provisional']={scope:metrics(db,issuer=bank,scope=scope) for scope in ('AI','DIGITAL')};summary['metrics_excluding_pending_duplicates']=p.filtered_metrics(summary);summary['status']=status
        write_new(out/'summary.json',summary);return package(out,result)


def main():
    raise SystemExit('Bank-scale paid analysis retired. See START_HERE.md for unified review; no calls sent.')
if __name__=='__main__':main()
