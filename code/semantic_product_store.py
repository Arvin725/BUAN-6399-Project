"""Common candidate intake and canonical transaction boundary, not an LLM engine.

The existing initiative_store/semantic_batch own identities and writes. This
module imports immutable candidate evidence from the two current workspaces.
It never promotes a model proposal merely because it was source-bound.
"""
from __future__ import annotations
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import zipfile

import initiative_store as store
import semantic_batch as batch
import semantic_documents as documents
import semantic_unify as unify
from semantic_resolution import canonical, digest
from semantic_pilot import sha_file
from baseline import sha

AREA=Path('output/semantic_review/product.sqlite3')
_WINDOWS = os.name == 'nt'

def publish_new_file(staged, target):
    """Publish a closed, complete sibling-volume file without replacing a target.

    Windows os.rename refuses an existing destination and does not require
    hard-link support (e.g. Google Drive for desktop). POSIX rename can
    replace an existing destination, so retain its exclusive hard-link path.
    The caller owns staging cleanup. Other filesystem errors propagate.
    """
    if _WINDOWS:
        os.rename(staged, target)
    else:
        os.link(staged, target)

RAW_TABLES=('batch','document','disclosure','source_block','anchor','anchor_alias','raw_identity','raw_fact','batch_fact','fact_anchor')
SCHEMA='''
CREATE TABLE IF NOT EXISTS candidate_input(fact_id TEXT PRIMARY KEY REFERENCES raw_fact(id), origin TEXT NOT NULL, input_status TEXT NOT NULL, provenance TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS candidate_observation(id TEXT PRIMARY KEY, fact_id TEXT NOT NULL REFERENCES raw_fact(id), payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS input_artifact(id TEXT PRIMARY KEY, path TEXT NOT NULL, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS input_receipt(id TEXT PRIMARY KEY, wire_sha TEXT NOT NULL UNIQUE, artifact_id TEXT NOT NULL REFERENCES input_artifact(id), payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reviewed_migration(id TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reviewed_detail(detail_id TEXT PRIMARY KEY REFERENCES detail(id), migration_id TEXT NOT NULL REFERENCES reviewed_migration(id), payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reviewed_relation(earlier_id TEXT REFERENCES detail(id), later_id TEXT REFERENCES detail(id), relation TEXT NOT NULL CHECK(relation IN ('DETAIL_FOLLOWUP','PROGRAM_PROGRESS','PROGRAM_HISTORY')), migration_id TEXT NOT NULL REFERENCES reviewed_migration(id), payload TEXT NOT NULL, PRIMARY KEY(earlier_id,later_id), CHECK(earlier_id<>later_id));
CREATE VIEW IF NOT EXISTS product_relation AS
 SELECT earlier_id,later_id,'DETAIL_FOLLOWUP' AS relation,'STRICT_FOLLOWUP' AS origin,decision_id AS provenance FROM followup
 UNION ALL SELECT earlier_id,later_id,relation,'MIGRATED_SOURCE_REVIEW',payload FROM reviewed_relation r
 WHERE NOT EXISTS(SELECT 1 FROM followup f WHERE f.earlier_id=r.earlier_id AND f.later_id=r.later_id);
CREATE TABLE IF NOT EXISTS semantic_run(id TEXT PRIMARY KEY, model TEXT NOT NULL, cap INTEGER NOT NULL CHECK(cap>0));
CREATE TABLE IF NOT EXISTS semantic_proposal(request_id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES semantic_run(id), wire_sha TEXT NOT NULL UNIQUE, request TEXT NOT NULL, wire TEXT NOT NULL, status TEXT NOT NULL, provider_id TEXT UNIQUE, receipt TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS semantic_proposal_fact(request_id TEXT REFERENCES semantic_proposal(request_id), fact_id TEXT REFERENCES raw_fact(id), PRIMARY KEY(request_id,fact_id));
CREATE INDEX IF NOT EXISTS proposal_fact_idx ON semantic_proposal_fact(fact_id);
CREATE TABLE IF NOT EXISTS semantic_proposal_pair(request_id TEXT REFERENCES semantic_proposal(request_id), earlier_id TEXT REFERENCES detail(id), later_id TEXT REFERENCES detail(id), PRIMARY KEY(request_id,earlier_id,later_id));
CREATE INDEX IF NOT EXISTS proposal_pair_idx ON semantic_proposal_pair(earlier_id,later_id);
CREATE TABLE IF NOT EXISTS product_read_job(document_id TEXT PRIMARY KEY REFERENCES document(id), model TEXT NOT NULL, source_index TEXT NOT NULL, source_digest TEXT NOT NULL, plan_digest TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS product_read_packet(request_id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES product_read_job(document_id), ordinal INTEGER NOT NULL, request TEXT NOT NULL, UNIQUE(document_id,ordinal));
CREATE TABLE IF NOT EXISTS product_read_disposition(document_id TEXT NOT NULL REFERENCES product_read_job(document_id), block_id TEXT NOT NULL, request_id TEXT REFERENCES semantic_proposal(request_id), payload TEXT NOT NULL, PRIMARY KEY(document_id,block_id));
CREATE TABLE IF NOT EXISTS product_document_run(run_id TEXT PRIMARY KEY REFERENCES semantic_run(id), document_id TEXT NOT NULL REFERENCES product_read_job(document_id));
CREATE TABLE IF NOT EXISTS product_group_mode(document_id TEXT PRIMARY KEY REFERENCES product_read_job(document_id), predecessor TEXT NOT NULL REFERENCES semantic_proposal(request_id));
CREATE TABLE IF NOT EXISTS product_identity_revision(document_id TEXT PRIMARY KEY REFERENCES product_read_job(document_id), predecessor TEXT NOT NULL REFERENCES semantic_proposal(request_id), coverage_request TEXT NOT NULL REFERENCES product_supplement_packet(request_id), run_id TEXT NOT NULL REFERENCES semantic_run(id), stop_at INTEGER NOT NULL CHECK(stop_at>0));
CREATE TABLE IF NOT EXISTS product_quality_pilot(document_id TEXT PRIMARY KEY REFERENCES product_read_job(document_id));
CREATE TABLE IF NOT EXISTS product_continuation_grant(id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES semantic_run(id), document_id TEXT NOT NULL REFERENCES product_read_job(document_id), prior_cap INTEGER NOT NULL CHECK(prior_cap>0), extra_calls INTEGER NOT NULL CHECK(extra_calls=2), group_request TEXT NOT NULL UNIQUE, group_payload TEXT NOT NULL, UNIQUE(run_id,prior_cap));
CREATE TABLE IF NOT EXISTS product_quality_link(request_id TEXT PRIMARY KEY REFERENCES semantic_proposal(request_id), parent_id TEXT NOT NULL UNIQUE REFERENCES semantic_proposal(request_id), document_id TEXT NOT NULL REFERENCES product_read_job(document_id));
CREATE TABLE IF NOT EXISTS product_quality_binding_audit(request_id TEXT PRIMARY KEY REFERENCES semantic_proposal(request_id), raw_sha TEXT NOT NULL, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS product_group_derivative(request_id TEXT PRIMARY KEY REFERENCES semantic_proposal(request_id), batch_id TEXT NOT NULL, raw_sha TEXT NOT NULL, compiled TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS product_group_span_review(request_id TEXT PRIMARY KEY REFERENCES semantic_proposal(request_id), payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS product_group_reference_audit(request_id TEXT PRIMARY KEY REFERENCES semantic_proposal(request_id), raw_sha TEXT NOT NULL, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS product_supplement_packet(request_id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES product_read_job(document_id), parent_fact TEXT REFERENCES raw_fact(id), request TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS product_supplement_grant(id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES semantic_run(id), document_id TEXT NOT NULL REFERENCES product_read_job(document_id), prior_cap INTEGER NOT NULL CHECK(prior_cap>0), request_id TEXT NOT NULL UNIQUE REFERENCES product_supplement_packet(request_id), UNIQUE(run_id,prior_cap));
CREATE TABLE IF NOT EXISTS product_supplement_result(request_id TEXT PRIMARY KEY REFERENCES semantic_proposal(request_id), payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS integration_decision(fact_id TEXT PRIMARY KEY REFERENCES raw_fact(id), request_id TEXT NOT NULL REFERENCES semantic_review(request_id), status TEXT NOT NULL CHECK(status IN ('ACCEPTED','EXCLUDED','PENDING')), origin TEXT NOT NULL);
'''


