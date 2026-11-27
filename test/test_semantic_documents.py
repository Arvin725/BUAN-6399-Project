import json, tempfile, shutil, unittest, zipfile, sqlite3
from pathlib import Path
from unittest.mock import Mock
from contextlib import closing
import semantic_documents as d
import semantic_incremental as i
ROOT=Path(__file__).resolve().parents[1]

class Documents(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.baseline=i.historical(ROOT)
        cls.history=staticmethod(lambda root:cls.baseline)
        cls.source,cls.report,cls.receipts=d.recover(ROOT,cls.history)
    def seed(self,root):
        p=root/d.EVIDENCE/d.REFINED;p.parent.mkdir(parents=True);shutil.copyfile(ROOT/d.EVIDENCE/d.REFINED,p)
        d.install_result(root,p,self.source,self.report,self.receipts)
    def fake(self,wire):
        payload=json.loads(wire['input']);rows=[]
        if 'blocks' in payload:
            for b in payload['blocks']:
                t=b['text'];detail=dict(kind='ADOPTION',modality='OBSERVED',statement=t,event_when=None,measurement_start=None,measurement_end=None,observation_when=None,measurement_basis=None,cumulative_since=None,period_grain=None,population='customers',metric='users',metric_definition='users of this assistant',unit='customers',value=None)
                claim=[dict(scope='AI',initiative='Fargo',feature=None,reason='fixture only',claim_quote=t,scope_quotes=[t],detail=detail)]
                rows.append(dict(slot=b['slot'],disposition='KEEP',basis=t,reason='fixture only',claims=claim))
            answer=dict(blocks=rows)
        else:
            answer=dict(decisions=[dict(slot=b['slot'],verdict='DEFER',left_concrete='UNCERTAIN',right_concrete='UNCERTAIN',left_quote=b['left']['evidence'][0]['quote'],right_quote=b['right']['evidence'][0]['quote'],reason='fixture only') for b in payload['pairs']])
        return dict(status='completed',provider_response_id='fixture_'+i.digest(wire),reported_model='fixture',raw=json.dumps(answer),usage=dict(input_tokens=1,output_tokens=1,total_tokens=2),seconds=0)
    def test_actual_paid_recovery_and_idempotent_install(self):
        self.assertEqual(len(self.receipts),20);self.assertEqual(len(self.report['cards']),6);self.assertEqual(len(self.report['recovered_ids']),2)
        c=[v for v in self.report['cards'] if v['id'] in self.report['recovered_ids']];self.assertTrue(all('Spanish-speaking' in v['detail']['population'] for v in c));self.assertEqual(len(self.report['pending_recovery_requests']),2)
        self.assertTrue(any('will offer Spanish-language' in v['statement'] for v in self.report['recovery_historical_endpoints'].values()))
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);self.seed(root);self.assertFalse(d.install_result(root,root/d.EVIDENCE/d.REFINED,self.source,self.report,self.receipts));hist,old,known,_=d.combined_history(root,self.history);self.assertEqual(len(hist),386);self.assertIn(self.source['document'],known);self.assertTrue(set(self.report['recovered_ids'])<=old.keys())
            with closing(sqlite3.connect(d.database(root))) as db:self.assertEqual(db.execute('PRAGMA integrity_check').fetchone(),('ok',))
    def test_two_documents_and_no_resend(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);self.seed(root);send=Mock(side_effect=self.fake)
            p=root/'one.txt';p.write_text('Fargo is an AI assistant with ten customer users.',encoding='utf-8');a=d.ingest(root,p,'Wells_Fargo',None,None,'fixture',40,send,history_loader=self.history);self.assertEqual(a['status'],'SAVED_PROPOSALS');n=send.call_count
            self.assertEqual(d.ingest(root,p,'Wells_Fargo',None,None,'fixture',40,send,history_loader=self.history)['status'],'ALREADY_PRESENT');self.assertEqual(n,send.call_count)
            p2=root/'two.txt';p2.write_text('Fargo is an AI assistant with more than ten customer users.',encoding='utf-8');a2=d.ingest(root,p2,'Wells_Fargo',None,None,'fixture',40,send,history_loader=self.history);self.assertEqual(a2['status'],'SAVED_PROPOSALS');docs=d.list_documents(root);self.assertEqual(len(docs),3)
            a1=next(x for x in docs if x['sha']==a['source_sha']);a2=next(x for x in docs if x['sha']==a2['source_sha']);self.assertTrue(set(c['id'] for c in a1['report']['cards'])&set(a2['report']['historical_endpoints']))
    def test_pending_reuses_only_relations(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);self.seed(root);send=Mock(side_effect=self.fake);a=d.review_pending(root,self.source['document'],'fixture',2,send,history_loader=self.history);self.assertEqual(a['status'],'SAVED_PROPOSALS');self.assertEqual(send.call_count,2);self.assertTrue(all('pairs' in json.loads(x.args[0]['input']) for x in send.call_args_list));self.assertEqual(d.review_pending(root,self.source['document'],'fixture',2,send,history_loader=self.history)['status'],'ALREADY_PRESENT');self.assertEqual(send.call_count,2);self.assertEqual(len(d.combined_history(root,self.history)[0]),388)
    def test_ambiguous_scope_stays_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'fixture.txt';p.write_text('Alpha AI and Alpha AI each serve different customers.',encoding='utf-8');source=i.parse_file(p,'Wells_Fargo');q=i.read_plan(source)[0];ans=json.loads(self.fake(i.p.old.wire_for(q,'fixture'))['raw']);ans['blocks'][0]['claims'][0]['scope_quotes']=['Alpha AI'];cc,dd=i.evaluate_read(source,q,ans);self.assertFalse(cc);self.assertEqual(dd[0]['status'],'PARTIAL')
    def test_unknown_dispatch_not_repeated(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);self.seed(root);send=Mock(side_effect=RuntimeError('network'));p=root/'unknown.txt';p.write_text('Some AI tool.',encoding='utf-8');a=d.ingest(root,p,'Wells_Fargo',None,None,'fixture',40,send,history_loader=self.history);self.assertEqual(a['status'],'UNKNOWN_DISPATCH');self.assertEqual(d.ingest(root,p,'Wells_Fargo',None,None,'fixture',40,send,history_loader=self.history)['status'],'UNKNOWN_DISPATCH');self.assertEqual(send.call_count,1)
