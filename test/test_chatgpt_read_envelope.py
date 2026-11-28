"""Offline native journal regression: malformed receipt must not become a completed READ."""
import json
from contextlib import closing
import pytest
import semantic_product_reader as reader
import semantic_product_store as p
import semantic_product_decisions as d
from test_candidate_queue_guard import fixture

@pytest.mark.parametrize('variant', ['extra_nonobject','extra_noninteger','extra_field','null_blocks'])
def test_malformed_read_envelope_stops_before_grouping(tmp_path, variant):
    original=tmp_path/'original.html'
    original.write_text('<p>The bank introduced an AI assistant.</p>',encoding='utf-8')
    with closing(p.open_product(':memory:')) as db:
        h=reader.register(db,tmp_path,original,'Citi','fixture',quality_pilot=True)
        q,=reader._plan(db,h)
        sent=[]
        def send(wire):
            sent.append(wire)
            receipt=fixture(wire)
            result=json.loads(receipt['raw'])
            if variant=='extra_nonobject':result['blocks'].append('unbound claim')
            elif variant=='extra_noninteger':result['blocks'].append({'slot':'1'})
            elif variant=='extra_field':result['unbound_claim']='unbound claim'
            else:result['blocks']=None
            receipt['raw']=json.dumps(result)
            return receipt
        reader.advance(db,tmp_path,h,'fixture-run',3,send=send)
        row=d._get(db,q['request_id'])
        assert row['status'] in ('VALIDATION_FAILED','READ_WITH_ISSUES')
        assert not reader.status(db,h)['reading_complete']
        assert len(sent)==1
        assert row['receipt'] is not None
        assert p.product_metrics(db)['details']==0
        assert not db.execute('PRAGMA foreign_key_check').fetchall()
