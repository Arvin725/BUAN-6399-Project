"""Regression of the actual post-review capacity blocker, not a provider simulation claim."""
import tempfile, unittest, json
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
import semantic_product_store as p
import semantic_product_reader as reader
import semantic_product_decisions as d
import semantic_release_readiness as ready
import semantic_app_run as app
import semantic_reviewed_pair as pair
import semantic_product_preview as view
from semantic_resolution import RequestCapacityError
from test_candidate_queue_guard import fixture

class CapacityAfterReview(unittest.TestCase):
    def test_full_registry_after_offline_review_preserves_queue_app_and_audit(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);path=root/p.AREA;path.parent.mkdir(parents=True);src=root/'original.html'
            src.write_text(''.join(f'<p>The bank introduced an AI assistant for process number {i}.</p>' for i in range(2)),encoding='utf-8')
            with closing(p.open_product(path)) as db:
                h=reader.register(db,root,src,'Citi',pair.MODEL,quality_pilot=True);n=len(reader._plan(db,h));run='app-common-'+h
                reader.advance(db,root,h,run,n+2,send=fixture,stop_at=n)
                ids=d.eligible_document_facts(db,h);self.assertEqual(len(ids),2)
                aid=p.store.raw_anchors(db,ids[0])[0];a=p.store._row(db,'anchor',aid)
                # Shared anchors compact efficiently. Distinct names must keep
                # this registry above capacity after the offline write.
                for i in range(360):
                    identity = f'fixture-id-{i}'
                    name = f'Synthetic engineering identity {identity} ' + 'a' * 600
                    p.store.add_initiative(db,identity,'Citi',name,'AI',actor='fixture',reason='Synthetic volume test',evidence=[aid])
                p.store._put(db,'reviewed_migration',dict(id='fixture',payload='{}'));db.commit()
                q=p.prepare_local_review_batch(db,[ids[0]])
                ref=next(k for k,v in q['refs'].items() if v['type']=='anchor' and v['id']==aid)
                ans=dict(request_id=q['request_id'],decisions=[dict(fact_id=ids[0],action='NEW_DETAIL',reason='Synthetic source review',evidence=[dict(ref=ref,quote=a['quote'])],initiative=dict(existing_id='fixture-id-0'),feature=None,detail=dict(kind='CAPABILITY',modality='OBSERVED',statement=a['quote']))])
                self.assertEqual(len(p.apply_reviewed_batch(db,q,ans,reviewer='fixture')),1)
                self.assertEqual(p.product_metrics(db)['details'],1)
                before=list(db.iterdump());journal=list(db.execute('SELECT request_id,wire,receipt FROM semantic_proposal'))
                with self.assertRaises(RequestCapacityError):d.plan_document(db,h)
                self.assertEqual(d.eligible_document_facts(db,h),ids[1:])
                with patch.object(d,'plan_document',side_effect=AssertionError('Counts must not build a model request')):
                    queue=ready.document_queue(db,h)
                self.assertEqual(queue,dict(total=2,accepted=1,excluded=0,held=0,plannable=1,other_unresolved=0))
                self.assertEqual(ready.document_planning(db,h)['status'],'BLOCKED_REQUEST_CAPACITY')
                s=app.snapshot(db,h);self.assertEqual(s['reason'],'CONTEXT_LIMIT_REVIEW');self.assertIsNone(s['stage']);self.assertIsNone(s['request_id'])
                self.assertEqual(before,list(db.iterdump()));self.assertEqual(journal,list(db.execute('SELECT request_id,wire,receipt FROM semantic_proposal')))
            actual=view.registry_project(root);self.assertEqual(view.counts(actual)['details'],1);self.assertEqual(actual['catalog'][0]['candidate_queue'],queue)
            with closing(pair.read_only(path)) as db:
                db.execute('BEGIN');before=list(db.iterdump());audit=ready.audit_snapshot(db,root);job=audit['jobs'][0]
                self.assertEqual(job['queue'],queue);self.assertEqual(job['reason'],'CONTEXT_LIMIT_REVIEW');self.assertFalse(job['planning']['dispatch_authorized']);self.assertEqual(job['planning']['status'],'BLOCKED_REQUEST_CAPACITY');self.assertEqual(before,list(db.iterdump()))

    def test_actual_plan_and_unrelated_failure_not_hidden(self):
        with tempfile.TemporaryDirectory() as td, closing(p.open_product(':memory:')) as db:
            root=Path(td);src=root/'original.html';src.write_text('<p>The bank introduced an AI assistant.</p>',encoding='utf-8');h=reader.register(db,root,src,'Citi',pair.MODEL,quality_pilot=True);n=len(reader._plan(db,h));reader.advance(db,root,h,'app-common-'+h,n+2,send=fixture,stop_at=n)
            plan=ready.document_planning(db,h);self.assertTrue(plan['capacity_verified']);self.assertFalse(plan['dispatch_authorized']);self.assertEqual(plan['eligible_candidates'],1)
            with patch.object(d,'plan_document',side_effect=ValueError('Unexpected integrity problem')):
                with self.assertRaisesRegex(ValueError,'Unexpected integrity problem'):ready.document_planning(db,h)
                with self.assertRaisesRegex(ValueError,'Unexpected integrity problem'):app.snapshot(db,h)
