"""Engineering tests of the existing continuation path after reviewed multi-run recovery.
The explicitly mocked origin and source flags are test-only; no provider receipt
is fabricated, no API is called, and no real product approval is implied.
"""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import hashlib,json
import semantic_app_run as app
import semantic_product_reader as reader
import semantic_product_store as p
import semantic_product_decisions as d
import semantic_product_quality as quality
from semantic_resolution import canonical


def fixture(wire):
    data=json.loads(wire['input'])
    if 'blocks' in data:
        blocks=[]
        for b in data['blocks']:
            text=b['text'];claims=[]
            if 'AI assistant' in text:
                detail=dict(kind='CAPABILITY',modality='OBSERVED',statement=text,**{k:None for k in ('event_when','measurement_start','measurement_end','observation_when','measurement_basis','cumulative_since','period_grain','population','metric','metric_definition','unit','value')})
                claims=[dict(scope='AI',initiative='Example assistant',feature=None,reason='Synthetic test',claim_quote=text,scope_quotes=['AI assistant'],detail=detail)]
            blocks.append(dict(slot=b['slot'],disposition='KEEP' if claims else 'EXCLUDE',basis=text,reason='Synthetic test',claims=claims))
        result=dict(blocks=blocks)
    elif 'targets' in data:
        result=dict(request_id=data['request_id'],verdicts=[dict(target=t['target'],status='CONFIRM_HOLD',reason='Synthetic test',anchors=list(dict.fromkeys(a for m in t['members'] for a in m['anchors']))) for t in data['targets']])
    else:
        held=[]
        for packet in data['packets']:
            ref=next(x for x in packet['refs'].values() if data['refs'][x]['type']=='anchor')
            held.append(dict(member=dict(fact=packet['alias'],reason='Synthetic test',support=[dict(ref=ref,quote=None)],classification_correction=None),status='DEFER'))
        result=dict(request_id=data['request_id'],initiatives=[],new_groups=[],existing_groups=[],held=held)
    return dict(status='completed',provider_response_id='fixture_'+hashlib.sha256(canonical(wire).encode()).hexdigest(),reported_model='fixture',raw=json.dumps(result),usage=dict(input_tokens=0,output_tokens=0,total_tokens=0))


