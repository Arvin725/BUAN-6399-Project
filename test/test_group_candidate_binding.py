"""Offline checks: actual receipt compilation and isolated engineering fixtures."""
import copy,json,os,unittest,zipfile
from unittest.mock import patch
from contextlib import closing
from semantic_resolution import canonical,digest
from semantic_group_plan import V3,V4,journal_request,journal_wire,compile_plan
import semantic_product_decisions as d
import semantic_product_store as p
import semantic_product_quality as quality
import semantic_group_candidate_review as cr
from test_group_contract_v3 import ContractTests as Base,group_fixture,response

# Exact source-reviewed bindings. These are case-specific test/recovery evidence,
# NOT a production semantic classifier, prompt hint or fuzzy matching rule.
BOFA_REVIEW=dict(reviewer='AI-assisted developer source review; not independent human study adjudication',bindings={
    'Erica surpassed 3 billion client interactions.':dict(alias='F1',reason='Frozen F1 states this exact cumulative milestone; its headline claim contains the same interaction count and Erica subject.'),
    'Erica was launched in 2018.':dict(alias='F2',reason='Frozen F2 is the deployment event with 2018 event bounds; the selected original clause explicitly says Launched in 2018, Erica. It is not either of the nearby usage metrics.'),
    'Erica averages more than 58 million client interactions per month.':dict(alias='F3',reason='Frozen F3 states this exact monthly rate; the selected source clause contains the same quantity, unit and monthly grain.'),
    'Erica has assisted nearly 50 million users since launch.':dict(alias='F4',reason='Frozen F4 states this exact cumulative user measure; the selected source clause contains the same user count, qualifier and since-launch origin.')})

class ActualReceiptTests(unittest.TestCase):
    def test_actual_v3_failure_and_reviewed_projection(self):
        path=os.environ['BANKAI_BOFA_V3_RESULT']
        with zipfile.ZipFile(path) as z:
            self.assertIsNone(z.testzip()); rows=json.loads(z.read('journal.json'))
        self.assertEqual(len(rows),9)
        for row in rows:
            q,raw,origin=d._response(row);self.assertEqual(origin,'PROVIDER')
        self.assertEqual(q['group']['version'],V3)
        self.assertEqual(rows[-1]['error'],cr.ERROR)
        self.assertEqual(journal_request(q['batch'],V3),q)
        self.assertEqual(journal_wire(q,'gpt-6-luna'),json.loads(rows[-1]['wire']))
        before=copy.deepcopy(raw)
        with self.assertRaisesRegex(ValueError,cr.ERROR):compile_plan(q['batch'],q['group'],raw)
        normalized,compiled=cr.project(q,raw,BOFA_REVIEW)
        self.assertEqual(raw,before)
        self.assertEqual(len(compiled['decisions']),4)
        self.assertEqual(len(compiled['reviewed_claims']),4)
        # Only the invalid member identifier fields are different.
        for old,new in zip(raw['new_groups'],normalized['new_groups']):
            restored=copy.deepcopy(new);restored['members'][0]['fact']=old['members'][0]['fact'];self.assertEqual(restored,old)
        self.assertEqual({x['initiative']['existing_id'] for x in compiled['decisions']},{'initiative_31ed017fa9a01a62afb466c7d4eef236'})
        q4=journal_request(q['batch'],V4);schema=journal_wire(q4,'gpt-6-luna')['text']['format']['schema']
        for name,field in [('SpanMember','fact'),('Member','fact'),('ComparedInitiative','owner_fact')]:self.assertEqual(schema['$defs'][name]['properties'][field]['enum'],['F1','F2','F3','F4'])
        with self.assertRaisesRegex(ValueError,cr.ERROR):compile_plan(q4['batch'],q4['group'],dict(raw,request_id=q4['request_id']))
        self.assertEqual(len(compile_plan(q4['batch'],q4['group'],dict(normalized,request_id=q4['request_id']))['decisions']),4)
        invalid=copy.deepcopy(BOFA_REVIEW);invalid['bindings']['Erica surpassed 3 billion client interactions.']['alias']='F2';invalid['bindings']['Erica was launched in 2018.']['alias']='F1'
        with self.assertRaises(ValueError):cr.project(q,raw,invalid)

