"""Consolidate four immutable result projections in an isolated review store.
Never approves proposals, calls a model or writes the production database.
"""
from __future__ import annotations
import argparse, collections, json, os, tempfile
from pathlib import Path
from contextlib import closing
from initiative_store import open_store, import_snapshot, _anchor, _put, _row, transaction, metrics
from semantic_resolution import canonical
from semantic_pilot import sha_file
import sqlite3
import semantic_corpus as c
BOFA_SHA='91a1a96a9a2164f5790a5b1beba1bba292d540a4b27577a56c99c5f9f9c69e39'
TARGET=Path('output/semantic_review/corpus.sqlite3')
BANKS={'Wells_Fargo':(c.LATEST,c.LATEST_SHA),'US_Bancorp':(c.USB_NEXT+'.zip',c.REFINED_SHA),'Citi':(c.CITI_NEXT+'.zip',c.CITI_SHA),'Bank_of_America':(c.BOFA_NEXT+'.zip',BOFA_SHA)}
SCHEMA='''
CREATE TABLE review_run(bank TEXT PRIMARY KEY, evidence_file TEXT NOT NULL, sha256 TEXT NOT NULL, payload TEXT NOT NULL);
CREATE TABLE review_receipt(provider_response_id TEXT PRIMARY KEY, request_sha256 TEXT NOT NULL UNIQUE, evidence_file TEXT NOT NULL, request_path TEXT NOT NULL, usage TEXT NOT NULL, model TEXT);
CREATE TABLE review_fact(fact_id TEXT PRIMARY KEY REFERENCES raw_fact(id), bank TEXT REFERENCES review_run(bank), origin TEXT NOT NULL, status TEXT NOT NULL, payload TEXT NOT NULL);
CREATE TABLE review_card(bank TEXT REFERENCES review_run(bank), slot INTEGER, fact_id TEXT NOT NULL REFERENCES raw_fact(id), scope TEXT NOT NULL, identity_status TEXT NOT NULL, grouping_status TEXT NOT NULL, detail_id TEXT REFERENCES detail(id), payload TEXT NOT NULL, PRIMARY KEY(bank,slot));
CREATE TABLE review_detail(detail_id TEXT PRIMARY KEY REFERENCES detail(id), status TEXT NOT NULL);
CREATE TABLE review_link(earlier_id TEXT,later_id TEXT,status TEXT NOT NULL,PRIMARY KEY(earlier_id,later_id),FOREIGN KEY(earlier_id,later_id) REFERENCES followup(earlier_id,later_id));
'''
def check(ok,message):
    if not ok:raise ValueError(message)
def history(root,db):
    hist,wf=c.history(root,db)
    c.append_history(root,hist,root/c.EVIDENCE/c.USB_RESULT,c.USB_SHA)
    ss=[wf]
    for bank in ('US_Bancorp','Citi','Bank_of_America'):
        name,sha=BANKS[bank];s,_=c.append_history(root,hist,root/c.EVIDENCE/name,sha);ss.append(s)
    check(len(hist)==len({x['provider_response_id'] for x in hist})==len({x['request_sha256'] for x in hist}),'Duplicate paid receipt')
    return hist,ss

