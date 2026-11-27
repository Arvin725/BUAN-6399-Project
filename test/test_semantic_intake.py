"""Regression on verified source spans and receipts; fixtures are NOT LLM results."""
from pathlib import Path
from contextlib import closing
import copy,json,tempfile,unittest,zipfile
from unittest.mock import patch
from initiative_store import open_store,import_snapshot,metrics,add_followup,_row
import semantic_intake as s
import semantic_intake_pilot as p
ROOT=Path(__file__).resolve().parents[1]
FLEX=['r2f_8800a3c989240a814926','r2f_09ad2fa4dd580ab7ea3b','r2f_092199278edd80abcdfa']

def fixture_claim(q,slot,name,scope,detail=None):
    f=next(f for f in q['payload']['facts'] if f['slot']==slot)
    ref=next(r for r in q['payload']['references'] if r['ref']==f['original_refs'][0])
    ev=dict(ref=ref['ref'],quote=ref['text'])
    return dict(scope=scope,initiative=name,feature=None,reason='Source-based engineering fixture',scope_support=[ev],claim_support=[ev],context=[],detail=detail or dict(kind='DEPLOYMENT',modality='OBSERVED',statement=ref['text']))

def reading(slot,claims):return dict(slot=slot,disposition='KEEP',reason='Fixture',claims=claims)
def group(name,members):return dict(name=name,reason='Fixture',features=[dict(name=None,details=[dict(members=members,reason='Same source-supported event')])])

