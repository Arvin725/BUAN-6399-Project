"""One-time migration adapter for the immutable, explicitly reviewed subset.
No new model result, no inferred semantic relationship, no research approval.
The normal writer owns identities, claims and evidence; legacy relation verdicts
retain their exact provenance and do not pretend to satisfy newer time contracts.
"""
from pathlib import Path
from collections import defaultdict
import json
import zipfile
import semantic_product_store as p
import semantic_product_preview as preview
import semantic_evidence as review
import semantic_relationships as relationships
from semantic_resolution import canonical, digest, _id, _record
from semantic_pilot import sha_file

SPAN_REVIEW=Path('docs/corpus_review_evidence/PRODUCT_MIGRATION_SPAN_REVIEW.json')
ACTOR='AI_DEVELOPER_SOURCE_REVIEW (migration of existing reviewed subset; not provider output)'


def _anchor(db,a):
    s=db.execute('SELECT text,locator FROM source_block WHERE document_id=? AND block_id=? AND block_sha=?',(a['document_id'],a['block_id'],a['block_sha'])).fetchone()
    if not s or s['text'][a['start']:a['end']]!=a['quote'] or s['locator']!=a['locator']:raise ValueError('Reviewed source span differs')
    return p.store.context_anchor(db,a['document_id'],a['block_id'],a['start'],a['end'])



def import_ledger_receipts(db,root):
    """Index all prior paid wires, including quality/relationship comparisons.
    Preserve original archives; verify each missing receipt against actual bytes.
    """
    history,*_=p.documents.combined_history(root)
    from contextlib import ExitStack
    with ExitStack() as stack,p.store.transaction(db):
        archives={};added=0
        for r in history:
            pid=r['provider_response_id'];sig=r['request_sha256']
            existing=db.execute('SELECT wire_sha FROM input_receipt WHERE id=?',(pid,)).fetchone()
            if existing:
                if existing[0]!=sig:raise ValueError('Existing paid receipt identity differs')
                continue
            file=str(r['file']).replace('\\','/')
            candidates=[root/file,root/p.documents.EVIDENCE/file]
            path=next((x.resolve() for x in candidates if x.is_file() and x.resolve().is_relative_to(root)),None)
            if path is None:raise ValueError('Missing original paid receipt archive')
            if path not in archives:
                aid=sha_file(path); z=stack.enter_context(zipfile.ZipFile(path))
                if z.testzip():raise ValueError('Corrupt paid receipt archive')
                archives[path]=(aid,z)
                if not db.execute('SELECT 1 FROM input_artifact WHERE id=?',(aid,)).fetchone():
                    p.store._put(db,'input_artifact',dict(id=aid,path=path.relative_to(root).as_posix(),payload=canonical(dict(kind='VERIFIED_PAID_HISTORY_ARCHIVE',sha256=aid))))
            aid,z=archives[path];name=r['request'];q=json.loads(z.read(name));envelope=json.loads(z.read(name.replace('requests/','receipts/')));provider=envelope['provider']
            if digest(q['wire'])!=sig or q['request_sha256']!=sig or envelope['request_sha256']!=sig or any(provider[k]!=r[k] for k in ('provider_response_id','reported_model','usage')) or provider['status']!='completed':raise ValueError('Historical paid receipt binding differs')
            p.store._put(db,'input_receipt',dict(id=pid,wire_sha=sig,artifact_id=aid,payload=canonical(r)));added+=1
    return added


