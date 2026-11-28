"""Engineering fixture: quality withholds must not create product facts."""
import hashlib,json,tempfile,unittest
from pathlib import Path
from contextlib import closing
from unittest.mock import patch
import semantic_product_store as p
import semantic_product_reader as reader
import semantic_product_decisions as d
import semantic_product_quality as quality
from semantic_product_continuation import apply_verified_review
from test_candidate_queue_guard import fixture
from candidate_queue_guard import candidate_state

class DeferredQuality(unittest.TestCase):
    def test_quality_withhold_native_and_remaining_queue(self):
        def send(wire):
            env=fixture(wire,new_details=True)
            data=json.loads(wire['input'])
            if 'targets' in data:
                raw=json.loads(env['raw'])
                for v in raw['verdicts']:
                    v['status']='WITHHOLD' if v['target'].startswith('group:') else 'CONFIRM_HOLD'
                env['raw']=json.dumps(raw)
            return env
        with tempfile.TemporaryDirectory() as tmp,closing(p.open_product(':memory:')) as db:
            root=Path(tmp);source=root/'synthetic.html';source.write_text(''.join(f'<p>The bank introduced an AI assistant for process number {i}.</p>' for i in range(6)),encoding='utf-8')
            h=reader.register(db,root,source,'Citi','gpt-6-luna',quality_pilot=True);run='fixture-run';n=len(reader._plan(db,h))
            reader.advance(db,root,h,run,n+2,send=send,stop_at=n)
            ids={x for group in d.plan_document(db,h) for x in group};self.assertEqual(len(ids),6)
            q=d.next_quality_group(db,h);g=d.submit(db,run,q,send=send);self.assertEqual(g['status'],'PENDING_REVIEW')
            k=quality.prepare(db,q['request_id']);qr=d.submit(db,run,k,send=send);self.assertEqual(qr['status'],'QUALITY_PENDING_REVIEW')
            active=set(q['fact_ids']);spec=dict(all_ids=ids,previously_applied=[],reviewing=active)
            self.assertEqual(candidate_state(db,h,q['request_id'],**spec)['plannable'],2)
            original=d._response
            def origin(row):
                req,raw,o=original(row);return req,raw,'PROVIDER' if req['stage'] in ('EVENT_GROUP','EVENT_QUALITY') else o
            with patch.object(d,'_response',side_effect=origin):
                out=apply_verified_review(db,h,run,k['request_id'],hashlib.sha256(qr['receipt'].encode()).hexdigest(),'SYNTHETIC QUALITY HOLD TEST')
            self.assertEqual([x['action'] for x in out],['DEFER']*4)
            self.assertEqual(candidate_state(db,h,q['request_id'],applied=True,**spec),dict(total=6,resolved=4,unresolved=2,in_review=0,plannable=2))
            self.assertEqual(p.product_metrics(db)['details'],0)
            self.assertEqual(set(r[0] for r in db.execute('SELECT status FROM integration_decision')),{'PENDING'})
            self.assertEqual(d._get(db,k['request_id'])['receipt'],qr['receipt'])
            self.assertEqual(d._get(db,q['request_id'])['receipt'],g['receipt'])
            self.assertFalse(db.in_transaction);self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())
