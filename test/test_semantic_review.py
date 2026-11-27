"""Real corpus engineering checks; fixture decisions are not LLM quality."""
import json,tempfile,unittest,zipfile
from pathlib import Path
import semantic_review as q
ROOT=Path(__file__).resolve().parents[1]
class Quality(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base=q.u.verify_installed(ROOT);cls.sha=q.sha_file(ROOT/q.u.TARGET)
    def test_scope_inheritance_real_sources(self):
        with q.closing(q.copy_sources(ROOT)) as db:
            cards=[json.loads(r[0])['card'] for r in db.execute("SELECT payload FROM review_card WHERE bank='Bank_of_America' AND slot IN (187,201,226,227) ORDER BY slot")]
            self.assertEqual([c['scope'] for c in cards],['AI','DIGITAL','AI','UNVERIFIED'])
            self.assertIn('693 million',cards[1]['detail']['statement'])
            req=q.reconciliation_request(db,'Bank_of_America',cards);rows=req['payload']['claims']
            def ai(n,ref=None,parent=None,name='Erica customer assistant'):
                return dict(slot=n,status='AI',initiative=name,feature=None,direct_ref=ref,same_program_slot=parent,reason='Developer fixture from original evidence, not a model result')
            response=dict(assignments=[ai(1,rows[0]['claim'][0]),ai(2,parent=1),ai(3,rows[2]['scope_support'][0]),ai(4,parent=1,name='Employee assistant')])
            revised,ident,audit=q.reconcile(req,response)
            self.assertEqual([d['status'] for d in audit['decisions']],['AI','AI','AI','UNRESOLVED'])
            self.assertEqual(revised[1]['scope'],'UNVERIFIED');self.assertEqual(revised[1]['scope_support'],[])
            self.assertEqual(len(ident['groups']),1);self.assertEqual(revised[1]['detail'],cards[1]['detail'])
            q.drop_projection(db)
            rr=q.b.duplicate_decisions(revised,ident['groups'],dict(duplicates=[],distinct=[1,2,3],uncertain=[]))
            g=q.s.apply_grouping(db,dict(binding=dict(cards=revised),issuer='Bank_of_America'),dict(groups=rr['groups'],uncertain=[4]))
            self.assertEqual([d['status'] for d in g['dispositions']],['GROUPED','GROUPED','GROUPED','UNCERTAIN'])
            self.assertEqual(q.filtered(db,set())['details'],3);self.assertEqual(q.filtered(db,set())['initiatives'],1)
            response['assignments'][0]['direct_ref']=rows[1]['claim'][0]
            _,_,a=q.reconcile(req,response);self.assertEqual(a['decisions'][0]['status'],'UNRESOLVED');self.assertEqual(a['decisions'][1]['status'],'UNRESOLVED')
    def test_exclusion_binding_and_preflight(self):
        with q.closing(q.copy_sources(ROOT)) as db:
            for bank in sorted(q.u.BANKS):
                cards=[json.loads(r[0])['card'] for r in db.execute('SELECT payload FROM review_card WHERE bank=? ORDER BY slot',(bank,))]
                req=q.reconciliation_request(db,bank,cards);self.assertEqual(len(req['payload']['claims']),len(cards));self.assertLess(len(q.canonical(req['payload'])),360000)
                ids=[r[0] for r in db.execute("SELECT fact_id FROM review_fact WHERE bank=? AND status='EXCLUDE' ORDER BY fact_id LIMIT 2",(bank,))]
                req=q.excluded_request(db,bank,ids);rows=req['payload']['excerpts'];quote=rows[0]['original'][0]['quote']
                response=dict(decisions=[dict(slot=1,status='RECHECK',quote=quote,reason='fixture'),dict(slot=2,status='NO_AI_LEAD',quote='not in the original 8f6a4c9',reason='fixture')])
                result=q.audit_exclusions(req,response);self.assertEqual([r['status'] for r in result],['RECHECK','UNRESOLVED'])
            self.assertEqual(len(q.prior_edges(ROOT,self.base)),13)
    def test_previous_real_fargo_link_review(self):
        with q.closing(q.copy_sources(ROOT)) as db:
            cards=[json.loads(r[0])['card'] for r in db.execute("SELECT payload FROM review_card WHERE bank='Wells_Fargo' AND slot IN (2,7,111) ORDER BY slot")]
            req=q.reconciliation_request(db,'Wells_Fargo',cards)
            response=dict(assignments=[dict(slot=n,status='AI',initiative='Fargo',feature='Spanish-language support' if n<3 else None,direct_ref=req['payload']['claims'][n-1]['scope_support'][0],same_program_slot=None,reason='fixture only') for n in (1,2,3)])
            revised,ident,audit=q.reconcile(req,response);q.drop_projection(db)
            rr=q.b.duplicate_decisions(revised,ident['groups'],dict(duplicates=[],distinct=[1,2,3],uncertain=[]))
            g=q.s.apply_grouping(db,dict(binding=dict(cards=revised),issuer='Wells_Fargo'),dict(groups=rr['groups'],uncertain=[]))
            self.assertTrue(all(x['status']=='GROUPED' for x in g['dispositions']),g)
            ids=[x['detail_id'] for x in g['dispositions'][:2]];iid=g['dispositions'][0]['initiative_id']
            req=q.s.report_track_request(db,'Wells_Fargo',[iid],eligible_detail_ids=ids)
            self.assertEqual(set(req['binding']['detail_ids']),set(ids))
            prior=q.prior_for_request(db,req,q.prior_edges(ROOT,self.base));self.assertTrue(any(x['kind']=='FEATURE_PROGRESS' for x in prior),prior)
            # Reuse the actual historical paid Spanish-link response, not a new fabricated answer.
            with zipfile.ZipFile(ROOT/q.u.c.EVIDENCE/'BankAI_Bank_Scale_Results.zip') as z:
                proposals=[]
                for name in z.namelist():
                    if name.startswith('receipts/') and name.endswith('.json'):
                        raw=json.loads(json.loads(z.read(name))['provider']['raw'])
                        proposals.extend(x for x in raw.get('links',[]) if x['kind']=='FEATURE_PROGRESS' and 'Spanish' in x['reason'])
            self.assertEqual(len(proposals),1);x=proposals[0];x.update(earlier=req['binding']['detail_ids'].index(ids[0])+1,later=req['binding']['detail_ids'].index(ids[1])+1,earlier_scope_quote=None,later_scope_quote=None,scope_reason=None)
            t=q.s.apply_tracking(db,req,dict(links=[x],no_link=[]));self.assertEqual(t['links'][0]['status'],'LINKED',t)
            self.assertEqual(q.filtered(db,{ids[1]})['links'],0)
    def test_full_mock_flow_and_repeat(self):
        calls=[]
        def send(wire):
            data=json.loads(wire['input']);stage=wire['text']['format']['name'].removeprefix('bankai_source_');calls.append(stage)
            if stage=='exclusion_audit':
                response=dict(decisions=[dict(slot=x['slot'],status='NO_AI_LEAD',quote=x['original'][0]['quote'],reason='fixture only') for x in data['excerpts']])
            elif stage=='read_bound':
                response=dict(readings=[dict(slot=x['slot'],disposition='EXCLUDE',reason='fixture only',basis=[dict(ref=x['original'][0]['ref'],quote=x['original'][0]['text'])],claims=[]) for x in data['cards']])
            elif stage=='ai_reconcile':
                entries=[];direct=None
                if data['bank']=='Bank_of_America':direct=next(x for x in data['claims'] if x['detail']['statement']=='The bank deployed the AI agent Erica in 2018.')
                for x in data['claims']:
                    n=x['slot'];row=dict(slot=n,status='NOT_AI',initiative=None,feature=None,direct_ref=None,same_program_slot=None,reason='fixture only')
                    if direct is not None and (n==direct['slot'] or 'Erica was interacted with more than 693 million times' in x['detail']['statement']):row.update(status='AI',initiative='Fixture customer Erica',direct_ref=direct['claim'][0] if n==direct['slot'] else None,same_program_slot=None if n==direct['slot'] else direct['slot'])
                    entries.append(row)
                response=dict(assignments=entries)
            elif stage=='dedup':response=dict(duplicates=[],distinct=[x['slot'] for x in data['claims']],uncertain=[])
            elif stage=='track_report':response=dict(links=[],no_link=[dict(slot=x['slot'],reason='fixture only') for x in data['details']])
            else:raise AssertionError(stage)
            return dict(status='completed',raw=json.dumps(response),provider_response_id='quality-fixture-'+str(len(calls)),reported_model='fixture',usage=dict(input_tokens=1,output_tokens=1,total_tokens=2),seconds=0)
        with tempfile.TemporaryDirectory() as td:
            out=Path(td)/q.OUT;result=q.run(ROOT,out,'fixture',send,100)
            with zipfile.ZipFile(result) as z:
                self.assertIsNone(z.testzip());r=json.loads(z.read('summary.json'))
            self.assertEqual(r['status'],'QUALITY_PROPOSALS_PROCESSED_NOT_APPROVED',r.get('error'))
            self.assertEqual(len(r['history']),283);self.assertEqual(len(r['banks']),4);self.assertEqual(sum(len(b['exclusion_audit']) for b in r['banks']),336);self.assertEqual(sum(len(b['retry_fact_ids']) for b in r['banks']),80);self.assertEqual(calls.count('ai_reconcile'),4)
            self.assertEqual(r['metrics_excluding_pending']['details'],2)
            n=len(calls);self.assertEqual(q.run(ROOT,out,'fixture',send,100),result);self.assertEqual(len(calls),n)
        self.assertEqual(q.sha_file(ROOT/q.u.TARGET),self.sha)
if __name__=='__main__':unittest.main()
