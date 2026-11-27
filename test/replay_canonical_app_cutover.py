"""Seven actual receipts plus reviewed cross-document transaction, then new app data reads."""
import argparse,json,sqlite3,shutil
from pathlib import Path
from contextlib import closing
from replay_teammate_quality_binding import run
import semantic_product_store as p
from semantic_product_tracking_audit import apply_source_review
from product_release_audit import audit
from semantic_product_preview import registry_project


def verify(failed,first,base,local):
    packet=json.loads((Path(__file__).resolve().parents[1]/'docs/CROSS_DOCUMENT_SOURCE_REVIEW_20261127.json').read_text(encoding='utf-8'))
    expected=json.loads(local.read_text(encoding='utf-8'))
    def check(db,root,h):
        raw=[tuple(r) for r in db.execute('SELECT request_id,wire,receipt FROM semantic_proposal ORDER BY request_id')]
        with p.store.transaction(db):
            result=apply_source_review(db,base,packet,reviewer='Developer explicit source review 2026-11-27')
        assert result['metadata_added']==7 and result['relations_added']==1
        target=root/p.AREA;target.parent.mkdir(parents=True,exist_ok=True)
        with closing(sqlite3.connect(target)) as out:db.backup(out)
        # Only read original study inputs, never mutate baseline.
        shutil.copytree(base/'docs/corpus_review_evidence',root/'docs/corpus_review_evidence')
        v=audit(root);assert v['relations']==22 and v['provider_receipts']==7
        assert v['metrics']==dict(expected['registry_preview']['ALL'],analyzed=28)
        for bank,stat in v['by_bank'].items():
            assert stat==dict(expected['registry_preview'][bank],analyzed=expected['registry_preview'][bank]['analyzed']-(bank=='US_Bancorp'))
        catalog=registry_project(root)['catalog'];row=next(r for r in catalog if r['document']==h)
        assert row['reading']['reading_complete'] and row['accepted_details']==5 and row['pending']
        assert v['research']['exact_candidate_matches']==74 and v['research']['exact_accepted_matches']==2
        assert raw==[tuple(r) for r in db.execute('SELECT request_id,wire,receipt FROM semantic_proposal ORDER BY request_id')]
        print('CANONICAL CUTOVER REAL REPLAY PASS',v['metrics'],'relations',v['relations'],'common jobs',v['common_read_jobs'],'research',v['research']['exact_candidate_matches'],'unchanged seven receipts')
    run(failed,first,base/p.AREA,after_check=check)

if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('failed',type=Path);a.add_argument('first',type=Path);a.add_argument('--baseline',type=Path,required=True);a.add_argument('--local',type=Path,required=True);x=a.parse_args();verify(x.failed,x.first,x.baseline,x.local)