def load_bank(db,s):
    bank=s['bank']; name,sha=BANKS[bank];p=s['projection']
    check(s['status'] in ('PARTIAL_PROPOSALS','PROPOSALS_PROCESSED_NOT_APPROVED'),'Incomplete result')
    orig={r[0] for r in db.execute('SELECT id FROM raw_fact WHERE issuer=?',(bank,))}
    raw=[x for b in s['read_batches'] for x in b['dispositions']]
    check(len(raw)==len(orig)==s['bank_fact_count'] and {x['fact_id'] for x in raw}==orig,'Original coverage mismatch '+bank)
    cards=[x for b in s['read_batches']+s['gap_batches'] for x in b['cards']]
    identity={x['slot']:x for x in s['identity']['dispositions']};group={x['slot']:x for x in s['grouping']['dispositions']}
    check(len(identity)==len(s['identity']['dispositions']) and len(group)==len(s['grouping']['dispositions']) and set(identity)==set(group)==set(range(1,len(cards)+1)),'Card coverage mismatch')
    _put(db,'review_run',dict(bank=bank,evidence_file=name,sha256=sha,payload=canonical({k:v for k,v in s.items() if k not in ('history','attempts','projection','read_batches','gap_batches')})))
    def same_anchor(aid):
        a=_row(db,'anchor',aid);check(_row(db,'document',a['document_id'])['issuer']==bank,'Cross-bank anchor');return a
    for a in p['anchors']:
        got=_anchor(db,dict(file_sha256=a['document_id'],block_id=a['block_id'],block_sha256=a['block_sha'],locator=a['locator'],start=a['start'],end=a['end'],quote=a['quote']))
        check(got==a['id'],'Anchor ID mismatch');same_anchor(got)
    for x in raw:
        for aid in x.get('basis_anchors',[])+x.get('basis_context_anchors',[]):same_anchor(aid)
        _put(db,'review_fact',dict(fact_id=x['fact_id'],bank=bank,origin='HISTORICAL',status=x['status'],payload=canonical(x)))
    for g in s['gap_batches']:
        for x in g['supplemental_facts']:
            a=same_anchor(x['anchor_id']);f=x['payload'];fid=x['fact_id']
            check(f['fact_id']==fid and f['issuer_id']==bank and f['request_id']==x['request_id'] and f['anchor_ids']==[a['id']] and f['provenance']=='TARGETED_SOURCE_GAP_PROPOSAL','Invalid supplement')
            check((a['document_id'],a['block_id'],a['start'],a['end'])==(x['document_id'],x['block_id'],x['start'],x['end']),'Supplement source mismatch')
            check(not db.execute('SELECT 1 FROM raw_fact WHERE id=?',(fid,)).fetchone(),'Duplicate supplement')
            check(not db.execute('SELECT 1 FROM fact_anchor fa JOIN anchor a ON a.id=fa.anchor_id WHERE a.document_id=? AND a.block_id=? AND a.block_sha=? AND a.start<? AND a.end>?',(a['document_id'],a['block_id'],a['block_sha'],a['end'],a['start'])).fetchone(),'Overlapping supplement')
            bid=c.s._id('gap_batch',x['request_id']);_put(db,'batch',dict(id=bid,source='isolated targeted source gap '+x['request_id']))
            _put(db,'raw_fact',dict(id=fid,issuer=bank,payload=canonical(f),raw_identity_id=None));_put(db,'batch_fact',dict(batch_id=bid,fact_id=fid));_put(db,'fact_anchor',dict(fact_id=fid,anchor_id=a['id']))
            _put(db,'review_fact',dict(fact_id=fid,bank=bank,origin='SUPPLEMENT',status='PROPOSED',payload=canonical(x)))
    # Exact old projections, not new semantic approval.
    for x in p['decision']:
        for aid in json.loads(x['evidence']):same_anchor(aid)
        _put(db,'decision',x)
    for x in p['initiative']:
        check(x['issuer']==bank,'Cross-bank initiative');_put(db,'initiative',x)
    for t in ('feature','detail'):
        for x in p[t]:
            check(_row(db,'initiative',x['initiative_id'])['issuer']==bank,'Cross-bank detail/feature')
            if t=='detail' and x['feature_id']:check(_row(db,'feature',x['feature_id'])['initiative_id']==x['initiative_id'],'Feature scope mismatch')
            _put(db,t,x)
    for x in p['detail_evidence']:
        check(_row(db,'raw_fact',x['fact_id'])['issuer']==bank,'Cross-bank fact');same_anchor(x['anchor_id']);_put(db,'detail_evidence',x)
    pending=set(s['pending_duplicate_detail_ids']);details={x['id'] for x in p['detail']};check(pending<=details,'Unknown pending detail')
    for d in details:
        check(db.execute('SELECT 1 FROM detail_evidence WHERE detail_id=?',(d,)).fetchone(),'Missing detail evidence');_put(db,'review_detail',dict(detail_id=d,status='PENDING_DUPLICATE' if d in pending else 'UNAPPROVED_PROPOSAL'))
    for x in p['followup']:
        check(x['earlier_id'] in details and x['later_id'] in details,'Cross-bank link');check(_row(db,'detail',x['earlier_id'])['initiative_id']==_row(db,'detail',x['later_id'])['initiative_id'],'Cross-initiative link')
        _put(db,'followup',x);_put(db,'review_link',dict(earlier_id=x['earlier_id'],later_id=x['later_id'],status='PENDING_ENDPOINT' if pending & {x['earlier_id'],x['later_id']} else 'UNAPPROVED_PROPOSAL'))
    for n,x in enumerate(cards,1):
        g=group[n];i=identity[n];d=g.get('detail_id')
        check(_row(db,'raw_fact',x['fact_id'])['issuer']==bank and x['issuer']==bank,'Cross-bank card')
        for aid in x['claim']+x['scope_support']+x['context']:same_anchor(aid)
        check(d is None or d in details,'Unknown card detail')
        _put(db,'review_card',dict(bank=bank,slot=n,fact_id=x['fact_id'],scope=x['scope'],identity_status=i['status'],grouping_status=g['status'],detail_id=d,payload=canonical(dict(card=x,identity=i,grouping=g))))
    for scope in ('AI','DIGITAL'):check(metrics(db,issuer=bank,scope=scope)==s['metrics_provisional'][scope],'Recomputed metrics differ '+bank)
    return dict(bank=bank,original=dict(collections.Counter(x['status'] for x in raw)),supplements=sum(len(x['supplemental_facts']) for x in s['gap_batches']),cards=len(cards),anchors=len(p['anchors']),pending=len(pending),metrics_provisional=s['metrics_provisional'],metrics_excluding_pending_duplicates=c.p.filtered_metrics(s),identity=dict(collections.Counter(x['status'] for x in identity.values())),grouping=dict(collections.Counter(x['status'] for x in group.values())),attempts=len(s['attempts']))

