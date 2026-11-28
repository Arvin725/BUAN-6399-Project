"""Real-source rehearsal with explicitly reviewed claims; no provider dispatch."""
import copy,json,sqlite3,hashlib,os
from pathlib import Path
from contextlib import closing
import pytest
import historical_source_review as hist
import semantic_product_store as p
import semantic_intake as intake
from semantic_resolution import digest

@pytest.fixture
def cases(tmp_path):
    # General engineering fixture, independent of Wells Fargo names/metrics.
    original=tmp_path/'original.txt'
    text='The bank introduced an AI assistant. It served 300 customers.'
    original.write_text(text,encoding='utf-8')
    sha=hashlib.sha256(original.read_bytes()).hexdigest()
    with closing(p.open_product(':memory:')) as db:
        p.store._put(db,'document',dict(id=sha,issuer='Citi',path=original.name))
        p.store._put(db,'source_block',dict(document_id=sha,block_id='b1',block_sha=hashlib.sha256(text.encode()).hexdigest(),ordinal=0,page=None,kind='paragraph',parent_id=None,bbox=None,locator='paragraph 1',text=text))
        db.commit()
        q,=intake.gap_requests(db,'Citi',extra_blocks=[(sha,'b1')],only_extra=True)
        def claim(quote,kind,value=None):
            d=dict.fromkeys(('event_when','measurement_start','measurement_end','observation_when','measurement_basis','cumulative_since','period_grain','population','metric','metric_definition','unit','value'))
            d.update(kind=kind,modality='OBSERVED',statement=quote,value=value)
            if value is not None:d.update(metric='customers served',unit='customers')
            return dict(scope='AI',initiative='Example assistant',feature=None,reason='Synthetic test only',claim_quote=quote,scope_quotes=['AI assistant'],detail=d)
        a=dict(blocks=[dict(slot=1,claims=[claim('The bank introduced an AI assistant.','CAPABILITY'),claim('It served 300 customers.','ADOPTION','300')])])
        yield db,tmp_path,q,a,original

def test_candidate_registration_and_repeat(cases):
    db,root,q,a,_=cases;before=p.product_metrics(db);journal=list(db.execute('SELECT * FROM semantic_proposal'))
    result=hist.register_gap_review(db,root,q,a,reviewer='TEST');assert result['added']==2
    ids=result['fact_ids'];assert set(ids)<=set(p.pending_facts(db,'Citi'))
    batch=p.prepare_local_review_batch(db,ids)
    assert len(batch['packets'])==2 and all(x['prior_reading']['observations'] for x in batch['packets'])
    assert p.product_metrics(db)==before
    saved=list(db.iterdump());assert hist.register_gap_review(db,root,q,a,reviewer='TEST')['added']==0
    assert list(db.iterdump())==saved
    assert journal==list(db.execute('SELECT * FROM semantic_proposal'))
    assert db.execute('PRAGMA quick_check').fetchone()[0]=='ok' and not db.execute('PRAGMA foreign_key_check').fetchall()

@pytest.mark.parametrize('variant',['bad_second_quote','bad_value','duplicate_slot','modified_request','changed_original','cross_bank'])
def test_atomic_rejection(cases,variant):
    db,root,q,a,original=cases;q=copy.deepcopy(q);a=copy.deepcopy(a)
    if variant=='bad_second_quote':a['blocks'][0]['claims'][1]['claim_quote']='It served 999 customers.'
    elif variant=='bad_value':a['blocks'][0]['claims'][1]['detail']['value']='999'
    elif variant=='duplicate_slot':a['blocks'].append(copy.deepcopy(a['blocks'][0]))
    elif variant=='modified_request':q['instructions']+=' tampered'
    elif variant=='changed_original':original.write_text('Changed original',encoding='utf-8')
    else:
        q['issuer']='Wells_Fargo';q['request_id']=digest({k:v for k,v in q.items() if k!='request_id'})
    before=list(db.iterdump())
    with pytest.raises(ValueError):hist.register_gap_review(db,root,q,a,reviewer='TEST')
    assert list(db.iterdump())==before

def test_stale_coverage_and_changed_review(cases):
    db,root,q,a,_=cases;hist.register_gap_review(db,root,q,a,reviewer='TEST')
    before=list(db.iterdump());b=copy.deepcopy(a);b['blocks'][0]['claims'][0]['reason']='Changed review'
    with pytest.raises(ValueError,match='Existing gap review differs'):hist.register_gap_review(db,root,q,b,reviewer='TEST')
    assert list(db.iterdump())==before
    fresh,=intake.gap_requests(db,'Citi',extra_blocks=[(q['binding']['blocks']['1']['document_id'],'b1')],only_extra=True)
    with pytest.raises(ValueError):hist.register_gap_review(db,root,fresh,a,reviewer='TEST')
    assert list(db.iterdump())==before
