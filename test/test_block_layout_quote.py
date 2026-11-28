"""Whitespace-only binding, not model semantics. All dispatched responses in tests are fixtures."""
import copy,json,os,unittest,zipfile
from unittest.mock import patch
import semantic_group_plan as g
import semantic_product_decisions as d
import semantic_product_store as p
import semantic_product_quality as ql
from test_group_contract_v3 import ContractTests as Base,group_fixture,response

class LayoutQuoteTests(unittest.TestCase):
    def test_unique_whitespace_only(self):
        self.assertEqual(g.unique_block_layout_quote('prefix AI\nassistant\tserved 400 people. end','AI assistant served 400 people.'),'AI\nassistant\tserved 400 people.')
        for text,quote in [('AI\nassistant served 400','AI assistant served 500'),('AI\nassistant; AI\tassistant','AI assistant'),('AI-assistant','AI assistant'),('A\nB','A B C')]:
            with self.subTest(text=text,quote=quote):self.assertEqual(g.unique_block_layout_quote(text,quote),quote)
        self.assertEqual(g.unique_block_layout_quote('AI assistant','AI assistant'),'AI assistant')

class NativeLayoutQuoteTests(unittest.TestCase):
    setUp=Base.setUp
    read=Base.read
    def case(self):
        q=g.journal_request(self.q['batch'],g.V4);raw=group_fixture(q)
        packet=q['group']['packets'][0];ref=next(a for a in packet['refs'].values() if q['group']['refs'][a]['type']=='block');text=q['group']['refs'][ref]['text']
        self.assertIn('AI assistant',text)
        raw['new_groups'][0]['members'][0]['support'].append(dict(ref=ref,quote='AI\nassistant'))
        return q,raw,ref
    def test_native_recovery_and_quality_binding(self):
        q,raw,ref=self.case()
        with patch.object(g,'unique_block_layout_quote',side_effect=lambda text,quote:quote):
            row=d.submit(self.db,self.run,q,send=lambda w:response(w,raw))
        self.assertEqual((row['status'],row['error']),('VALIDATION_FAILED','Block quote must be unique'))
        result=d.check_proposal(self.db,q['request_id'])
        self.assertEqual(result['status'],'PENDING_REVIEW',result['error'])
        for k in ('receipt','wire','wire_sha','provider_id','request'):self.assertEqual(result[k],row[k])
        self.assertEqual(p.product_metrics(self.db)['details'],0)
        audit=json.loads(self.db.execute('SELECT payload FROM product_group_reference_audit WHERE request_id=?',(q['request_id'],)).fetchone()[0]);self.assertEqual(audit['prior_error'],row['error']);self.assertEqual(audit['expansions'][0]['kind'],'UNIQUE_WHITESPACE_ONLY_BLOCK_QUOTE')
        quality=ql.prepare(self.db,q['request_id']);self.assertEqual(quality['payload']['proposal']['new_groups'][0]['members'][0]['support'][-1]['quote'],'AI assistant')
        self.assertEqual(d.check_proposal(self.db,q['request_id'])['receipt'],row['receipt'])
        self.assertFalse(self.db.execute('PRAGMA foreign_key_check').fetchall())
    def test_no_change_to_counted_claim_or_wrong_ref(self):
        q,raw,ref=self.case();a=copy.deepcopy(raw);a['new_groups'][0]['members'][0]['claim'][0]['quote']='1200\nrequests'
        with self.assertRaises(ValueError):g.compile_plan(q['batch'],q['group'],a)
        a=copy.deepcopy(raw);a['new_groups'][0]['members'][0]['support'][-1]['ref']='not-in-packet'
        with self.assertRaises(ValueError):g.compile_plan(q['batch'],q['group'],a)
        a=copy.deepcopy(raw);a['new_groups'][0]['members'][0]['support'][-1]['quote']='AI\nassistanT'
        with self.assertRaisesRegex(ValueError,'Block quote must be unique'):g.compile_plan(q['batch'],q['group'],a)
    def test_v3_not_reinterpreted(self):
        q,raw,ref=self.case();old=g.journal_request(q['batch'],g.V3);raw['request_id']=old['request_id']
        with self.assertRaisesRegex(ValueError,'Block quote must be unique'):g.compile_plan(old['batch'],old['group'],raw)

class ActualReceipt(unittest.TestCase):
    @unittest.skipUnless(os.getenv('BANKAI_LAYOUT_QUOTE_RESULT'),'Exact result ZIP not supplied')
    def test_actual_receipt_and_unchanged_prior_group_projections(self):
        with zipfile.ZipFile(os.environ['BANKAI_LAYOUT_QUOTE_RESULT']) as z:
            self.assertIsNone(z.testzip());rows=json.loads(z.read('journal.json'))
        self.assertEqual(len(rows),15)
        for row in rows:
            q,raw,origin=d._response(row);self.assertEqual(origin,'PROVIDER')
            if q['stage']=='EVENT_GROUP' and row!=rows[-1] and row['status']=='APPLIED' and q['group']['version']==g.V4:
                with patch.object(g,'unique_block_layout_quote',side_effect=lambda text,quote:quote):prior=g.compile_plan(q['batch'],q['group'],raw)
                self.assertEqual(g.compile_plan(q['batch'],q['group'],raw),prior)
        self.assertEqual(rows[-1]['error'],'Block quote must be unique');raw0=copy.deepcopy(raw)
        with patch.object(g,'unique_block_layout_quote',side_effect=lambda text,quote:quote):
            with self.assertRaisesRegex(ValueError,rows[-1]['error']):g.compile_plan(q['batch'],q['group'],raw)
        result,changes=g.resolve_packet_aliases(q['group'],raw)
        self.assertEqual(len(changes),2);self.assertTrue(all(x['kind']=='UNIQUE_WHITESPACE_ONLY_BLOCK_QUOTE' for x in changes))
        compiled=g.compile_plan(q['batch'],q['group'],raw);self.assertEqual([x['action'] for x in compiled['decisions']],['DEFER','NEW_DETAIL','NEW_DETAIL','NEW_DETAIL']);self.assertEqual(raw,raw0)
        self.assertEqual(g.journal_wire(q,'gpt-6-luna'),json.loads(rows[-1]['wire']))