def migrate_reviewed(db,root):
    root=Path(root).resolve()
    # Verify the original paid relationship archive and source-review projection.
    old=review.verify(root); v=preview.project(root)
    summary,_,_,_=relationships.load(root); projection=summary['projection']
    old_details={x['id']:x for x in projection['detail']}
    old_anchors={x['id']:x for x in projection['anchors']}
    old_evidence=defaultdict(list)
    for x in projection['detail_evidence']:old_evidence[x['detail_id']].append(x)
    spans=json.loads((root/SPAN_REVIEW).read_text(encoding='utf-8'))
    if spans['reviewer_type']!='AI_DEVELOPER_SOURCE_REVIEW' or spans['preview_ledger_sha256']!=sha_file(root/preview.w.EVIDENCE/preview.LEDGER):raise ValueError('Span review provenance differs')
    corrections={x['detail_id']:x for x in spans['claims']}
    if len(corrections)!=len(spans['claims']):raise ValueError('Duplicate reviewed span correction')
    manifest=dict(version='reviewed-subset-migration-1',historical_review_sha256=sha_file(root/review.OUTPUT),relationship_archive_sha256=old['source_sha256'],historical_ledger_sha256=old['ledger_sha256'],preview_ledger_sha256=spans['preview_ledger_sha256'],span_review_sha256=sha_file(root/SPAN_REVIEW),reviewer=ACTOR)
    mid=digest(manifest)
    existing=db.execute('SELECT payload FROM reviewed_migration WHERE id=?',(mid,)).fetchone()
    if existing:
        if existing[0]!=canonical(manifest):raise ValueError('Migration provenance differs')
        return dict(status='ALREADY_MIGRATED',metrics=p.product_metrics(db),newly_indexed_receipts=import_ledger_receipts(db,root))
    if db.execute('SELECT 1 FROM reviewed_migration').fetchone():raise ValueError('A different migration exists; explicit revision required')
    # Do not silently combine a preexisting accepted registry with this snapshot.
    if db.execute('SELECT 1 FROM detail').fetchone() or db.execute('SELECT 1 FROM initiative').fetchone() or db.execute('SELECT 1 FROM integration_decision').fetchone():raise ValueError('Migrate reviewed baseline before new decisions')
    with p.store.transaction(db):
        p.store._put(db,'reviewed_migration',dict(id=mid,payload=canonical(manifest)))
        added_receipts=import_ledger_receipts(db,root)
        used_corrections=set(); all_ids=set(); facts_seen=set()
        for program in v['programs']:
            issuer,name=program['bank'],program['program']; iid=_id('initiative',issuer,p.store._key(name))
            prepared=[]
            for d in program['details']:
                did=d['id']; prior=old_details.get(did)
                if did in all_ids:raise ValueError('Repeated reviewed detail')
                all_ids.add(did)
                if prior:
                    pairs=[(x['fact_id'],_anchor(db,old_anchors[x['anchor_id']])) for x in old_evidence[did]]
                else:
                    pairs=[(did,a) for a in p.store.raw_anchors(db,did)]
                if not pairs:raise ValueError('Missing reviewed original claims')
                originals=[dict(p.store._row(db,'anchor',a)) for _,a in pairs]
                key=lambda a:(a['document_id'],a['locator'],a['quote'])
                if {key(a) for a in originals}!={(a['document'],a['locator'],a['quote']) for a in d['evidence']}:raise ValueError('Preview evidence differs from candidate source')
                correction=corrections.get(did)
                if correction:
                    if len(pairs)!=1 or correction['original_quote_sha256']!=digest(originals[0]['quote']):raise ValueError('Reviewed split source differs')
                    a=originals[0];q=correction['quote'];off=a['quote'].find(q)
                    if off<0 or a['quote'].find(q,off+1)>=0 or not correction['reason'].strip():raise ValueError('Invalid reviewed split span')
                    pairs=[(pairs[0][0],p.store.context_anchor(db,a['document_id'],a['block_id'],a['start']+off,a['start']+off+len(q)))];used_corrections.add(did)
                fact_spans=defaultdict(list)
                for fid,aid in pairs:
                    c=db.execute('SELECT * FROM candidate_input WHERE fact_id=?',(fid,)).fetchone()
                    if not c:raise ValueError('Reviewed candidate missing')
                    # The later, verified source review may supersede a provisional
                    # quarantine. Preserve the original disposition separately; no
                    # other candidate is promoted by this exception.
                    if c['input_status']=='EXCLUDE':raise ValueError('Reviewed candidate was explicitly excluded; reconcile before migration')
                    fact_spans[fid].append(aid)
                prepared.append((d,prior,fact_spans,correction))
            support=sorted({a for _,_,fs,_ in prepared for aa in fs.values() for a in aa})
            p.store.add_initiative(db,iid,issuer,name,'AI',actor=ACTOR,reason='Existing reviewed product program membership; not a newly inferred identity.',evidence=support)
            for d,prior,fs,correction in prepared:
                did=d['id'];fids=sorted(fs);ev=sorted({a for aa in fs.values() for a in aa})
                if set(fids)&facts_seen:raise ValueError('Repeated reviewed fact; explicit split migration required')
                facts_seen.update(fids)
                raw={f:json.loads(p.store._row(db,'raw_fact',f)['payload']) for f in fids}
                classification=any((r['kind'],r['modality'])!=(d['kind'],d['modality']) for r in raw.values())
                # Prior model-only feature and metric/date metadata are retained as hypotheses,
                # not copied as verified structured facts by this migration.
                reason='Preserve existing reviewed statement and claim source.'
                if correction:reason+=' '+correction['reason']
                p.store.add_detail(db,did,iid,d['kind'],d['modality'],d['statement'],fids,actor=ACTOR,reason=reason,evidence=sorted(set(ev)|{a for f in fids for a in p.store.raw_anchors(db,f)}),claim_spans=fs,classification_correction='Existing reviewed classification supersedes raw extraction.' if classification else None)
                payload=dict(reviewed_detail=d,prior_model_detail=prior,original_claims={f:p.store.raw_anchors(db,f) for f in fids},prior_input_status={f:db.execute('SELECT input_status FROM candidate_input WHERE fact_id=?',(f,)).fetchone()[0] for f in fids},span_review=correction)
                p.store._put(db,'reviewed_detail',dict(detail_id=did,migration_id=mid,payload=canonical(payload)))
                req=dict(stage='MIGRATE_SOURCE_REVIEW',target=issuer,migration_id=mid,detail_id=did,fact_ids=fids);req['request_id']=digest(req)
                _record(db,req,dict(request_id=req['request_id'],origin='EXISTING_DEVELOPER_REVIEW',detail_id=did),ACTOR)
                for f in fids:p.store._put(db,'integration_decision',dict(fact_id=f,request_id=req['request_id'],status='ACCEPTED',origin='MIGRATED_SOURCE_REVIEW'))
            for l in program['links']:
                a,b=l['earlier_id'],l['later_id']
                if a==b or any(p.store._row(db,'detail',x)['initiative_id']!=iid for x in (a,b)):raise ValueError('Reviewed relation scope differs')
                p.store._put(db,'reviewed_relation',dict(earlier_id=a,later_id=b,relation=l['relation'],migration_id=mid,payload=canonical(l)))
        if used_corrections!=set(corrections):raise ValueError('Unused span review')
        # Compare every bank as well as total; never force the expected numbers.
        for bank in ['ALL',*sorted(set(v['analyzed_documents'].values()))]:
            a=preview.counts(v,bank);b=p.product_metrics(db,None if bank=='ALL' else bank)
            if a!={k:b[z] for k,z in [('documents','source_documents'),('programs','initiatives'),('followed_programs','followed_initiatives'),('details','details'),('followed_details','followed_details'),('analyzed','imported_documents')]}:raise ValueError('Reviewed migration totals differ: '+bank)
        if db.execute('PRAGMA foreign_key_check').fetchall():raise ValueError('Migration foreign key integrity failed')
    return dict(status='MIGRATED',metrics=p.product_metrics(db),newly_indexed_receipts=added_receipts,relations={k:n for k,n in db.execute('SELECT relation,COUNT(*) FROM product_relation GROUP BY relation')})
