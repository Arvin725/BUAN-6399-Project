from pathlib import Path
from contextlib import closing
import copy,json,os,sqlite3
import pytest
import semantic_product_store as p
from historical_source_review import apply

ROOT=Path(__file__).resolve().parents[1]

@pytest.mark.skipif('BANKAI_REVIEW_BASELINE' not in os.environ,reason='Original baseline required')
def test_actual_sources_atomic_and_repeat():
    base=Path(os.environ['BANKAI_REVIEW_BASELINE']);packet=json.loads((ROOT/'docs/HISTORICAL_SOURCE_REVIEW_BATCH_20261127.json').read_text(encoding='utf-8'))
    with closing(p.open_product(':memory:')) as db,closing(sqlite3.connect((base/p.AREA).as_uri()+'?mode=ro',uri=True)) as src:
        src.backup(db);before=p.product_metrics(db);raw=db.execute('SELECT COUNT(*) FROM raw_fact').fetchone()[0]
        bad=copy.deepcopy(packet);bad['groups'][1]['context']+='Not in source'
        with pytest.raises(ValueError,match='quote not uniquely'):apply(db,base,bad)
        assert p.product_metrics(db)==before
        result=apply(db,base,packet);assert result['added']==4
        assert result['after']==dict(before,initiatives=before['initiatives']+1,details=before['details']+4)
        assert apply(db,base,packet)['added']==0 and p.product_metrics(db)==result['after']
        assert db.execute('SELECT COUNT(*) FROM raw_fact').fetchone()[0]==raw
        assert not db.execute('PRAGMA foreign_key_check').fetchall()
        bad=copy.deepcopy(packet);bad['groups'][0]['items'][0]['detail']['statement']='Different decision'
        with pytest.raises(ValueError,match='review differs'):apply(db,base,bad)
