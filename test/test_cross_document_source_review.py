"""Actual-source tests use the original baseline and explicitly reviewed packet.
Run with BANKAI_REVIEW_BASELINE pointing to isolated original project root.
"""
import copy,json,os,sqlite3,shutil
from pathlib import Path
import pytest
import semantic_product_store as p
from semantic_product_tracking_audit import apply_source_review

@pytest.fixture
def actual(tmp_path):
    root=Path(os.environ['BANKAI_REVIEW_BASELINE']) if 'BANKAI_REVIEW_BASELINE' in os.environ else None
    if root is None:pytest.skip('Actual historical baseline required')
    packet=json.loads((Path(__file__).resolve().parents[1]/'docs/CROSS_DOCUMENT_SOURCE_REVIEW_20261127.json').read_text(encoding='utf-8'))
    path=tmp_path/'product.sqlite3';shutil.copyfile(root/p.AREA,path)
    db=p.open_product(path)
    yield root,packet,db
    db.close()

def apply(actual,packet=None):
    root,x,db=actual;db.execute('BEGIN IMMEDIATE')
    try:
        result=apply_source_review(db,root,packet or x,reviewer='Developer explicit source review 2026-11-27');db.commit();return result
    except BaseException:db.rollback();raise

def test_actual_source_review_and_idempotency(actual):
    root,x,db=actual
    before=[tuple(r) for r in db.execute('SELECT * FROM reviewed_relation ORDER BY earlier_id,later_id')]
    raw=[tuple(r) for r in db.execute('SELECT id,issuer,payload FROM raw_fact ORDER BY id')]
    first=apply(actual);assert first['metadata_added']==7 and first['relations_added']==1 and first['source_hashes_verified']==5
    assert first['before']==first['after']
    assert [tuple(r) for r in db.execute('SELECT * FROM reviewed_relation ORDER BY earlier_id,later_id')]==before
    assert [tuple(r) for r in db.execute('SELECT id,issuer,payload FROM raw_fact ORDER BY id')]==raw
    assert db.execute('SELECT COUNT(*) FROM product_relation').fetchone()[0]==len(before)+1
    assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
    again=apply(actual);assert again['metadata_added']==again['relations_added']==0

def test_atomic_rollback_and_bad_field(actual):
    root,x,db=actual;changed=copy.deepcopy(x);changed['links'][0]['time_basis']='INVALID'
    with pytest.raises(ValueError):apply(actual,changed)
    assert db.execute('SELECT COUNT(*) FROM followup').fetchone()[0]==0
    assert db.execute('SELECT COUNT(*) FROM detail WHERE event_start IS NOT NULL OR measurement_start IS NOT NULL').fetchone()[0]==0
    changed=copy.deepcopy(x);changed['enrichments'][0]['set']['statement']='invented'
    with pytest.raises(ValueError,match='Invalid reviewed fields'):apply(actual,changed)

def test_source_binding_and_existing_field(actual):
    root,x,db=actual;changed=copy.deepcopy(x)
    changed['endpoints'][changed['enrichments'][0]['detail_id']]['evidence'][0]['quote']='fake'
    with pytest.raises(ValueError,match='Endpoint changed'):apply(actual,changed)
    apply(actual);changed=copy.deepcopy(x);changed['enrichments'][0]['set']['event_start']='2023-04-02'
    with pytest.raises(ValueError):apply(actual,changed)
