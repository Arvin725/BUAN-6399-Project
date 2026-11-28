"""Offline native contract and journal regression; synthetic evidence, no API or research approval."""
from contextlib import closing
import copy,hashlib,json,unittest
from unittest.mock import Mock
import semantic_product_store as p
import semantic_product_decisions as j
import semantic_resolution as sr
from semantic_contract import PRODUCT_FOLLOWUP_V2, validate


def fixture():
    db=p.open_product(':memory:');s=p.store
    claims=('The assistant launched in April 2023.','Customers used the assistant 10 million times since its launch.')
    anchors=[]
    for i,text in enumerate((claims[0]+' It helps customers with routine questions.',claims[1],'March 26, 2026')):
        doc='old' if i==0 else 'new';block=str(i)
        if not db.execute('SELECT 1 FROM document WHERE id=?',(doc,)).fetchone():
            s._put(db,'document',dict(id=doc,issuer='ExampleBank',path='synthetic-fixture'))
        s._put(db,'source_block',dict(document_id=doc,block_id=block,block_sha=hashlib.sha256(text.encode()).hexdigest(),ordinal=i,page=1,kind='text_block',parent_id=None,bbox=None,locator=block,text=text))
        anchors.append(s.context_anchor(db,doc,block,0,len(claims[i]) if i<2 else len(text)))
    s._put(db,'anchor_alias',dict(raw_id='date',anchor_id=anchors[2]));s._put(db,'batch',dict(id='later',source='fixture'))
    s._put(db,'disclosure',dict(batch_id='later',document_id='new',metadata=json.dumps(dict(publication=dict(earliest='2026-03-26',latest='2026-03-26',anchor_ids=['date'])))))
    s.add_initiative(db,'program','ExampleBank','AI assistant','AI',actor='fixture',reason='Synthetic scope',evidence=[anchors[0]])
    for i,(kind,statement) in enumerate((('DEPLOYMENT','Launch'),('ADOPTION','Cumulative interactions'))):
        f='f'+str(i);d='d'+str(i)
        s._put(db,'raw_fact',dict(id=f,issuer='ExampleBank',payload=json.dumps(dict(kind=kind,modality='OBSERVED')),raw_identity_id=None));s._put(db,'fact_anchor',dict(fact_id=f,anchor_id=anchors[i]))
        kw=dict(event_start='2023-04-01',event_end='2023-04-30') if i==0 else dict(measurement_basis='CUMULATIVE',measurement_origin='since launch',metric='interactions',unit='interactions',value='10000000',population='customers')
        s.add_detail(db,d,'program',kind,'OBSERVED',statement,[f],actor='fixture',reason='Synthetic engineering fixture',evidence=[anchors[i]],**kw)
        s._put(db,'candidate_input',dict(fact_id=f,origin='HISTORICAL',input_status='PROPOSED',provenance='fixture'))
        s._put(db,'semantic_review',dict(request_id=f,stage='RESOLVE_BATCH',target=f,request='{}',response='{}',reviewer='fixture'))
        s._put(db,'integration_decision',dict(fact_id=f,request_id=f,status='ACCEPTED',origin='EXPLICIT_REVIEW'))
    db.commit();return db

def proposal(db):
    q=p.prepare_followups(db,'program','d0')
    a,b=(q['claim_refs'][i][0] for i in ('d0','d1'))
    bk=next(k for k in q['scope_refs']['d0'] if k.startswith('B'))
    def ev(ref):return dict(ref=ref,quote=q['refs'][ref]['text'])
    d=dict(action='LINK',earlier_id='d0',later_id='d1',kind='OBSERVED_USAGE',time_basis='DISCLOSED_PROGRESS',reason='Same assistant; actual usage since launch, no cutoff inference',evidence=[ev(a),ev(b)],relative_progress=dict(earlier_scope=dict(ref=bk,quote='It helps customers with routine questions.'),later_scope=ev(b),sequence=ev(b),scope_reason='Both refer to the same customer assistant',sequence_reason='The subsequent claim explicitly says since launch'))
    return q,dict(request_id=q['request_id'],decisions=[d])