def open_product(path):
    if str(path)!=':memory:' and Path(path).exists():
        with closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True)) as prior:
            if not prior.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='candidate_input'").fetchone():
                raise ValueError('Not an initialized canonical product store')
    db=store.open_store(path)
    try:
        # The corpus is a provisional projection; do not allow this boundary to
        # accidentally treat it as an accepted registry.
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='review_card'").fetchone():
            raise ValueError('Provisional corpus cannot be the product database')
        from semantic_resolution import _schema
        _schema(db)
        db.executescript(SCHEMA)
        return db
    except BaseException:
        db.close();raise


def relative_artifact(root, value):
    p=(root/str(value).replace('\\','/')).resolve()
    if not p.is_relative_to(root) or not p.is_file():
        raise ValueError('Missing or unsafe artifact path')
    return p


def original_bytes(root, relative_path, document_sha):
    """Verify the original byte stream whether stored directly or in a result archive."""
    try:
        path=relative_artifact(Path(root).resolve(),relative_path)
    except ValueError as exc:
        raise ValueError('Original source file unavailable') from exc
    limit=300*1024*1024
    if path.suffix.lower()=='.zip':
        with zipfile.ZipFile(path) as z:
            names={'original.pdf','original.html','original.htm','original.mhtml','original.mht','original.txt'}
            members=[entry for entry in z.infolist() if entry.filename in names]
            if len(members)!=1 or members[0].file_size>limit:
                raise ValueError('Original archive member unavailable or oversized')
            raw=z.read(members[0])
    else:
        if path.stat().st_size>limit:
            raise ValueError('Original exceeds download limit')
        raw=path.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=document_sha:
        raise ValueError('Original source hash differs')
    return raw