class SourceFirst(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base=open_store();cls.imp=import_snapshot(cls.base,ROOT)
    @classmethod
    def tearDownClass(cls):cls.base.close()
    def setUp(self):self.db=open_store();self.base.backup(self.db)
    def tearDown(self):self.db.close()
    def test_six_history_and_no_database_ids_on_wire(self):
        self.assertEqual(len(p.historical_receipts(ROOT)),6)
        for ids in p.SAMPLES:
            q=s.read_request(self.db,ids);wire=p.wire_for(q,'gpt-6-luna')
            self.assertNotIn('fact_id',wire['input']);self.assertNotIn('local:',wire['input']);self.assertNotIn('raw_identity',wire['input']);self.assertNotIn('binding',wire['input']);self.assertNotIn('registry',wire['input'])
            self.assertEqual(s.digest({k:v for k,v in q.items() if k!='request_id'}),s.digest({k:v for k,v in json.loads(json.dumps(q)).items() if k!='request_id'}))
    def test_bad_old_split_does_not_block_next_fact(self):
        q=s.read_request(self.db,FLEX)
        with zipfile.ZipFile(ROOT/p.EVIDENCE/'BankAI_Semantic_Pairing_Results.zip') as z:
            prior=json.loads(json.loads(z.read('receipts/06.json'))['provider']['raw'])['decisions'][0]
        c=fixture_claim(q,1,'Flex Loan','DIGITAL',prior['parts'][0]['detail']);d=copy.deepcopy(c);d['detail']=prior['parts'][1]['detail']
        # The real paid response claimed a separate outcome with the same original launch span.
        self.assertEqual(prior['parts'][0]['claim'],prior['parts'][1]['claim'])
        r=s.validate_readings(self.db,q,dict(readings=[reading(1,[c,d]),reading(2,[fixture_claim(q,2,'Flex Loan','DIGITAL')]),dict(slot=3,disposition='EXCLUDE',reason='General capabilities not a concrete initiative',claims=[])]))
        self.assertEqual([x['status'] for x in r['dispositions']],['QUARANTINED','KEEP','EXCLUDE']);self.assertEqual(len(r['cards']),1)
    def test_duplicate_digital_scope_and_bad_group(self):
        q=s.read_request(self.db,FLEX);c=[fixture_claim(q,i,'Flex Loan','DIGITAL') for i in (1,2)]
        r=s.validate_readings(self.db,q,dict(readings=[reading(1,[c[0]]),reading(2,[c[1]]),dict(slot=3,disposition='UNCERTAIN',reason='No concrete initiative',claims=[])]))
        g=s.group_request(self.db,r['cards']);z=s.apply_grouping(self.db,g,dict(groups=[group('Flex Loan',[1,2])],uncertain=[]))
        self.assertEqual([x['status'] for x in z['dispositions']],['GROUPED']*2)
        self.assertEqual(metrics(self.db)['details'],0);self.assertEqual(metrics(self.db,scope='DIGITAL')['details'],1)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM detail_evidence').fetchone()[0],2)
        t=s.track_request(self.db,'Wells_Fargo');self.assertEqual(len(t['binding']['detail_ids']),1)
        z=s.apply_tracking(self.db,t,dict(links=[],no_link=[dict(slot=1,reason='Repeated launch is not later progress')]))
        self.assertEqual(z['dispositions'][0]['status'],'NO_SUPPORTED_LINK_IN_SAMPLE')
    def test_overlap_and_outside_anchor_rejected(self):
        q=s.read_request(self.db,FLEX[:2]);c=fixture_claim(q,1,'Flex Loan','DIGITAL');c['claim_support'][0]['ref']=q['payload']['facts'][1]['original_refs'][0]
        r=s.validate_readings(self.db,q,dict(readings=[reading(1,[c]),reading(2,[fixture_claim(q,2,'Flex Loan','DIGITAL')])]))
        self.assertEqual([x['status'] for x in r['dispositions']],['QUARANTINED','KEEP'])
    def test_new_group_with_conflicting_quantities_quarantines_only_detail(self):
        q=s.read_request(self.db,FLEX[:2]);c=[fixture_claim(q,i,'Flex Loan','DIGITAL') for i in (1,2)]
        r=s.validate_readings(self.db,q,dict(readings=[reading(1,[c[0]]),reading(2,[c[1]])]));cards=r['cards'];cards[1]['detail']['event_start']='2023-01-01';cards[1]['detail']['event_end']='2023-12-31'
        # Duplicate membership is rejected, no silent new detail or double count.
        g=s.group_request(self.db,cards);z=s.apply_grouping(self.db,g,dict(groups=[group('Flex Loan',[1,2]),group('Other',[2])],uncertain=[]));self.assertTrue(all(x['status']=='QUARANTINED' for x in z['dispositions']))
        self.assertEqual(metrics(self.db,scope='DIGITAL')['details'],0)
    def test_fixture_run_and_no_repeat_and_retired_cleanup(self):
        calls=[]
        def fake(wire):
            stage=wire['text']['format']['name'];payload=json.loads(wire['input']);calls.append(stage)
            if stage.endswith('_read'):
                # All excluded deliberately: proves complete bookkeeping and no empty group requests.
                response=dict(readings=[dict(slot=f['slot'],disposition='EXCLUDE',reason='Fixture only',claims=[]) for f in payload['facts']])
            else:raise AssertionError('No group request for zero accepted cards')
            return dict(status='completed',raw=json.dumps(response),provider_response_id='fixture-'+str(len(calls)),reported_model='fixture',usage=dict(input_tokens=1,output_tokens=1,total_tokens=2),seconds=0)
        def imp(db,root):self.base.backup(db);return self.imp
        with tempfile.TemporaryDirectory() as temp,patch.object(p,'import_snapshot',imp):
            out=Path(temp)/p.OUT;result=p.run(ROOT,out,'fixture',fake)
            self.assertEqual(len(calls),2);summary=p.read(out/'summary.json');self.assertEqual(summary['status'],'COMPLETED');self.assertEqual(sum(len(b['reading']['dispositions']) for b in summary['banks']),24)
            self.assertEqual(p.run(ROOT,out,'fixture',lambda x:self.fail('Resent')),result)
        import shutil
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);shutil.copytree(ROOT/p.EVIDENCE,root/p.EVIDENCE)
            name='BankAI_Semantic_Pairing_Results.zip';shutil.copyfile(root/p.EVIDENCE/name,root/name)
            folder=root/Path(name).stem;folder.mkdir()
            with zipfile.ZipFile(root/name) as z:z.extractall(folder)
            lock=root/('.'+folder.name+'.lock');lock.write_bytes(b'0')
            p.archive_retired(root);self.assertFalse(lock.exists());self.assertFalse(folder.exists());self.assertFalse((root/name).exists());self.assertEqual(len(list((root/'BankAI_Archive').rglob(name))),1)
            self.assertEqual(len(p.historical_receipts(root)),6)

    def test_full_six_call_pipeline(self):
        calls=[]
        def fake(wire):
            stage=wire['text']['format']['name'];payload=json.loads(wire['input']);calls.append(stage)
            if stage.endswith('_read'):
                slot=7 if payload['bank']=='Wells_Fargo' else 1
                fact=next(f for f in payload['facts'] if f['slot']==slot)
                ref=next(r for r in payload['references'] if r['ref']==fact['original_refs'][0]);ev=dict(ref=ref['ref'],quote=ref['text'])
                c=dict(scope='AI' if slot==7 else 'DIGITAL',initiative='Fargo' if slot==7 else 'Cloud migration',feature=None,reason='Fixture from actual anchor',scope_support=[ev],claim_support=[ev],context=[],detail=dict(kind='DEPLOYMENT',modality='OBSERVED',statement=ref['text']))
                response=dict(readings=[reading(f['slot'],[c]) if f['slot']==slot else dict(slot=f['slot'],disposition='UNCERTAIN',reason='Not assessed in engineering fixture',claims=[]) for f in payload['facts']])
            elif stage.endswith('_group'):
                response=dict(groups=[group(payload['claims'][0]['initiative'],[1])],uncertain=[])
            elif stage.endswith('_track'):
                response=dict(links=[],no_link=[dict(slot=1,reason='Only one detail in fixture')])
            else:raise AssertionError(stage)
            return dict(status='completed',raw=json.dumps(response),provider_response_id='full-fixture-'+str(len(calls)),reported_model='fixture',usage=dict(input_tokens=1,output_tokens=1,total_tokens=2),seconds=0)
        def imp(db,root):self.base.backup(db);return self.imp
        with tempfile.TemporaryDirectory() as temp,patch.object(p,'import_snapshot',imp):
            out=Path(temp)/p.OUT;p.run(ROOT,out,'fixture',fake)
            summary=p.read(out/'summary.json');self.assertEqual(summary['status'],'COMPLETED');self.assertEqual(len(calls),6)
            self.assertEqual(summary['metrics']['AI']['details'],1);self.assertEqual(summary['metrics']['DIGITAL']['details'],1)
    def test_disclosed_progress_is_not_metric_growth(self):
        fids=['r2f_87c2e9a3aeb655e36423','r2f_4187ffa60911a2f6fa6f']
        q=s.read_request(self.db,fids)
        c=fixture_claim(q,1,'CashPro Chat','AI',dict(kind='DEPLOYMENT',modality='OBSERVED',statement='CashPro Chat includes Erica AI and ML capabilities',population='CashPro clients'))
        d=fixture_claim(q,2,'CashPro Chat','AI',dict(kind='OPERATIONAL_VALUE',modality='OBSERVED',statement='CashPro Chat Q3 2025 containment rate 43%',population='CashPro clients',metric='Containment rate',unit='percent',value='43%',measurement_basis='PERIOD',measurement_grain='QUARTER',measurement_start='2025-07-01',measurement_end='2025-09-30'))
        # Direct source context: the 2025 disclosure heading identifies Chat.
        f=q['payload']['facts'][1]
        match=next(r for r in q['payload']['references'] if r['ref'] in f['context_refs'] and 'CashPro Chat' in r['text'])
        d['scope_support']=[dict(ref=match['ref'],quote=match['text'])];d['context']=d['scope_support']
        r=s.validate_readings(self.db,q,dict(readings=[reading(1,[c]),reading(2,[d])]))
        self.assertEqual([x['status'] for x in r['dispositions']],['KEEP','KEEP'])
        g=s.group_request(self.db,r['cards']);gout=s.apply_grouping(self.db,g,dict(groups=[dict(name='CashPro Chat',reason='Same Chat function in 2023 and 2025 press releases',features=[dict(name=None,details=[dict(members=[1],reason='Integration'),dict(members=[2],reason='Reported containment')])])],uncertain=[]))
        self.assertEqual([x['status'] for x in gout['dispositions']],['GROUPED','GROUPED'])
        t=s.track_request(self.db,'Bank_of_America');a,b=(gout['dispositions'][i]['detail_id'] for i in (0,1));slots={d:i for i,d in enumerate(t['binding']['detail_ids'],1)}
        link=dict(earlier=slots[a],later=slots[b],kind='REPORTED_BENEFIT',time_basis='DISCLOSED_PROGRESS',reason='Later disclosed observed containment after AI integration, not growth or causal effect')
        z=s.apply_tracking(self.db,t,dict(links=[link],no_link=[dict(slot=slots[b],reason='No later evidence in this fixture')]))
        self.assertEqual(z['links'][0]['status'],'LINKED');self.assertEqual(metrics(self.db)['followed_details'],1)
        link.update(kind='REPORTED_METRIC_SERIES',time_basis='OBSERVATION_INTERVAL');z=s.apply_tracking(self.db,t,dict(links=[link],no_link=[]));self.assertEqual(z['links'][0]['status'],'QUARANTINED')

    def test_unverified_scope_can_join_only_source_supported_identity(self):
        # Later disclosure of Erica usage does not itself restate the AI label.
        fids=['r2f_de5abd000621b2bcfc37','r2f_31804606ab634996a1c2']
        q=s.read_request(self.db,fids)
        c=fixture_claim(q,1,'Erica','AI',dict(kind='DEPLOYMENT',modality='OBSERVED',statement='Erica deployed in 2018',event_start='2018-01-01',event_end='2018-12-31'))
        d=fixture_claim(q,2,'Erica','UNVERIFIED',dict(kind='ADOPTION',modality='OBSERVED',statement='More than 2.5 billion Erica interactions since launch in 2018',value='2.5B+',metric='Interactions',unit='interactions',measurement_basis='CUMULATIVE',measurement_origin='Since launch in 2018'))
        r=s.validate_readings(self.db,q,dict(readings=[reading(1,[c]),reading(2,[d])]))
        self.assertEqual([x['status'] for x in r['dispositions']],['KEEP','KEEP'])
        lone=s.group_request(self.db,[r['cards'][1]]);z=s.apply_grouping(self.db,lone,dict(groups=[group('Erica',[1])],uncertain=[]))
        self.assertEqual(z['dispositions'][0]['status'],'QUARANTINED');self.assertEqual(metrics(self.db)['details'],0)
        g=s.group_request(self.db,r['cards']);z=s.apply_grouping(self.db,g,dict(groups=[dict(name='Erica',reason='2018 launch and later same named Erica usage',features=[dict(name=None,details=[dict(members=[1],reason='Deployment'),dict(members=[2],reason='Usage')])])],uncertain=[]))
        self.assertEqual([x['status'] for x in z['dispositions']],['GROUPED','GROUPED']);self.assertEqual(metrics(self.db)['details'],2)

if __name__=='__main__':unittest.main()
