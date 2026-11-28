"""Native integration tests for the read-only inventory and receipt-bound review.
Provider origin is overridden ONLY within fixtures; no actual paid dispatch.
"""
import hashlib,json,tempfile,unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
import semantic_release_readiness as ready
import semantic_reviewed_batch as review
import semantic_product_store as p
import semantic_product_decisions as d
import semantic_product_reader as reader
import semantic_product_quality as ql
import semantic_reviewed_pair as pair
from semantic_group_plan import compile_plan
from test_candidate_queue_guard import fixture

class ReadinessBatch(unittest.TestCase):
    def test_partition_review_and_reopen(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);path=root/p.AREA;path.parent.mkdir(parents=True);src=root/'source.html'
            src.write_text(''.join(f'<p>The bank introduced an AI assistant for process number {i}.</p>' for i in range(6)),encoding='utf-8')
            with closing(p.open_product(path)) as db:
                h=reader.register(db,root,src,'Citi',pair.MODEL,quality_pilot=True);run='app-common-'+h;n=len(reader._plan(db,h))
                send=lambda w:fixture(w,new_details=True)
                reader.advance(db,root,h,run,n+2,send=send,stop_at=n)
                self.assertEqual(ready.document_queue(db,h),dict(total=6,accepted=0,excluded=0,held=0,plannable=6,other_unresolved=0))
                g=d.next_quality_group(db,h);d.submit(db,run,g,send=send);q=ql.prepare(db,g['request_id']);d.submit(db,run,q,send=send)
                self.assertEqual(ready.document_queue(db,h)['other_unresolved'],4)
                original=d._response
                def provider(row):
                    req,raw,o=original(row);return req,raw,'PROVIDER' if req['stage'] in ('EVENT_GROUP','EVENT_QUALITY') else o
                with patch.object(d,'_response',side_effect=provider):
                    rows=pair.prior_rows(db,h);raw=d._response(rows[g['request_id']])[1];v=d._response(rows[q['request_id']])[1];compiled=compile_plan(g['batch'],g['group'],raw)
                    before=pair.state_metrics(db);after=json.loads(json.dumps(before));after['metrics'].update(initiatives=1,details=4,source_documents=1)
                    m=dict(document=h,group_id=g['request_id'],quality_id=q['request_id'],run=run,cap=n+2,before=before,after=after,source_ids=[h],reviewer='SYNTHETIC explicit source review',actions={x['fact_id']:x['action'] for x in compiled['decisions']},quality_projection=ql.validate_review(q,v),journal={k:{**{x:r[x] for x in ('run_id','wire_sha','provider_id','error','status')},**{x+'_sha256':review.sha(r[x]) for x in ('request','wire','receipt')}} for k,r in rows.items()})
                    bad=json.loads(json.dumps(m));bad['actions'][next(iter(bad['actions']))]='OUT_OF_SCOPE'
                    with self.assertRaisesRegex(ValueError,'Reviewed action set'):review.verify(db,root,bad)
                    self.assertEqual(review.apply(db,root,m)['status'],'PASS_REVIEWED_BATCH')
                    self.assertEqual(ready.document_queue(db,h),dict(total=6,accepted=4,excluded=0,held=0,plannable=2,other_unresolved=0))
                    self.assertEqual(review.apply(db,root,m)['status'],'ALREADY_APPLIED')
            with closing(pair.read_only(path)) as db:
                db.execute('BEGIN');before=list(db.iterdump());a=ready.audit_snapshot(db,root)
                self.assertEqual(a['metrics']['metrics']['details'],4);self.assertEqual(a['jobs'][0]['queue']['accepted'],4)
                self.assertFalse(a['formal_research_approval']);self.assertEqual(a['followup_totals']['pairs'],0);self.assertEqual(before,list(db.iterdump()))
    def test_readiness_requires_query_only(self):
        with closing(p.open_product(':memory:')) as db:
            with self.assertRaisesRegex(ValueError,'Read-only'):ready.audit_snapshot(db,Path('.'))
    def test_retained_split_resolves_atomization_without_new_provider(self):
        from semantic_product_continuation import apply_verified_review
        import semantic_product_supplement as supp
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);src=root/'compound.html';text='The bank introduced an AI assistant and processed 100 requests.';src.write_text('<p>'+text+'</p>',encoding='utf-8')
            with closing(p.open_product(':memory:')) as db:
                h=reader.register(db,root,src,'Citi',pair.MODEL,quality_pilot=True);run='app-common-'+h;n=len(reader._plan(db,h))
                def send(w):
                    env=fixture(w);data=json.loads(w['input'])
                    if 'packets' in data and 'targets' not in data:
                        raw=json.loads(env['raw']);raw['held'][0]['status']='NEEDS_ATOMIZATION';env['raw']=json.dumps(raw)
                    return env
                reader.advance(db,root,h,run,n+2,send=send,stop_at=n)
                g=d.next_quality_group(db,h);d.submit(db,run,g,send=send);q=ql.prepare(db,g['request_id']);qr=d.submit(db,run,q,send=send)
                orig=d._response
                def provider(row):
                    a,b,c=orig(row);return a,b,'PROVIDER' if a['stage'] in ('EVENT_GROUP','EVENT_QUALITY') else c
                with patch.object(d,'_response',side_effect=provider):
                    apply_verified_review(db,h,run,q['request_id'],review.sha(qr['receipt']),'SYNTHETIC quality hold')
                    self.assertEqual(len(supp.reviewed_windows(db,h)[0]),1)
                    fid=g['fact_ids'][0];aid=p.store.raw_anchors(db,fid)[0]
                    p.store.add_initiative(db,'fixture-i','Citi','Fixture assistant','AI',actor='fixture',reason='Synthetic test',evidence=[aid])
                    m=dict(document=h,reviewer='SYNTHETIC original source review',prior_receipts={x:{'status':d._get(db,x)['status'],'sha256':review.sha(d._get(db,x)['receipt'])} for x in (g['request_id'],q['request_id'])},items=[dict(fact_id=fid,anchor=text,initiative_name='Fixture assistant',initiative_id='fixture-i',reason='Two clauses',parts=[dict(quote='The bank introduced an AI assistant',reason='First clause',detail=dict(kind='CAPABILITY',modality='OBSERVED',statement='An AI assistant was introduced.')),dict(quote='processed 100 requests',reason='Second clause',detail=dict(kind='ADOPTION',modality='OBSERVED',statement='The assistant processed 100 requests.',metric='requests',unit='requests',value='100',classification_correction='Separate usage clause of composite source.'))])])
                    r=review.apply_retained(db,root,m);self.assertEqual(len(r['results']),2);self.assertEqual(p.product_metrics(db)['details'],2)
                    self.assertEqual(supp.reviewed_windows(db,h),([],[]));self.assertEqual(ready.document_queue(db,h)['accepted'],1)
                    self.assertEqual(d._get(db,q['request_id'])['receipt'],qr['receipt'])
                    with self.assertRaisesRegex(ValueError,'not pending'):review.apply_retained(db,root,m)