def import_history(db,root):
    """Reuse verified corpus raw rows; never copy its provisional initiative rows."""
    root=Path(root).resolve();manifest=unify.verify_installed(root)
    artifact=root/unify.TARGET;aid=manifest['database_sha256']
    if sha_file(artifact)!=aid:raise ValueError('Historical artifact changed')
    if db.execute('SELECT 1 FROM input_artifact WHERE id=?',(aid,)).fetchone():return aid
    with closing(sqlite3.connect(artifact.as_uri()+'?mode=ro',uri=True)) as old,store.transaction(db):
        old.row_factory=sqlite3.Row
        store._put(db,'input_artifact',dict(id=aid,path=unify.TARGET.as_posix(),payload=canonical(manifest)))
        for table in RAW_TABLES:
            for row in old.execute('SELECT * FROM '+table):store._put(db,table,dict(row))
        for row in old.execute('SELECT * FROM review_fact'):
            x=dict(row);fid=x['fact_id']
            store._put(db,'candidate_input',dict(fact_id=fid,origin='HISTORICAL',input_status=x['status'],provenance=canonical(dict(artifact=aid,review=x))))
        for row in old.execute('SELECT * FROM review_card'):
            x=dict(row);store._put(db,'candidate_observation',dict(id=digest([aid,x['bank'],x['slot']]),fact_id=x['fact_id'],payload=canonical(x)))
        for row in old.execute('SELECT * FROM review_receipt'):
            x=dict(row);store._put(db,'input_receipt',dict(id=x['provider_response_id'],wire_sha=x['request_sha256'],artifact_id=aid,payload=canonical(x)))
    return aid