class ReviewedResumeTests(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name)
        self.path=self.root/p.AREA;self.path.parent.mkdir(parents=True)
        source=self.root/'synthetic.html';source.write_text(''.join(f'<p>The bank introduced an AI assistant for process number {i}.</p>' for i in range(6)),encoding='utf-8')
        self.calls=[]
        def send(wire):self.calls.append(wire);return fixture(wire)
        self.send=send
        with closing(p.open_product(self.path)) as db:
            self.h=reader.register(db,self.root,source,'Citi','gpt-6-luna',quality_pilot=True)
            self.old='app-common-'+self.h;self.recovered='recovered-test-run';self.n=len(reader._plan(db,self.h))
            reader.advance(db,self.root,self.h,self.old,self.n+2,send=self.send,stop_at=self.n)
            self.assertEqual(sum(map(len,d.plan_document(db,self.h))),6)
            d.start_run(db,self.recovered,'gpt-6-luna',2)
            with p.store.transaction(db):p.store._put(db,'product_document_run',dict(run_id=self.recovered,document_id=self.h))
            q=d.next_quality_group(db,self.h);self.assertEqual(d.submit(db,self.recovered,q,send=self.send)['status'],'PENDING_REVIEW')
            k=quality.prepare(db,q['request_id']);self.assertEqual(d.submit(db,self.recovered,k,send=self.send)['status'],'QUALITY_PENDING_REVIEW')
            with self.assertRaisesRegex(ValueError,'Fixture quality'):quality.apply_review(db,k['request_id'],reviewer='TEST')
            # Synthetic boundary test only: the saved receipts retain fixture origin.
            original=d._response
            def reviewed_origin(row):
                req,raw,origin=original(row)
                return req,raw,'PROVIDER' if req['stage'] in ('EVENT_GROUP','EVENT_QUALITY') else origin
            self.origin=reviewed_origin
            with patch.object(d,'_response',side_effect=reviewed_origin):
                quality.apply_review(db,k['request_id'],reviewer='SYNTHETIC TRANSACTION TEST')
            self.assertEqual(sum(map(len,d.plan_document(db,self.h))),2)
            self.prior={x['request_id']:dict(x) for x in db.execute('SELECT * FROM semantic_proposal')}

    def check_old(self):
        with closing(p.open_product(self.path)) as db:
            self.assertEqual(d.effective_cap(db,self.old),self.n+2)
            self.assertTrue(all(d._get(db,k)==v for k,v in self.prior.items()))
            self.assertEqual(p.product_metrics(db)['details'],0)
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())

    def test_fixture_not_an_eligible_reviewed_lineage(self):
        self.assertEqual(app.inspect(self.root,self.h)['reason'],'BACKEND_MANAGED')
        self.check_old()

    def test_native_multi_run_frozen_pair_and_no_automatic_approval(self):
        with patch.object(d,'_response',side_effect=self.origin),patch.object(reader,'prepare_workspace'):
            state=app.inspect(self.root,self.h);self.assertEqual(state['reason'],'CONTINUATION_AVAILABLE');self.assertEqual((state['run_id'],state['used'],state['cap']),(self.recovered,2,2))
            with closing(p.open_product(self.path)) as db:
                q=d.next_quality_group(db,self.h)
                with self.assertRaisesRegex(ValueError,'Residual authorization'):d.submit(db,self.old,q,send=self.send)
                with self.assertRaisesRegex(ValueError,'Authorized call limit'):d.submit(db,self.recovered,q,send=self.send)
            with self.assertRaisesRegex(ValueError,'Explicit continuation'):app.authorize_next_group(self.root,self.h,state['ticket'])
            granted=app.authorize_next_group(self.root,self.h,state['ticket'],confirmed=True)
            self.assertEqual((granted['stage'],granted['cap']),('EVENT_GROUP',4))
            with self.assertRaisesRegex(ValueError,'Stale'):app.authorize_next_group(self.root,self.h,state['ticket'],confirmed=True)
            with closing(p.open_product(self.path)) as db:
                with self.assertRaisesRegex(ValueError,'explicitly reviewed continuation'):reader.advance(db,self.root,self.h,self.recovered,4,send=self.send,stop_at=3)
            n=len(self.calls)
            after=app.execute(self.root,self.h,granted['ticket'],confirmed=True,send=self.send)['next'];self.assertEqual(after['stage'],'EVENT_QUALITY')
            end=app.execute(self.root,self.h,after['ticket'],confirmed=True,send=self.send)['next'];self.assertEqual(end['reason'],'QUALITY_REVIEW')
            self.assertEqual(len(self.calls),n+2)
            with self.assertRaisesRegex(ValueError,'No eligible continuation'):app.authorize_next_group(self.root,self.h,end['ticket'],confirmed=True)
        self.check_old()
        with closing(p.open_product(self.path)) as db:
            with self.assertRaisesRegex(ValueError,'Fixture quality'):quality.apply_review(db,end['request_id'],reviewer='TEST')

    def test_visual_scope_requires_explicit_confirmation_and_never_marks_complete(self):
        orig=reader.status
        def visual(db,h,**kw):return dict(orig(db,h,**kw),visual_review_pages=[1],reading_has_issues=True)
        with patch.object(d,'_response',side_effect=self.origin),patch.object(reader,'status',side_effect=visual),patch.object(reader,'prepare_workspace'):
            state=app.inspect(self.root,self.h);self.assertTrue(state['visual_pending'])
            with self.assertRaisesRegex(ValueError,'Resolve earlier reading'):app.authorize_next_group(self.root,self.h,state['ticket'],confirmed=True)
            state=app.authorize_next_group(self.root,self.h,state['ticket'],confirmed=True,text_layer_only=True)
            for stage in ('EVENT_GROUP','EVENT_QUALITY'):
                self.assertEqual(state['stage'],stage);state=app.execute(self.root,self.h,state['ticket'],confirmed=True,send=self.send)['next']
            self.assertEqual(state['reason'],'QUALITY_REVIEW')
            with closing(p.open_product(self.path)) as db:quality.apply_review(db,state['request_id'],reviewer='SYNTHETIC TRANSACTION TEST')
            self.assertEqual(app.inspect(self.root,self.h)['reason'],'SOURCE_REVIEW')
        self.check_old()

    def test_unknown_dispatch_stops_both_lineages(self):
        with patch.object(d,'_response',side_effect=self.origin),patch.object(reader,'prepare_workspace'):
            state=app.inspect(self.root,self.h);state=app.authorize_next_group(self.root,self.h,state['ticket'],confirmed=True)
            def timeout(w):raise TimeoutError()
            failed=app.execute(self.root,self.h,state['ticket'],confirmed=True,send=timeout)['next'];self.assertEqual(failed['reason'],'UNRESOLVED_DISPATCH')
            with self.assertRaisesRegex(ValueError,'No eligible'):app.execute(self.root,self.h,failed['ticket'],confirmed=True,send=self.send)
            with self.assertRaisesRegex(ValueError,'No eligible continuation'):app.authorize_next_group(self.root,self.h,failed['ticket'],confirmed=True)
        self.check_old()

    def test_reusable_pair_uses_native_grant_scope_and_two_attempts(self):
        import semantic_reviewed_pair as pair
        with patch.object(d,'_response',side_effect=self.origin),closing(p.open_product(self.path)) as db:
            plan=pair.prepare(db,self.root,self.h)
            self.assertEqual(plan['group']['source_documents'],[self.h])
            before=len(self.calls)
            with self.assertRaisesRegex(ValueError,'Explicit fresh'):pair.run_pair(db,self.root,plan,[self.h],send=self.send)
            with self.assertRaisesRegex(ValueError,'allowlist'):pair.run_pair(db,self.root,plan,[],confirmed=True,send=self.send)
            self.assertEqual(len(self.calls),before)
            result=pair.run_pair(db,self.root,plan,[self.h],confirmed=True,send=self.send)
            self.assertEqual(result['status'],'QUALITY_PENDING_REVIEW')
            self.assertEqual(len(self.calls),before+2)
            self.assertFalse(result['product_approved'])
            with self.assertRaisesRegex(ValueError,'No eligible'):pair.prepare(db,self.root,self.h)
        self.check_old()

    def test_confirmed_wire_mismatch_stops_before_dispatch(self):
        with patch.object(d,'_response',side_effect=self.origin),closing(p.open_product(self.path)) as db:
            state=app.snapshot(db,self.h)
            d.authorize_continuation(db,self.h,self.recovered,'exact-wire-test',2,expected_request_id=state['request_id'])
            n=len(self.calls)
            with self.assertRaisesRegex(ValueError,'confirmed wire changed'):
                reader.advance(db,self.root,self.h,self.recovered,4,send=self.send,stop_at=3,expected_request_id=state['request_id'],expected_wire_sha='0'*64)
            self.assertEqual(len(self.calls),n)
            self.assertIsNone(db.execute('SELECT 1 FROM semantic_proposal WHERE request_id=?',(state['request_id'],)).fetchone())
        self.check_old()

    def test_pair_stops_after_unknown_group_dispatch(self):
        import semantic_reviewed_pair as pair
        with patch.object(d,'_response',side_effect=self.origin),closing(p.open_product(self.path)) as db:
            plan=pair.prepare(db,self.root,self.h);seen=[]
            def fail(wire):seen.append(wire);raise TimeoutError()
            result=pair.run_pair(db,self.root,plan,[self.h],confirmed=True,send=fail)
            self.assertEqual(len(seen),1)
            self.assertEqual(result['app']['reason'],'UNRESOLVED_DISPATCH')
            self.assertEqual(result['attempts'][0]['status'],'UNKNOWN_DISPATCH')
            self.assertFalse(result['product_approved'])
        self.check_old()