def build(root,dest):
    root=Path(root).resolve();dest=Path(dest).resolve();check(dest==root/TARGET,'Must use isolated review path');check(not dest.exists(),'Existing review store; no overwrite');dest.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as td:
        tmp=Path(td)/'corpus.sqlite3'
        with closing(open_store(tmp)) as db:
            imp=import_snapshot(db,root);hist,ss=history(root,db);db.executescript(SCHEMA)
            with transaction(db):
                rows=[load_bank(db,s) for s in ss]
                for h in hist:_put(db,'review_receipt',dict(provider_response_id=h['provider_response_id'],request_sha256=h['request_sha256'],evidence_file=h['file'],request_path=h['request'],usage=canonical(h['usage']),model=h['reported_model']))
                check(db.execute("SELECT COUNT(*) FROM review_fact WHERE origin='HISTORICAL'").fetchone()[0]==imp['facts'],'Incomplete original coverage')
            check(not db.execute('PRAGMA foreign_key_check').fetchall(),'Foreign key error');check(db.execute('PRAGMA integrity_check').fetchone()[0]=='ok','Integrity error')
            out=dict(status='UNAPPROVED_REVIEW_STORE',source_batch=imp['batch_id'],original_facts=imp['facts'],documents=imp['sources'],original_anchors=imp['anchors_replayed'],receipt_count=len(hist),source_anchor_rows=sum(x['anchors'] for x in rows),bank_results=rows,proposal_metrics={scope:metrics(db,scope=scope) for scope in ('AI','DIGITAL')},supplement_count=sum(x['supplements'] for x in rows),pending_duplicate_details=sum(x['pending'] for x in rows),model_calls_new=0,limitations=['Receipt/source integrity, not full semantic replay or approval.','All proposals and links are unapproved.','Targeted gap coverage, not complete recall.'])
        os.replace(tmp,dest)
    return out

def manifest(root,dest,summary):
    with closing(sqlite3.connect(dest.as_uri()+'?mode=ro',uri=True)) as db:
        names=[r[0] for r in db.execute('SELECT DISTINCT evidence_file FROM review_receipt ORDER BY evidence_file')]
    summary=dict(summary,database_sha256=sha_file(dest),evidence_files={name:sha_file(root/c.EVIDENCE/name) for name in names})
    return summary

def verify_installed(root):
    root=Path(root).resolve();dest=root/TARGET;summary=json.loads(dest.with_suffix('.json').read_text(encoding='utf-8'))
    check(summary['status']=='UNAPPROVED_REVIEW_STORE' and sha_file(dest)==summary['database_sha256'],'Review DB hash differs')
    from initiative_store import SOURCE
    check(sha_file(root/SOURCE)==summary['source_batch'],'Original candidate snapshot differs')
    with closing(sqlite3.connect(dest.as_uri()+'?mode=ro',uri=True)) as db:
        check(db.execute('PRAGMA integrity_check').fetchone()[0]=='ok' and not db.execute('PRAGMA foreign_key_check').fetchall(),'Review DB integrity failed')
        names={r[0] for r in db.execute('SELECT DISTINCT evidence_file FROM review_receipt')}
        check(names==set(summary['evidence_files']),'Evidence manifest mismatch')
        check(db.execute('SELECT COUNT(*) FROM review_receipt').fetchone()[0]==summary['receipt_count'],'Receipt count differs')
        check(db.execute("SELECT COUNT(*) FROM review_fact WHERE origin='HISTORICAL'").fetchone()[0]==summary['original_facts'],'Candidate count differs')
        check(db.execute('SELECT COUNT(*) FROM review_run').fetchone()[0]==len(BANKS),'Bank count differs')
        for name in names:
            check(Path(name).name==name and sha_file(root/c.EVIDENCE/name)==summary['evidence_files'][name],'Evidence file missing or changed: '+name)
        for path,h in db.execute('SELECT path,id FROM document'):
            p=root/Path(path);check(p.resolve().is_relative_to(root/'data') and p.is_file() and sha_file(p)==h,'Original source missing or changed: '+path)
    return summary

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1]);mode=p.add_mutually_exclusive_group(required=True);mode.add_argument('--build',action='store_true');mode.add_argument('--verify-installed',action='store_true');p.add_argument('--archive-reviewed',action='store_true');a=p.parse_args();root=a.root.resolve();dest=root/TARGET
    if a.build:
        summary=manifest(root,dest,build(root,dest));dest.with_suffix('.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    summary=verify_installed(root)
    print('UNAPPROVED_REVIEW_STORE verified:',summary['documents'],'documents,',summary['original_facts'],'original facts,',summary['receipt_count'],'paid receipts. No API calls.',flush=True)
    if a.archive_reviewed:
        c.p.old.archive_retired(root,include_source=True,additional=summary['evidence_files'])
    print('Review store preserved; production database unchanged.',flush=True)
if __name__=='__main__':main()
