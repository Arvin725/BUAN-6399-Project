"""Integrated native lifecycle tests. Injected responses are engineering fixtures."""
import json,hashlib,unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import semantic_app_run as app
import semantic_product_reader as reader
import semantic_product_store as p
import semantic_product_decisions as d
import semantic_product_quality as quality
import semantic_product_supplement as supp
import semantic_reviewed_pair as pair
from semantic_product_continuation import apply_verified_review
from test_candidate_queue_guard import fixture

class BatchLifecycle(unittest.TestCase):
    def setUp(self):
        t=TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name)
        self.path=self.root/p.AREA;self.path.parent.mkdir(parents=True)
        src=self.root/'source.html';src.write_text(''.join(f'<p>The bank introduced an AI assistant for process number {i}.</p>' for i in range(10)),encoding='utf-8')
        self.calls=[]
        def send(wire):
            self.calls.append(wire);env=fixture(wire);data=json.loads(wire['input'])
            if 'packets' in data and 'targets' not in data:
                raw=json.loads(env['raw']);raw['held'][0]['status']='NEEDS_ATOMIZATION';env['raw']=json.dumps(raw)
            return env
        self.send=send
        with closing(p.open_product(self.path)) as db:
            self.h=reader.register(db,self.root,src,'Citi',pair.MODEL,quality_pilot=True)
            self.old='app-common-'+self.h;self.run='recovered-run';n=len(reader._plan(db,self.h));self.oldcap=n+2
            reader.advance(db,self.root,self.h,self.old,self.oldcap,send=self.send,stop_at=n)
            self.ids={x for g in d.plan_document(db,self.h) for x in g};self.assertEqual(len(self.ids),10)
            d.start_run(db,self.run,pair.MODEL,2)
            with p.store.transaction(db):p.store._put(db,'product_document_run',dict(run_id=self.run,document_id=self.h))
            self.first=d.next_quality_group(db,self.h);d.submit(db,self.run,self.first,send=self.send)
            k=quality.prepare(db,self.first['request_id']);qr=d.submit(db,self.run,k,send=self.send);self.assertEqual(qr['status'],'QUALITY_PENDING_REVIEW')
            self.quality=k['request_id'];self.qsha=hashlib.sha256(qr['receipt'].encode()).hexdigest()
            self.before=pair.prior_rows(db,self.h)
        orig=d._response
        def origin(row):
            q,r,o=orig(row);return q,r,'PROVIDER' if q['stage'] in ('EVENT_GROUP','EVENT_QUALITY') else o
        self.origin=origin

    def review_first(self,db):
        result=apply_verified_review(db,self.h,self.run,self.quality,self.qsha,'SYNTHETIC LIFECYCLE REVIEW')
        self.assertEqual([x['action'] for x in result],['DEFER']*4)
        self.assertFalse(db.in_transaction);self.assertEqual(p.product_metrics(db)['details'],0)
        self.assertEqual(len(supp.reviewed_windows(db,self.h)[0]),1)
        return result

    def test_review_hold_then_two_sequential_pairs_and_reopen(self):
        with patch.object(d,'_response',side_effect=self.origin),closing(p.open_product(self.path)) as db:
            self.review_first(db)
            state=app.snapshot(db,self.h);self.assertEqual(state['reason'],'CONTINUATION_AVAILABLE')
            self.assertTrue(state['atomization_deferred']);self.assertEqual(state['atomization_pending'],1)
            first_ids=set(self.first['fact_ids']);self.assertEqual(sum(map(len,d.plan_document(db,self.h))),6)
            self.assertTrue(first_ids.isdisjoint(d.next_quality_group(db,self.h)['fact_ids']))
            plan=pair.prepare(db,self.root,self.h)
            def positive(wire):self.calls.append(wire);return fixture(wire,new_details=True)
            result=pair.run_pair(db,self.root,plan,[self.h],confirmed=True,send=positive)
            self.assertEqual(result['status'],'QUALITY_PENDING_REVIEW');self.assertEqual(result['paid_calls'],2);self.assertEqual(p.product_metrics(db)['details'],0)
            qid=result['attempts'][-1]['request_id'];row=d._get(db,qid)
            quality.apply_review(db,qid,reviewer='SYNTHETIC SECOND REVIEW')
            self.assertEqual(p.product_metrics(db)['details'],4)
            self.assertEqual(app.snapshot(db,self.h)['reason'],'CONTINUATION_AVAILABLE')
            self.assertEqual(sum(map(len,d.plan_document(db,self.h))),2)
        # Reopen same DB, use newest registry, not an old plan; second pair holds.
        with patch.object(d,'_response',side_effect=self.origin),closing(p.open_product(self.path)) as db:
            plan2=pair.prepare(db,self.root,self.h);self.assertNotEqual(plan['group']['request_id'],plan2['group']['request_id'])
            self.assertEqual(plan2['facts'],2)
            result=pair.run_pair(db,self.root,plan2,[self.h],confirmed=True,send=lambda w:fixture(w))
            self.assertEqual(result['status'],'QUALITY_PENDING_REVIEW')
            quality.apply_review(db,result['attempts'][-1]['request_id'],reviewer='SYNTHETIC THIRD REVIEW')
            last=app.snapshot(db,self.h);self.assertEqual((last['reason'],last['issue']),('SOURCE_REVIEW','SUPPLEMENT_REVIEW'))
            self.assertGreaterEqual(last['atomization_pending'],1);self.assertFalse(last['atomization_deferred'])
            self.assertEqual(p.product_metrics(db)['details'],4)
            self.assertEqual(d.effective_cap(db,self.old),self.oldcap)
            for rid,old in self.before.items():
                self.assertEqual(d._get(db,rid)['receipt'],old['receipt'])
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())
            self.assertEqual(len(d.plan_document(db,self.h)),0)

    def test_saved_supplement_still_blocks_group(self):
        with patch.object(d,'_response',side_effect=self.origin),closing(p.open_product(self.path)) as db:
            self.review_first(db);self.assertFalse(supp.queue_reviewed_parents(db,self.h))
            state=app.snapshot(db,self.h);self.assertEqual((state['reason'],state['issue']),('SOURCE_REVIEW','SUPPLEMENT_REVIEW'))
            self.assertTrue(state['request_id']);self.assertFalse(state.get('atomization_deferred',False))
            with self.assertRaisesRegex(ValueError,'Pending supplement'):d.authorize_continuation(db,self.h,self.run,'test',2)
            self.assertEqual(d.effective_cap(db,self.run),2)

    def test_single_run_schedule_remains_supplement_first(self):
        with patch.object(d,'_response',side_effect=self.origin),closing(p.open_product(self.path)) as db:
            self.review_first(db);work=supp.continuation_work(db,self.h,reviewed_resume=False)
            self.assertTrue(work['blocks_group']);self.assertFalse(work['deferred'])
            self.assertEqual(len(work['parent_ids']),1)

    def test_preview_all_remaining_read_only_and_scope(self):
        with patch.object(d,'_response',side_effect=self.origin),closing(p.open_product(self.path)) as db:
            self.review_first(db);before=list(db.iterdump());n=len(self.calls)
            plan=pair.preview_remaining(db,self.root,self.h,[self.h])
            self.assertEqual([x['facts'] for x in plan['groups']],[4,2])
            self.assertTrue(all(x['eligible'] for x in plan['groups']))
            self.assertTrue(plan['forecast_only']);self.assertTrue(plan['requires_replan_after_review'])
            wrong=pair.preview_remaining(db,self.root,self.h,[])
            self.assertTrue(all(not x['eligible'] for x in wrong['groups']))
            self.assertEqual(len(self.calls),n);self.assertEqual(before,list(db.iterdump()))

    def test_unknown_dispatch_and_wrong_grant_stop(self):
        with patch.object(d,'_response',side_effect=self.origin),closing(p.open_product(self.path)) as db:
            self.review_first(db);plan=pair.prepare(db,self.root,self.h)
            with self.assertRaisesRegex(ValueError,'stale'):d.authorize_continuation(db,self.h,self.run,'wrong',2,expected_request_id='wrong')
            self.assertEqual(d.effective_cap(db,self.run),2)
            seen=[]
            def unknown(w):seen.append(w);raise TimeoutError('fixture')
            result=pair.run_pair(db,self.root,plan,[self.h],confirmed=True,send=unknown)
            self.assertEqual(len(seen),1);self.assertEqual(result['app']['reason'],'UNRESOLVED_DISPATCH')
            with self.assertRaises(ValueError):pair.prepare(db,self.root,self.h)
            self.assertEqual(d.effective_cap(db,self.run),4)
            self.assertEqual(p.product_metrics(db)['details'],0)

    def test_rehearsal_on_copy_does_not_modify_live_and_old_state_reproduced(self):
        with patch.object(d,'_response',side_effect=self.origin),closing(p.open_product(self.path)) as live,closing(p.open_product(':memory:')) as db:
            live.backup(db);self.review_first(db)
            old=app.snapshot(db,self.h)
            self.assertEqual(old['reason'],'CONTINUATION_AVAILABLE')
            # Original decision blocked any reviewed window even with remaining candidates.
            self.assertTrue(supp.reviewed_windows(db,self.h)[0]);self.assertEqual(len(d.plan_document(db,self.h)),2)
            self.assertEqual(d._get(live,self.quality)['status'],'QUALITY_PENDING_REVIEW')
            self.assertEqual(app.snapshot(live,self.h)['reason'],'BACKEND_MANAGED')  # first multi-run review not yet committed
            self.assertEqual(p.product_metrics(live)['details'],0)
