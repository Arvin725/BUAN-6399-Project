"""Actual paid READ replay; GROUP/TRACK fixture is explicit source-based engineering, not model output."""
from pathlib import Path
from contextlib import closing
import tempfile,unittest,copy,json,zipfile,shutil
from unittest.mock import patch
from initiative_store import open_store,import_snapshot,metrics
import semantic_intake as s
import semantic_intake_pilot as p
ROOT=Path(__file__).resolve().parents[1]

class PaidReplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db=open_store();cls.imp=import_snapshot(cls.db,ROOT)
        h=p.historical_receipts(ROOT);cls.extra,cls.reads=p.source_receipts(ROOT,h)
    @classmethod
    def tearDownClass(cls):cls.db.close()
    def setUp(self):self.store=open_store();self.db.backup(self.store)
    def tearDown(self):self.store.close()
    def replay(self,bank):
        req,resp,_=self.reads[bank];ids=[req['binding']['facts'][str(f['slot'])] for f in req['payload']['facts']]
        self.assertEqual(s.canonical(s.read_request(self.store,ids)),s.canonical(req))
        return s.validate_readings(self.store,req,resp)
    def test_all_real_paid_reads_source_bound(self):
        for b,n in [('Wells_Fargo',9),('US_Bancorp',11)]:
            r=self.replay(b);self.assertEqual(len(r['cards']),n);self.assertEqual(len(r['dispositions']),12)
            self.assertFalse(any(x['status']=='QUARANTINED' for x in r['dispositions']))
            for c in r['cards']:
                for a in c['claim']+c['scope_support']+c['context']:
                    row=self.store.execute('SELECT * FROM anchor WHERE id=?',(a,)).fetchone();src=self.store.execute('SELECT text FROM source_block WHERE document_id=? AND block_id=? AND block_sha=?',(row['document_id'],row['block_id'],row['block_sha'])).fetchone();self.assertEqual(src['text'][row['start']:row['end']],row['quote'])
    def test_no_fuzzy_or_cross_candidate_claim(self):
        req,resp,_=self.reads['Wells_Fargo'];bad=copy.deepcopy(resp)
        bad['readings'][0]['claims'][0]['claim_support'][0]['quote']='not in this actual source at all'
        bad['readings'][1]['claims'][0]['claim_support'][0]['ref']=999999
        r=s.validate_readings(self.store,req,bad);self.assertEqual([x['status'] for x in r['dispositions'][:2]],['QUARANTINED']*2);self.assertEqual(len(r['cards']),7)
    def test_real_spanish_plan_and_actual_stage(self):
        # Actual model READ evidence; developer supplies grouping/tracking fixture.
        r=self.replay('Wells_Fargo');cards=r['cards'];idx={c['fact_id']:n for n,c in enumerate(cards,1)}
        a=idx[p.SAMPLES[0][1]];b=idx[p.SAMPLES[0][7]];emp=idx[p.SAMPLES[0][4]]
        g=s.group_request(self.store,cards);z=s.apply_grouping(self.store,g,dict(groups=[dict(name='Fargo',reason='Source documents explicitly name Fargo',features=[dict(name='Spanish-language capabilities',details=[dict(members=[a],reason='Planned feature'),dict(members=[b],reason='Later observed feature')]),dict(name='Employee pilot',details=[dict(members=[emp],reason='Different population')])])],uncertain=[i for i in range(1,len(cards)+1) if i not in (a,b,emp)]))
        self.assertEqual([z['dispositions'][i-1]['status'] for i in (a,b,emp)],['GROUPED']*3)
        t=s.track_request(self.store,'Wells_Fargo');slots={d:i for i,d in enumerate(t['binding']['detail_ids'],1)}
        a,b,emp=(slots[z['dispositions'][i-1]['detail_id']] for i in (a,b,emp))
        good=dict(earlier=a,later=b,kind='FEATURE_PROGRESS',time_basis='PRIOR_DISCLOSURE',reason='2022 release announces Spanish capability next year; later report describes Spanish expansion in Q3 2023',population_relation='SAME',population_reason='Announcement describes Fargo for customers; subsequent expansion explicitly allows customers to communicate in Spanish.',earlier_population_quote='out to customers',later_population_quote='allow customers to communicate with Fargo in Spanish')
        bad=dict(good,later=emp,kind='DEPLOYMENT_PROGRESS',later_population_quote='eligible employees');reverse=dict(good,earlier=b,later=a,earlier_population_quote=good['later_population_quote'],later_population_quote=good['earlier_population_quote'])
        fabricated=dict(good,earlier_population_quote='fictional customer evidence')
        reject=s.apply_tracking(self.store,t,dict(links=[fabricated],no_link=[]));self.assertEqual(reject['links'][0]['status'],'QUARANTINED')
        y=s.apply_tracking(self.store,t,dict(links=[good,bad,reverse],no_link=[]));print('source-based fixture tracking',y,flush=True);self.assertEqual([x['status'] for x in y['links']],['LINKED','QUARANTINED','QUARANTINED']);self.assertEqual(metrics(self.store)['followed_details'],1)
    def test_resume_only_four_new_requests_and_retire_old_lock(self):
        calls=[]
        def fake(wire):
            stage=wire['text']['format']['name'];payload=json.loads(wire['input']);calls.append(stage)
            if stage.endswith('_group'):
                # Select a single real claim to exercise journal and mapping; not a quality test.
                c=payload['claims'][0];response=dict(groups=[dict(name=c['initiative'],reason='Engineering fixture',features=[dict(name=c['feature'],details=[dict(members=[1],reason='Engineering fixture')])])],uncertain=[x['slot'] for x in payload['claims'][1:]])
            elif stage.endswith('_track'):response=dict(links=[],no_link=[dict(slot=x['slot'],reason='Engineering fixture only') for x in payload['details']])
            else:raise AssertionError('Paid READ repeated')
            return dict(status='completed',raw=json.dumps(response),provider_response_id='fixture-'+str(len(calls)),reported_model='fixture',usage=dict(input_tokens=1,output_tokens=1,total_tokens=2),seconds=0)
        def imp(db,root):self.db.backup(db);return self.imp
        with tempfile.TemporaryDirectory() as tmp,patch.object(p,'import_snapshot',imp):
            out=Path(tmp)/p.RESUME_OUT;z=p.run(ROOT,out,'fixture',fake,max_calls=4,resume=True)
            summary=p.read(out/'summary.json');self.assertEqual(len(summary['history']),12);self.assertEqual(len(calls),4);self.assertEqual(len(summary['attempts']),4);self.assertEqual([b['issuer'] for b in summary['banks']],['Wells_Fargo','US_Bancorp']);self.assertTrue(all(b.get('reused_read_sha256') for b in summary['banks']));self.assertEqual(p.run(ROOT,out,'fixture',lambda x:self.fail('Repeated call'),max_calls=4,resume=True),z)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);shutil.copytree(ROOT/p.EVIDENCE,root/p.EVIDENCE);name=p.SOURCE_RESULT;shutil.copyfile(root/p.EVIDENCE/name,root/name);folder=root/Path(name).stem;folder.mkdir()
            with zipfile.ZipFile(root/name) as z:z.extractall(folder)
            lock=root/('.'+folder.name+'.lock');lock.write_bytes(b'0');p.archive_retired(root,include_source=True)
            self.assertFalse(lock.exists());self.assertFalse(folder.exists());self.assertFalse((root/name).exists());self.assertEqual(len(list((root/'BankAI_Archive').rglob(name))),1)
            self.assertEqual(len(p.source_receipts(root,p.historical_receipts(root))[0]),6)

if __name__=='__main__':unittest.main()