# Use existing fixture setup without collecting its entire inherited test suite.
class RecoveryTests(unittest.TestCase):
    setUp=Base.setUp
    read=Base.read
    def prepare_failure(self):
        raw=copy.deepcopy(self.raw);mapping={}
        for g in raw['new_groups']:
            member=g['members'][0];alias=member['fact'];label='fixture prose '+alias
            member['fact']=label;mapping[label]=dict(alias=alias,reason='Synthetic explicit fixture binding')
        raw['initiatives'][0]['owner_fact']='fixture prose '+raw['initiatives'][0]['owner_fact']
        row=d.submit(self.db,self.run,self.q,send=lambda w:response(w,raw))
        self.assertEqual((row['status'],row['error']),('VALIDATION_FAILED',cr.ERROR))
        return row,dict(reviewer='FIXTURE ONLY',bindings=mapping)
    def test_fixture_origin_cannot_be_recovered_as_provider(self):
        row,review=self.prepare_failure()
        with self.assertRaisesRegex(ValueError,'provider'):cr.recover(self.db,self.root,row['request_id'],self.h,digest(row['receipt']),review)
        self.assertEqual(d._get(self.db,row['request_id']),row)
    def test_recovery_journal_quality_boundary_and_tamper(self):
        row,review=self.prepare_failure();original_response=d._response
        # Explicit test double for the provider-origin branch ONLY. Never write
        # a synthetic provider receipt, never dispatch or approve a live fact.
        def origin_fixture(r):
            q,raw,origin=original_response(r)
            return q,raw,'PROVIDER' if r['request_id']==row['request_id'] else origin
        with patch.object(d,'_response',side_effect=origin_fixture):
            with self.assertRaises(ValueError):cr.recover(self.db,self.root,row['request_id'],self.h,'wrong',review)
            recovered=cr.recover(self.db,self.root,row['request_id'],self.h,digest(row['receipt']),review)
            self.assertEqual(recovered['status'],'PENDING_REVIEW')
            self.assertEqual(recovered['receipt'],row['receipt'])
            self.assertEqual(cr.recover(self.db,self.root,row['request_id'],self.h,digest(row['receipt']),review),recovered)
        self.assertEqual(d.check_proposal(self.db,row['request_id']),recovered)
        self.assertEqual(p.product_metrics(self.db)['details'],0)
        qq=quality.prepare(self.db,row['request_id']);self.assertEqual(qq['payload']['candidate_binding_review'],review)
        self.assertEqual(qq['payload']['proposal'],cr.verified_result(self.db,recovered,self.q,original_response(row)[1])[0])
        with self.assertRaisesRegex(ValueError,'Quality pilot'):d.approve(self.db,row['request_id'],reviewer='fixture')
        def quality_fixture(w):
            payload=json.loads(w['input']);return response(w,dict(request_id=payload['request_id'],verdicts=[dict(target=t['target'],status='SUPPORTED',reason='Fixture only',anchors=sorted({a for m in t['members'] for a in m['anchors']})) for t in payload['targets']]))
        qr=d.submit(self.db,self.run,qq,send=quality_fixture);self.assertEqual(qr['status'],'QUALITY_PENDING_REVIEW',qr['error'])
        with self.assertRaisesRegex(ValueError,'Fixture quality'):quality.apply_review(self.db,qq['request_id'],reviewer='FIXTURE')
        self.assertEqual(p.product_metrics(self.db)['details'],0)
        audit=cr.audit_for(self.db,row['request_id']);audit['review']['reviewer']='changed';audit['projection_sha']='changed'
        self.db.execute('UPDATE product_group_reference_audit SET payload=? WHERE request_id=?',(canonical(audit),row['request_id']));self.db.commit()
        with self.assertRaisesRegex(ValueError,'provenance'):quality.prepare(self.db,row['request_id'])
        self.assertEqual(d._get(self.db,row['request_id'])['receipt'],row['receipt'])
    def test_v4_native_request_and_runtime_constraints(self):
        q=journal_request(self.q['batch'],V4);self.assertEqual(d.next_quality_group(self.db,self.h),q)
        raw=group_fixture(q);schema=journal_wire(q,'fixture')['text']['format']['schema']
        for name,field in [('SpanMember','fact'),('Member','fact'),('ComparedInitiative','owner_fact')]:self.assertEqual(schema['$defs'][name]['properties'][field]['enum'],['F1','F2'])
        for label in ('arbitrary sentence',q['fact_ids'][0]):
            invalid=copy.deepcopy(raw);invalid['new_groups'][0]['members'][0]['fact']=label
            with self.assertRaisesRegex(ValueError,cr.ERROR):compile_plan(q['batch'],q['group'],invalid)
        invalid=copy.deepcopy(raw);invalid['initiatives'][0]['owner_fact']='unknown'
        with self.assertRaisesRegex(ValueError,cr.ERROR):compile_plan(q['batch'],q['group'],invalid)
        row=d.submit(self.db,self.run,q,send=lambda w:response(w,raw));self.assertEqual(row['status'],'PENDING_REVIEW',row['error']);self.assertEqual(p.product_metrics(self.db)['details'],0)
        self.assertEqual(quality.prepare(self.db,q['request_id'])['version'],quality.MODEL_SPAN_VERSION)
    def test_recovered_review_uses_existing_writer_and_explicit_label(self):
        # Synthetic engineering test of the post-review transaction only. No
        # synthetic provider receipt is written, and no live data is accessible.
        row,review=self.prepare_failure();original=d._response
        def simulated_origin(r):
            q,raw,origin=original(r)
            return q,raw,'PROVIDER' if q['stage'] in ('EVENT_GROUP','EVENT_QUALITY') else origin
        with patch.object(d,'_response',side_effect=simulated_origin):
            cr.recover(self.db,self.root,row['request_id'],self.h,digest(row['receipt']),review)
            qq=quality.prepare(self.db,row['request_id'])
            def send(w):
                payload=json.loads(w['input']);return response(w,dict(request_id=payload['request_id'],verdicts=[dict(target=t['target'],status='SUPPORTED',reason='Fixture only',anchors=sorted({a for m in t['members'] for a in m['anchors']})) for t in payload['targets']]))
            qr=d.submit(self.db,self.run,qq,send=send);self.assertEqual(qr['status'],'QUALITY_PENDING_REVIEW',qr['error'])
            quality.apply_review(self.db,qq['request_id'],reviewer='SYNTHETIC TRANSACTION TEST ONLY')
        self.assertEqual(p.product_metrics(self.db)['details'],2)
        self.assertEqual(d._get(self.db,row['request_id'])['receipt'],row['receipt'])
        self.assertEqual(d._get(self.db,row['request_id'])['status'],'APPLIED')
        self.assertEqual(d._get(self.db,qq['request_id'])['status'],'QUALITY_REVIEW_APPLIED')
        self.assertEqual({x[0] for x in self.db.execute('SELECT origin FROM integration_decision')},{'EXPLICIT_REVIEW'})
        self.assertFalse(self.db.execute('PRAGMA foreign_key_check').fetchall())
