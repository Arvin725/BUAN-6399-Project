import copy, json, sqlite3, tempfile, unittest, zipfile
from pathlib import Path
from contextlib import closing
from unittest.mock import Mock
import semantic_incremental as i
ROOT=Path(__file__).resolve().parents[1]

class Incremental(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hist,cls.old,cls.docs,cls.base=i.historical(ROOT)
        cls.history=staticmethod(lambda root:(cls.hist,cls.old,cls.docs,cls.base))
    def test_actual_source_and_history(self):
        self.assertEqual((len(self.hist),len(self.docs)),(366,25))
        self.assertGreaterEqual(len(self.old),182)
        # Genuine, previously supplemental filing: validate full parsed block coverage,
        # without pretending that this is a fresh model analysis.
        path=ROOT/'output/research/periodic_acquisition/filings/US_Bancorp_0000036104-26-000011.html'
        source=i.parse_file(path,'US_Bancorp');self.assertNotIn(source['document'],self.docs)
        qs=i.read_plan(source)
        self.assertEqual([x for q in qs for x in q['binding']['blocks']],[x['id'] for x in source['blocks']])
        self.assertTrue(any('artificial intelligence tools' in b['text'].lower() for b in source['blocks']))
    def fixture(self,root):
        # Artificial test file, not a new public source or a real LLM result.
        path=root/'fixture.txt';path.write_text('March 26, 2026\n\nFargo, the AI virtual assistant, processed 1 billion customer interactions since launch.\n\nOther companies may invest in AI.',encoding='utf-8');return path
    def read_response(self,wire):
        payload=json.loads(wire['input']);rows=[]
        for b in payload['blocks']:
            t=b['text'];claim=[]
            if '1 billion' in t:
                d=dict(kind='ADOPTION',modality='OBSERVED',statement=t,event_when=None,measurement_start=None,measurement_end=None,observation_when=None,measurement_basis='CUMULATIVE',cumulative_since=None,period_grain=None,population='customers',metric='interactions',metric_definition='since launch',unit='billion interactions',value='1')
                claim=[dict(scope='AI',initiative='Fargo',feature=None,reason='Test fixture',claim_quote=t,scope_quotes=[t],detail=d)]
            rows.append(dict(slot=b['slot'],disposition='KEEP' if claim else 'EXCLUDE',basis=t,reason='Test fixture',claims=claim))
        return dict(blocks=rows)
    def fake(self,wire):
        payload=json.loads(wire['input'])
        if 'blocks' in payload:answer=self.read_response(wire)
        else:
            answer=dict(decisions=[dict(slot=x['slot'],verdict='DEFER',left_concrete='UNCERTAIN',right_concrete='UNCERTAIN',left_quote=x['left']['evidence'][0]['quote'],right_quote=x['right']['evidence'][0]['quote'],reason='Test fixture only') for x in payload['pairs']])
        return dict(status='completed',provider_response_id='fixture_'+i.digest(wire),reported_model='fixture',raw=json.dumps(answer),usage=dict(input_tokens=1,output_tokens=1,total_tokens=2),seconds=0)
    def test_full_journal_projection_and_no_resend(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);path=self.fixture(root);send=Mock(side_effect=self.fake)
            z=i.run(root,path,'Wells_Fargo','2026-03-26',None,'fixture',send,20,history_loader=self.history)
            with zipfile.ZipFile(z) as f:
                self.assertIsNone(f.testzip());summary=json.loads(f.read('summary.json'));self.assertEqual(summary['status'],'NEW_DOCUMENT_PROPOSALS_NOT_APPROVED');self.assertEqual(len(summary['cards']),1);self.assertEqual(len(summary['read_decisions']),3);self.assertTrue(summary['pairs']);self.assertTrue(any('Fargo' in x['name'] for x in summary['historical_endpoints'].values()));self.assertEqual(f.read('original.txt'),path.read_bytes());self.assertIn('integration.sqlite3',f.namelist())
            with closing(sqlite3.connect(root/i.OUT/'integration.sqlite3')) as db:
                self.assertEqual(db.execute('PRAGMA integrity_check').fetchone(),('ok',));self.assertEqual(db.execute("SELECT COUNT(*) FROM endpoint WHERE origin='NEW'").fetchone(),(1,));self.assertEqual(db.execute('SELECT count(*) FROM source_block').fetchone(),(3,))
            n=send.call_count;i.run(root,path,'Wells_Fargo','2026-03-26',None,'fixture',send,20,history_loader=self.history);self.assertEqual(send.call_count,n)
    def test_source_binding_and_negative_pairs(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);path=self.fixture(root);source=i.parse_file(path,'Wells_Fargo','2026-03-26');q=i.read_plan(source)[0];wire=i.p.old.wire_for(q,'fixture');ans=self.read_response(wire)
            cards,dec=i.evaluate_read(source,q,ans);self.assertEqual(len(cards),1)
            bad=copy.deepcopy(ans);bad['blocks'][1]['basis']='Other companies may invest in AI.';self.assertEqual(i.evaluate_read(source,q,bad)[1][1]['status'],'UNRESOLVED')
            bad=copy.deepcopy(ans);bad['blocks'][1]['claims'][0]['detail']['value']='999';self.assertEqual(i.evaluate_read(source,q,bad)[1][1]['status'],'PARTIAL')
            pool,rows,qs=i.pair_plan(cards,self.old);self.assertTrue(rows);q=qs[0];packet=q['payload']['pairs'][0];x=dict(slot=1,verdict='DETAIL_FOLLOWUP',left_concrete='YES',right_concrete='YES',left_quote=packet['left']['evidence'][0]['quote'],right_quote=packet['right']['evidence'][0]['quote'],reason='Fixture only');bad=copy.deepcopy(q);bad['binding']['candidates'][0]['ordered']=False;self.assertEqual(i.evaluate_pairs(bad,dict(decisions=[x]))[0]['status'],'UNRESOLVED')
            x['verdict']='SAME_EVENT';x['left_quote']='not in original';self.assertEqual(i.evaluate_pairs(q,dict(decisions=[x]))[0]['status'],'UNRESOLVED')
            self.assertRaises(ValueError,i.parse_file,path,'Wells_Fargo','2026-03-27')
            # Mixed reporting years are not known publication chronology.
            self.assertFalse(i.ordered(dict(evidence=[dict(fiscal_year=2025,publication=None)]),cards[0])[2])
            earlier=next(v for v in self.old.values() if v['bank']=='Wells_Fargo' and 'will offer Spanish-language' in v['statement']);self.assertTrue(i.ordered(earlier,cards[0])[2])
    def test_unknown_dispatch_and_existing_document(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);path=self.fixture(root);send=Mock(side_effect=RuntimeError('network'))
            z=i.run(root,path,'Wells_Fargo','2026-03-26',None,'fixture',send,20,history_loader=self.history)
            with zipfile.ZipFile(z) as f:self.assertEqual(json.loads(f.read('summary.json'))['status'],'UNKNOWN_DISPATCH')
            i.run(root,path,'Wells_Fargo','2026-03-26',None,'fixture',send,20,history_loader=self.history);self.assertEqual(send.call_count,1)
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);path=ROOT/'data/Wells_Fargo/Wells_Fargo_2025_Annual_Report.pdf';send=Mock();self.assertRaises(ValueError,i.run,root,path,'Wells_Fargo',None,None,'fixture',send,20,history_loader=self.history);send.assert_not_called()
    def test_real_pdf_reconstruction_and_recovery(self):
        prior=ROOT/i.p.old.EVIDENCE/i.PRIOR
        with zipfile.ZipFile(prior) as z,tempfile.TemporaryDirectory() as t:
            root=Path(t);cfg=json.loads(z.read('run.json'));path=root/cfg['source_name'];path.write_bytes(z.read('original.pdf'))
            source=i.parse_file(path,cfg['bank'],cfg['published'],cfg['url'])
            raw={b['id']:b for b in source['raw_blocks']};covered=[]
            for b in source['blocks']:
                if b.get('parts'):
                    for part in b['parts']:
                        covered.append(part['block_id']);self.assertEqual(b['text'][part['start']:part['end']],raw[part['block_id']]['text'])
                else:covered.append(b['id'])
            self.assertEqual(covered,list(raw));old,added=i.verify_prior(prior,ROOT,source,self.hist,self.base,path);self.assertEqual(len(added),13)
            target=next(b for b in source['blocks'] if '3 million Spanish' in b['text']);self.assertIn('160 million',target['text']);self.assertEqual(len(target['parts']),2)
            q=i.read_plan(source,{target['id']})[0];text=q['payload']['blocks'][0]['text'];quote=text[text.index('More than 3 million'):text.index(', reinforcing')]
            # Developer fixture from actual source; never included as model answer.
            detail=dict(kind='ADOPTION',modality='OBSERVED',statement='More than 3 million Spanish-speaking customers used Fargo.',event_when=None,measurement_start=None,measurement_end=None,observation_when=None,measurement_basis='CUMULATIVE',cumulative_since=None,period_grain=None,population='Spanish-speaking customers',metric='users',metric_definition='Spanish-speaking customers who used Fargo',unit='customers',value='3 million')
            claim=dict(scope='UNVERIFIED',initiative='Fargo',feature='Spanish-language capabilities',reason='Developer fixture',claim_quote=quote,scope_quotes=[quote],detail=detail)
            response=dict(blocks=[dict(slot=1,disposition='KEEP',basis=text,reason='Developer fixture',claims=[claim])]);cards,dec=i.evaluate_read(source,q,response)
            self.assertEqual(len(cards),1,dec);self.assertEqual(len(cards[0]['evidence'][0]['source_parts']),2)
            _,pairs,_=i.pair_plan(cards,self.old);endpoints={p[k] for p in pairs for k in ('left','right')}
            earlier=next(v for v in self.old.values() if 'will offer Spanish-language' in v['statement']);self.assertIn(earlier['id'],endpoints)
            def send(wire):
                payload=json.loads(wire['input'])['payload'] if 'payload' in json.loads(wire['input']) else json.loads(wire['input'])
                if 'blocks' in payload:
                    rows=[]
                    for b in payload['blocks']:
                        rows.append(dict(slot=b['slot'],disposition='KEEP' if b['text']==text else 'EXCLUDE',basis=b['text'],reason='Fixture only',claims=[claim] if b['text']==text else []))
                    answer=dict(blocks=rows)
                else:answer=dict(decisions=[dict(slot=x['slot'],verdict='DEFER',left_concrete='UNCERTAIN',right_concrete='UNCERTAIN',left_quote=x['left']['evidence'][0]['quote'],right_quote=x['right']['evidence'][0]['quote'],reason='Fixture only') for x in payload['pairs']])
                return dict(status='completed',provider_response_id='fixture_'+i.digest(wire),reported_model='fixture',raw=json.dumps(answer),usage=dict(input_tokens=1,output_tokens=1,total_tokens=2),seconds=0)
            mock=Mock(side_effect=send);result=i.run(root,path,cfg['bank'],cfg['published'],cfg['url'],'fixture',mock,20,history_loader=self.history,prior=prior)
            with zipfile.ZipFile(result) as z2:
                new=json.loads(z2.read('summary.json'));self.assertEqual(new['status'],'NEW_DOCUMENT_PROPOSALS_NOT_APPROVED',new.get('error'));self.assertEqual(len(new['history']),379);self.assertEqual(len(new['read_decisions']),len(source['blocks']));self.assertTrue(any('Spanish-speaking customers' in c['statement'] for c in new['cards']))
            n=mock.call_count;i.run(root,path,cfg['bank'],cfg['published'],cfg['url'],'fixture',mock,20,history_loader=self.history,prior=prior);self.assertEqual(mock.call_count,n)

if __name__=='__main__':unittest.main()