def import_document(db,root,entry,receipts):
    """Import a workspace result only after rechecking its source and receipts.

    Workspace artifacts are immutable input; if interrupted after workspace
    commit, a retry can safely fill the canonical store without paid dispatch.
    """
    root=Path(root).resolve();source=entry['source'];report=entry['report'];h=source['document'];aid=entry['result_sha']
    path=relative_artifact(root,entry['artifact'])
    if sha_file(path)!=aid or report['source_sha']!=h or report['bank']!=source['bank'] or report['status']!='NEW_DOCUMENT_PROPOSALS_NOT_APPROVED':raise ValueError('Document result binding differs')
    fingerprint=canonical(dict(source_index_sha=digest(source),report_sha=digest(report),source_sha=h))
    existing=db.execute('SELECT payload FROM input_artifact WHERE id=?',(aid,)).fetchone()
    if existing:
        if existing[0]!=fingerprint:raise ValueError('Stored document input differs')
        return False
    if report.get('recovered_ids'):
        # Existing version-specific recovery protocol, not a new case classifier.
        replay_source,replay_report,replay_receipts=documents.recover(root)
        if (source,report)!=(replay_source,replay_report):raise ValueError('Recovered document replay differs')
        expected=replay_receipts
    else:
        audit=documents.source_review_audit(path)
        if (source,report)!=(audit['source'],audit['report']):raise ValueError('Workspace and archived paid result differ')
        with zipfile.ZipFile(path) as z:
            expected,_=documents.checked_receipts(z,report,report['history'],entry['artifact'])
    # File labels may differ between imported archive and workspace; wire and
    # provider identities must agree, including the model and usage fields.
    for r in expected:
        saved=receipts.get(r['provider_response_id'])
        if not saved or any(saved[k]!=r[k] for k in ('request_sha256','usage','reported_model')):raise ValueError('Missing workspace receipt')
    with store.transaction(db):
        artifact=path.relative_to(root).as_posix()
        store._put(db,'input_artifact',dict(id=aid,path=artifact,payload=fingerprint))
        store._put(db,'batch',dict(id=aid,source=artifact))
        prior=db.execute('SELECT issuer FROM document WHERE id=?',(h,)).fetchone()
        if prior:raise ValueError('Document already present with another source-index version; no overwrite')
        store._put(db,'document',dict(id=h,issuer=source['bank'],path=artifact))
        blocks={}
        for n,b in enumerate(source['blocks']):
            if b['id'] in blocks:raise ValueError('Repeated source block')
            blocks[b['id']]=b
            store._put(db,'source_block',dict(document_id=h,block_id=b['id'],block_sha=sha(b['text']),ordinal=n,page=b.get('page'),kind=b.get('kind'),parent_id=None,bbox=None,locator=b['locator'],text=b['text']))
        pub=source.get('publication');publication=None
        if pub:
            b=blocks.get(pub['source_block'])
            if not b:raise ValueError('Publication source block missing')
            # Operator-supplied date is matched to source, not an event date.
            from semantic_incremental import locate
            lo,hi=locate(b['text'],pub['quote'])
            a=store.context_anchor(db,h,b['id'],lo,hi)
            store._put(db,'anchor_alias',dict(raw_id=a,anchor_id=a))
            publication=dict(pub,anchor_ids=[a])
        metadata=dict(file_sha256=h,issuer_id=source['bank'],source_type='UNCLASSIFIED',source_name=source['source'],source_url=source.get('source_url'),original_member='original'+Path(source['source']).suffix.lower(),parser_version=source['parser_version'],publication=publication,coverage='PARTIAL',provenance=source['qualification'])
        store._put(db,'disclosure',dict(batch_id=aid,document_id=h,metadata=canonical(metadata)))
        for r in expected:
            store._put(db,'input_receipt',dict(id=r['provider_response_id'],wire_sha=r['request_sha256'],artifact_id=aid,payload=canonical(r)))
        for c in report['cards']:
            fid=c['id'];anchors=[]
            if c['bank']!=source['bank']:raise ValueError('Cross-bank candidate')
            for ev in c['evidence']:
                b=blocks[ev['block_id']]
                if ev['document']!=h or ev['locator']!=b['locator'] or b['text'][ev['start']:ev['end']]!=ev['quote']:raise ValueError('Candidate source mismatch')
                anchors.append(store.context_anchor(db,h,b['id'],ev['start'],ev['end']))
            if not anchors:raise ValueError('Candidate has no original claim')
            payload=dict(c['detail'],fact_id=fid,issuer_id=c['bank'],initiative_id=None,anchor_ids=anchors,initiative=c['name'],feature=c['feature'],scope=c['scope'],scope_support=c['scope_support'],request_id=c['request_id'])
            store._put(db,'raw_fact',dict(id=fid,issuer=c['bank'],payload=canonical(payload),raw_identity_id=None))
            store._put(db,'batch_fact',dict(batch_id=aid,fact_id=fid))
            for a in anchors:store._put(db,'fact_anchor',dict(fact_id=fid,anchor_id=a))
            store._put(db,'candidate_input',dict(fact_id=fid,origin='INCREMENTAL',input_status='PROPOSED',provenance=canonical(dict(artifact=aid,request_id=c['request_id']))))
            store._put(db,'candidate_observation',dict(id=digest([aid,fid]),fact_id=fid,payload=canonical(c)))
    return True


def sync_workspace(db,root,document_sha=None):
    path=documents.database(root)
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as w:
        receipts={pid:json.loads(p) for pid,p in w.execute('SELECT id,payload FROM receipt')}
        entries=[dict(result_sha=sig,artifact=artifact,**json.loads(p)) for sig,artifact,p in w.execute('SELECT result_sha,artifact,payload FROM document'+(' WHERE sha=?' if document_sha else '')+' ORDER BY rowid',(document_sha,) if document_sha else ())]
    return sum(import_document(db,root,e,receipts) for e in entries)


