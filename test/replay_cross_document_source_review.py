"""Replay the seven real Teammate receipts then apply the bounded cross-document review."""
import argparse,json
from pathlib import Path
from replay_teammate_quality_binding import run
from semantic_product_tracking_audit import apply_source_review
import semantic_product_store as p


def verify(failed,first,baseline):
    packet=json.loads((Path(__file__).resolve().parents[1]/'docs/CROSS_DOCUMENT_SOURCE_REVIEW_20261127.json').read_text(encoding='utf-8'))
    def check(db,root,h):
        journal=[tuple(r) for r in db.execute('SELECT request_id,wire,receipt FROM semantic_proposal ORDER BY request_id')]
        grants=[tuple(r) for r in db.execute('SELECT * FROM product_continuation_grant')]
        assert len(journal)==7
        assert p.product_metrics(db)['details']==44
        db.execute('BEGIN IMMEDIATE')
        try:
            res=apply_source_review(db,baseline,packet,reviewer='Developer explicit source review 2026-11-27')
            assert res['metadata_added']==7 and res['relations_added']==1
            assert res['before']==res['after']
            assert db.execute('SELECT COUNT(*) FROM product_relation').fetchone()[0]==22
            assert db.execute('SELECT COUNT(*) FROM detail WHERE event_start IS NULL AND measurement_start IS NULL AND observation_start IS NULL').fetchone()[0]==37
            assert journal==[tuple(r) for r in db.execute('SELECT request_id,wire,receipt FROM semantic_proposal ORDER BY request_id')]
            assert grants==[tuple(r) for r in db.execute('SELECT * FROM product_continuation_grant')]
            assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
            db.commit()
        except BaseException:db.rollback();raise
        print('CROSS DOCUMENT REAL REPLAY PASS',res,'unchanged 7 model receipts and continuation grant; no provider calls')
    run(failed,first,baseline/p.AREA,after_check=check)

if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('failed',type=Path);a.add_argument('first',type=Path);a.add_argument('--baseline',type=Path,required=True);x=a.parse_args();verify(x.failed,x.first,x.baseline)
