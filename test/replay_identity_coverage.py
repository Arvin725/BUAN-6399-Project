"""Offline integration test called after exact eight-receipt reconstruction."""
import copy,json,zipfile
from contextlib import closing
import pytest
import semantic_product_store as p
import semantic_product_reader as r
import semantic_product_decisions as d
import semantic_product_supplement as s
from semantic_group_plan import V2,journal_request
from test_semantic_product_reader import provider
from test_event_group_identity_contract import fixture

def check_revision(db,work,h,journal,auth):
    baseline=p.product_metrics(db);original=r._plan(db,h);dispositions=list(db.execute('SELECT * FROM product_read_disposition'))
    raw_snapshot=[(x['request_id'],x['receipt'],x['wire']) for x in journal]
    rid=journal[-1]['request_id'];prev=journal[-2]['request_id']
    revision=d.release_identity_revision(db,rid,h,prev);assert revision['stop_at']==10
    assert d.release_identity_revision(db,rid,h,prev)==revision
    assert db.execute('SELECT COUNT(*) FROM semantic_proposal').fetchone()[0]==8
    q=json.loads(db.execute('SELECT request FROM product_supplement_packet WHERE request_id=?',(revision['coverage_request'],)).fetchone()[0]);s.verify_packet(db,q)
    slots=q['payload']['blocks'];assert len(slots)==2 and 'a third of the\ntime to qualify' in slots[0]['text'] and 'faster releases' in slots[1]['text']
    assert {x['page'] for x in q['binding']['slot_parts'][0]}=={4,5}
    assert q['binding']['segments'][0]['start']>=253
    print('Coverage slots:',[(x['slot'],len(x['text'])) for x in slots],flush=True)
    detail=dict(kind='OPERATIONAL_VALUE',modality='PROSPECTIVE',statement='Estimated qualification time for compliant specs is one third of usual time; risk is lower.',**{k:None for k in ('event_when','measurement_start','measurement_end','observation_when','measurement_basis','cumulative_since','period_grain','population','metric','metric_definition','unit','value')})
    # Source-based engineering fixture; NOT provider output.
    raw=dict(blocks=[dict(slot=1,disposition='KEEP',basis=slots[0]['text'],reason='Engineering fixture: estimate, not measured result.',claims=[dict(scope='UNVERIFIED',initiative='Design Assistant',feature=None,reason='Engineering fixture, later identity review required.',claim_quote=slots[0]['text'],scope_quotes=['For engineers,'],detail=detail)]),dict(slot=2,disposition='EXCLUDE',basis=slots[1]['text'],reason='Engineering fixture: generic expected client benefit.',claims=[])])
    with closing(p.open_product(':memory:')) as scratch:
        db.backup(scratch);bad=copy.deepcopy(raw);bad['blocks'].pop()
        failed=d.submit(scratch,auth['id'],q,send=lambda w:provider(w,bad))
        assert failed['status']=='VALIDATION_FAILED' and failed['error']=='Unexpected supplemental slots',failed['error']
        assert not scratch.execute('SELECT 1 FROM product_supplement_result WHERE request_id=?',(q['request_id'],)).fetchone()
        assert p.product_metrics(scratch)==baseline
    calls=[]
    def send_read(w):
        assert w==d.wire_for(q,auth['model']);calls.append('read');return provider(w,raw)
    state=r.advance(db,work,h,auth['id'],auth['cap'],send=send_read,stop_at=9);assert state['attempts_used']==9 and state['status']=='SUPPLEMENT_SAVED_NOT_APPROVED',state
    assert calls==['read'];result=json.loads(db.execute('SELECT payload FROM product_supplement_result WHERE request_id=?',(q['request_id'],)).fetchone()[0]);assert len(result['dispositions'])==2 and len(result['children'])==1
    child=result['children'][0];anchors=[dict(x) for x in db.execute('SELECT a.* FROM anchor a JOIN fact_anchor f ON f.anchor_id=a.id WHERE f.fact_id=?',(child,))];assert {x['block_id'] for x in anchors}==set(q['binding']['original_blocks'])
    assert any('a third of the' in x['quote'] for x in anchors) and any('time to qualify' in x['quote'] for x in anchors)
    assert r._plan(db,h)==original and list(db.execute('SELECT * FROM product_read_disposition'))==dispositions
    assert p.product_metrics(db)==baseline
    def no_call(w):raise AssertionError('Unexpected dispatch')
    assert r.advance(db,work,h,auth['id'],auth['cap'],send=no_call,stop_at=9)['status']=='PAUSED_PILOT_LIMIT'
    j=journal[-1];old=json.loads(j['request']);model=json.loads(json.loads(j['receipt'])['provider']['raw']);batch,req,plan=fixture((j,old,model));next_q=journal_request(p.prepare_batch(db,d.plan_document(db,h)[0]),V2);assert next_q['batch']==batch
    def send_group(w):
        assert w==d.wire_for(next_q,auth['model']);calls.append('group');return provider(w,plan)
    state=r.advance(db,work,h,auth['id'],auth['cap'],send=send_group);assert state['attempts_used']==10 and calls==['read','group'],state
    saved=d._get(db,next_q['request_id']);assert saved['status']=='PENDING_REVIEW',saved['error']
    assert p.product_metrics(db)==baseline and db.execute('SELECT COUNT(*) FROM product_group_derivative WHERE request_id=?',(next_q['request_id'],)).fetchone()[0]==1
    assert r.advance(db,work,h,auth['id'],auth['cap'],send=no_call)['attempts_used']==10
    with closing(p.open_product(':memory:')) as scratch:
        db.backup(scratch);d.approve(scratch,next_q['request_id'],reviewer='ENGINEERING_FIXTURE_ONLY');assert p.product_metrics(scratch)['details']==baseline['details']+2
        state=r.advance(scratch,work,h,auth['id'],auth['cap'],send=no_call);assert state['status']=='PAUSED_PILOT_LIMIT' and state['attempts_used']==10,state
        next_batch=journal_request(p.prepare_batch(scratch,d.plan_document(scratch,h)[0]),V2)
        with pytest.raises(ValueError,match='Durable diagnostic stop limit'):d.submit(scratch,auth['id'],next_batch,send=no_call)
        with pytest.raises(ValueError,match='bound to original run'):r.advance(scratch,work,h,'new-run',1,send=no_call)
        d.start_run(scratch,'alternate',auth['model'],1)
        with pytest.raises(ValueError,match='requires original diagnostic group run'):d.submit(scratch,'alternate',next_batch['batch'],send=no_call)
    assert raw_snapshot==[(x['request_id'],x['receipt'],x['wire']) for x in db.execute('SELECT * FROM semantic_proposal ORDER BY rowid LIMIT 8')]
    assert db.execute('PRAGMA foreign_key_check').fetchall()==[]
    target=work/'coverage_export.zip';r.export(db,work,h,target)
    with zipfile.ZipFile(target) as z:
        assert z.testzip() is None and len(json.loads(z.read('journal.json')))==10 and len(json.loads(z.read('identity_revision.json')))==1
    print('PASS coverage mapping, slot omission rejection, group2 journal, durable cap, export; two ENGINEERING_FIXTURE calls only; no provider dispatch.',flush=True)