def pending_facts(db,issuer=None):
    """Default queue never silently promotes or reprocesses historical exclusions.
    They remain addressable for targeted source-gap/re-review work.
    """
    sql="""SELECT f.id FROM raw_fact f JOIN candidate_input c ON c.fact_id=f.id
      LEFT JOIN integration_decision d ON d.fact_id=f.id
      WHERE c.input_status IN ('KEEP','PROPOSED') AND d.fact_id IS NULL"""
    return [r[0] for r in db.execute(sql+(' AND f.issuer=?' if issuer else '')+' ORDER BY f.id',(issuer,) if issuer else ())]


def prepare_batch(db,fact_ids,window=8):
    return batch.batch_request(db,fact_ids,window,policy='integration-auto')


def prepare_group_batch(db,fact_ids,window=8):
    return batch.batch_request(db,fact_ids,window,policy='group-auto')


def prepare_local_review_batch(db,fact_ids,window=8):
    """Full source and registry for explicit offline review only; not a provider request."""
    return batch.batch_request(db,fact_ids,window,policy='integration3-local-review')


def apply_reviewed_batch(db,request,response,*,reviewer,origin='EXPLICIT_REVIEW',model_claims=False):
    """Explicit reviewed decision only. No new model dispatch or self-approval.

    The same original transaction writes detail evidence, identity, and status.
    Historical extraction state is retained separately from current disposition.
    """
    if origin not in ('EXPLICIT_REVIEW','MODEL_PROPOSAL_REVIEW','ENGINEERING_FIXTURE_REVIEW'):raise ValueError('Invalid review origin')
    local_review=request.get('version','').endswith('-integration3-local-review')
    if local_review and (origin!='EXPLICIT_REVIEW' or model_claims):raise ValueError('Local packet requires explicit source review')
    if not request.get('version','').endswith(('-integration1','-integration2','-integration3','-integration3-local-review','-integration4-compact','-integration5-catalog')):raise ValueError('Use the shared integration packet')
    with store.transaction(db):
        for fid in request['fact_ids']:
            if not db.execute('SELECT 1 FROM candidate_input WHERE fact_id=?',(fid,)).fetchone():raise ValueError('Candidate input not registered')
            old=db.execute('SELECT request_id,status FROM integration_decision WHERE fact_id=?',(fid,)).fetchone()
            if old and old['request_id']!=request['request_id'] and old['status']!='PENDING':raise ValueError('Final decision already recorded; revision required')
        result=batch.apply_batch(db,request,response,reviewer=reviewer,allow_reviewed_claims=origin in ('EXPLICIT_REVIEW','ENGINEERING_FIXTURE_REVIEW') or (origin=='MODEL_PROPOSAL_REVIEW' and model_claims),allow_duplicate_claims=model_claims)
        if result=='ALREADY_APPLIED':return result
        for d in response['decisions']:
            status={'NEW_DETAIL':'ACCEPTED','SAME_EVENT':'ACCEPTED','SPLIT':'ACCEPTED','DEFER':'PENDING','OUT_OF_SCOPE':'EXCLUDED'}[d['action']]
            db.execute('''INSERT INTO integration_decision VALUES(?,?,?,?) ON CONFLICT(fact_id) DO UPDATE SET request_id=excluded.request_id,status=excluded.status,origin=excluded.origin''',(d['fact_id'],request['request_id'],status,origin))
        return result


def prepare_followups(db,initiative_id,earlier_id=None,*,touched_id=None,version=None,selected_pairs=None):
    from semantic_resolution import followup_request
    return followup_request(db,initiative_id,earlier_id,product=True,touched_id=touched_id,version=version,selected_pairs=selected_pairs)


def apply_reviewed_followups(db,request,response,*,reviewer):
    from semantic_resolution import apply_followups
    with store.transaction(db):
        for d in request['details']:
            if not db.execute("""SELECT 1 FROM detail_evidence e JOIN integration_decision s ON s.fact_id=e.fact_id
              WHERE e.detail_id=? AND s.status='ACCEPTED'""",(d['id'],)).fetchone():raise ValueError('Follow-up endpoint is not accepted product evidence')
        return apply_followups(db,request,response,reviewer=reviewer)