class RelativeContract(unittest.TestCase):
    def setUp(self):self.db=fixture()
    def tearDown(self):self.db.close()
    def test_native_journal_review_and_idempotency(self):
        db=self.db;q,r=proposal(db)
        self.assertEqual(q['version'],PRODUCT_FOLLOWUP_V2)
        self.assertIn('DISCLOSED_PROGRESS',str(j.wire_for(q,'fixture')['text']['format']))
        j.start_run(db,'fixture-run','fixture',1)
        send=Mock(return_value=dict(status='completed',raw=json.dumps(r),provider_response_id='fixture-not-paid'))
        row=j.submit(db,'fixture-run',q,send=send)
        self.assertEqual(row['status'],'PENDING_REVIEW',row['error'])
        self.assertEqual(db.execute('SELECT COUNT(*) FROM followup').fetchone()[0],0)
        self.assertEqual(j.approve(db,q['request_id'],reviewer='Explicit fixture source review'),'REVIEWED')
        self.assertEqual(j.approve(db,q['request_id'],reviewer='Explicit fixture source review'),'ALREADY_APPLIED')
        self.assertEqual(j.submit(db,'fixture-run',q,send=send)['status'],'APPLIED');send.assert_called_once()
        self.assertEqual(db.execute('SELECT time_basis FROM followup').fetchone()[0],'DISCLOSED_PROGRESS')
        self.assertIsNone(db.execute("SELECT measurement_end FROM detail WHERE id='d1'").fetchone()[0])
        self.assertEqual(j._get(db,q['request_id'])['receipt'],row['receipt'])
    def test_negative_scope_sequence_contract(self):
        for change in ('missing','wrong_scope','wrong_quote','wrong_sequence','wrong_kind','missing_date','other_basis','forged_context','ambiguous_context','incomplete'):
            with self.subTest(change=change),closing(fixture()) as db:
                if change=='missing_date':
                    db.execute("DELETE FROM anchor_alias WHERE raw_id='date'");db.commit()
                q,r=proposal(db);d=r['decisions'][0];x=d['relative_progress']
                if change=='missing':d.pop('relative_progress')
                if change=='wrong_scope':x['earlier_scope']=copy.deepcopy(x['later_scope'])
                if change=='wrong_quote':x['sequence']['quote']+=' bogus'
                if change=='wrong_sequence':x['sequence']=copy.deepcopy(d['evidence'][0])
                if change=='wrong_kind':d['kind']='REPORTED_METRIC_SERIES'
                if change=='other_basis':d['time_basis']='EVENT_TO_MEASUREMENT'
                if change=='forged_context':x['earlier_scope']['quote']='not in source'
                if change=='ambiguous_context':x['earlier_scope']['quote']=' '
                if change=='incomplete':r['decisions']=[]
                with self.assertRaises(ValueError):p.apply_reviewed_followups(db,q,r,reviewer='Fixture source review')
                self.assertEqual(db.execute('SELECT COUNT(*) FROM followup').fetchone()[0],0)
    def test_legacy_immutable_and_refuses_new_basis(self):
        db=self.db;q,r=proposal(db)
        with self.assertRaises(ValueError):validate('FOLLOWUP',r,version='semantic-resolution-2-followup-product1')
        old=p.prepare_followups(db,'program','d0',version='semantic-resolution-2-followup-product1')
        self.assertNotIn('DISCLOSED_PROGRESS',str(j.wire_for(old,'fixture')['text']['format']))
        self.assertEqual(j.fresh_request(db,old),old);self.assertEqual(j.fresh_request(db,q),q)
    def test_nonrelative_legacy_and_v2_dispositions(self):
        for version in ('semantic-resolution-2-followup-product1',PRODUCT_FOLLOWUP_V2):
            with self.subTest(version=version),closing(fixture()) as db:
                q=p.prepare_followups(db,'program','d0',version=version)
                e=[dict(ref=k,quote=q['refs'][k]['text']) for x in ('d0','d1') for k in q['claim_refs'][x]]
                r=dict(request_id=q['request_id'],decisions=[dict(earlier_id='d0',later_id='d1',action='DEFER',reason='Unresolved scope',evidence=e)])
                self.assertEqual(p.apply_reviewed_followups(db,q,r,reviewer='Fixture'),'REVIEWED')
    def test_stale_request_context(self):
        q,r=proposal(self.db)
        q['scope_refs']['d0'].append(q['claim_refs']['d1'][0]);q['request_id']=sr.digest({k:v for k,v in q.items() if k!='request_id'});r['request_id']=q['request_id']
        with self.assertRaisesRegex(ValueError,'Stale'):p.apply_reviewed_followups(self.db,q,r,reviewer='Fixture')

if __name__=='__main__':unittest.main()
