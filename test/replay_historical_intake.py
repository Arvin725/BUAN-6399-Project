"""Replay real receipts, prior source review, then explicit historical intake."""
from pathlib import Path
import argparse,json
from replay_teammate_quality_binding import run
import semantic_product_store as p
from semantic_product_tracking_audit import apply_source_review
from historical_source_review import apply

if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('failed',type=Path);a.add_argument('first',type=Path);a.add_argument('--baseline',type=Path,required=True);a.add_argument('--local',type=Path,required=True);x=a.parse_args()
    docs=Path(__file__).resolve().parents[1]/'docs';packet=json.loads((docs/'HISTORICAL_SOURCE_REVIEW_BATCH_20261127.json').read_text(encoding='utf-8'));cross=json.loads((docs/'CROSS_DOCUMENT_SOURCE_REVIEW_20261127.json').read_text(encoding='utf-8'));local=json.loads(x.local.read_text(encoding='utf-8'))
    def check(db,root,h):
        with p.store.transaction(db):apply_source_review(db,x.baseline,cross,reviewer='Developer explicit source review 2026-11-27')
        raw=[tuple(r) for r in db.execute('SELECT request_id,wire,receipt FROM semantic_proposal ORDER BY request_id')];old=p.product_metrics(db)
        assert old['initiatives']==local['metrics']['programs'] and old['details']==local['metrics']['details']
        result=apply(db,x.baseline,packet);assert result['after']==dict(old,initiatives=8,details=48);assert result['added']==4
        assert apply(db,x.baseline,packet)['added']==0
        assert raw==[tuple(r) for r in db.execute('SELECT request_id,wire,receipt FROM semantic_proposal ORDER BY request_id')]
        assert db.execute('SELECT COUNT(*) FROM product_relation').fetchone()[0]==22
        from product_release_audit import research_crosswalk
        research=research_crosswalk(db,x.baseline)
        assert research['exact_accepted_matches']==4 and research['prior_formal_rows']==0
        print('Historical research crosswalk: accepted product source matches',research['exact_accepted_matches'],'formal rows',research['prior_formal_rows'])
        print('HISTORICAL INTAKE REAL REPLAY PASS',result['before'],result['after'],'22 links; seven real receipts unchanged; four approved historical details, explicit developer source review')
    run(x.failed,x.first,x.baseline/p.AREA,after_check=check)