def product_records(db,issuer=None,scope='AI'):
    """Canonical product read, never a historical display ledger or research sample."""
    if scope not in {'AI','DIGITAL'}:raise ValueError('Invalid scope')
    rows=[]
    query="SELECT * FROM initiative WHERE scope=?"+(' AND issuer=?' if issuer else '')+' ORDER BY issuer,id'
    for i in db.execute(query,(scope,issuer) if issuer else (scope,)):
        details=[]
        for d in db.execute('SELECT * FROM detail WHERE initiative_id=? ORDER BY id',(i['id'],)):
            refs=[dict(a) for a in db.execute("""SELECT DISTINCT a.*,doc.path AS source_path FROM detail_evidence e
               JOIN anchor a ON a.id=e.anchor_id JOIN document doc ON doc.id=a.document_id WHERE e.detail_id=? ORDER BY a.id""",(d['id'],))]
            details.append(dict(d,evidence=refs))
        if details:
            links=[dict(x) for x in db.execute('SELECT f.* FROM product_relation f JOIN detail d ON d.id=f.earlier_id WHERE d.initiative_id=? ORDER BY f.earlier_id,f.later_id',(i['id'],))]
            rows.append(dict(i,details=details,links=links))
    return rows

def product_metrics(db,issuer=None,scope='AI'):
    m=store.metrics(db,issuer,scope)
    args=(scope,issuer) if issuer else (scope,)
    base=' FROM detail d JOIN initiative i ON i.id=d.initiative_id WHERE i.scope=?'+(' AND i.issuer=?' if issuer else '')
    m['followed_initiatives']=db.execute('SELECT COUNT(DISTINCT d.initiative_id)'+base+" AND EXISTS(SELECT 1 FROM product_relation r WHERE r.earlier_id=d.id AND r.relation IN ('DETAIL_FOLLOWUP','PROGRAM_PROGRESS'))",args).fetchone()[0]
    m['followed_details']=db.execute('SELECT COUNT(*)'+base+" AND EXISTS(SELECT 1 FROM product_relation r WHERE r.earlier_id=d.id AND r.relation='DETAIL_FOLLOWUP')",args).fetchone()[0]
    m['source_documents']=db.execute('SELECT COUNT(DISTINCT a.document_id)'+base.replace(' WHERE ', ' JOIN detail_evidence e ON e.detail_id=d.id JOIN anchor a ON a.id=e.anchor_id WHERE '),args).fetchone()[0]
    return m

def summary(db):
    return dict(candidates=db.execute('SELECT COUNT(*) FROM candidate_input').fetchone()[0],input_status={k:n for k,n in db.execute('SELECT input_status,COUNT(*) FROM candidate_input GROUP BY input_status')},origins={k:n for k,n in db.execute('SELECT origin,COUNT(*) FROM candidate_input GROUP BY origin')},decisions={k:n for k,n in db.execute('SELECT status,COUNT(*) FROM integration_decision GROUP BY status')},ai=product_metrics(db),digital=product_metrics(db,scope='DIGITAL'),imported_receipts=db.execute('SELECT COUNT(*) FROM input_receipt').fetchone()[0])


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1]);mode=p.add_mutually_exclusive_group(required=True);mode.add_argument('--build',action='store_true');mode.add_argument('--sync',action='store_true');mode.add_argument('--migrate-reviewed',action='store_true');a=p.parse_args();root=a.root.resolve();target=root/AREA
    if a.migrate_reviewed:
        from semantic_product_migration import migrate_reviewed
        if not target.exists():raise ValueError('Build product store first')
        with closing(open_product(target)) as db:
            print(json.dumps(migrate_reviewed(db,root),ensure_ascii=False,indent=2))
        return
    if a.sync:
        if not target.exists():raise ValueError('Build product store first')
        with closing(open_product(target)) as db:
            sync_workspace(db,root);print(json.dumps(summary(db),ensure_ascii=False,indent=2))
        return
    if target.exists():raise ValueError('Existing product store; no overwrite')
    target.parent.mkdir(parents=True,exist_ok=True)
    # Build entirely off to the side. No partial product file after failure.
    with tempfile.TemporaryDirectory(dir=target.parent) as t:
        tmp=Path(t)/'product.sqlite3'
        with closing(open_product(tmp)) as db:
            import_history(db,root);sync_workspace(db,root)
            if db.execute('PRAGMA foreign_key_check').fetchall():raise ValueError('Product input integrity failed')
            print(json.dumps(summary(db),ensure_ascii=False,indent=2))
        if target.exists():raise ValueError('Product path appeared; no overwrite')
        # Publish the complete, closed database without replacing an existing one.
        publish_new_file(tmp,target)
    print('Candidate store built; no API calls or App switch.')

if __name__=='__main__':main()
