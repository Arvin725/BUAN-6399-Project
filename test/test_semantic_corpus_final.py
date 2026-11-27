"""Real receipt/source integrity; mock provider responses for control flow only."""
import json,tempfile,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
from initiative_store import open_store,import_snapshot,_anchor
import semantic_corpus as c
ROOT=Path(__file__).resolve().parents[1]
class FinalBank(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db=open_store();cls.imp=import_snapshot(cls.db,ROOT);cls.db.commit()
        cls.hist,_=c.history(ROOT,cls.db)
        c.append_history(ROOT,cls.hist,ROOT/c.EVIDENCE/c.USB_RESULT,c.USB_SHA)
        cls.usb,_=c.append_history(ROOT,cls.hist,ROOT/c.EVIDENCE/(c.USB_NEXT+'.zip'),c.REFINED_SHA)
        cls.citi,_=c.append_history(ROOT,cls.hist,ROOT/c.EVIDENCE/(c.CITI_NEXT+'.zip'),c.CITI_SHA)
    @classmethod
    def tearDownClass(cls):cls.db.close()
    def store(self):
        db=open_store();self.db.backup(db);return db
    def test_source_receipts_and_plan(self):
        self.assertEqual(len(self.hist),175)
        for summary in (self.usb,self.citi):
            for a in summary['projection']['anchors']:
                r=self.db.execute('select text,locator from source_block where document_id=? and block_id=? and block_sha=?',(a['document_id'],a['block_id'],a['block_sha'])).fetchone()
                self.assertIsNotNone(r);self.assertEqual(r['text'][a['start']:a['end']],a['quote']);self.assertEqual(r['locator'],a['locator'])
        ids,_,qs,gaps=c.plan(self.db,c.BOFA_BANK,None);self.assertEqual((len(ids),len(qs),len(gaps)),(382,64,12))
    def test_ai_review(self):
        cards=[x for r in self.citi['read_batches']+self.citi['gap_batches'] for x in r['cards']]
        a=next(x for x in cards if x['scope']=='AI' and '140,000' in x['detail']['statement'])
        b=next(x for x in cards if x['scope']=='AI' and '182,000' in x['detail']['statement'])
        d=next(x for x in cards if x['scope']=='DIGITAL');sample=[a,b,d]
        for x in self.citi['projection']['anchors']:
            _anchor(self.db,dict(file_sha256=x['document_id'],block_id=x['block_id'],block_sha256=x['block_sha'],locator=x['locator'],start=x['start'],end=x['end'],quote=x['quote']))
        self.db.commit()
        initial=c.b.flat_identities(sample,dict(assignments=[dict(slot=n,status='IDENTIFIED',initiative='Prior '+str(n),feature=None,reason='fixture') for n in (1,2,3)]))
        class J:
            def __init__(self,missing=False):self.missing=missing
            def request(self,q):
                assert len(q['payload']['claims'])==2 and len(q['payload']['previous_assignments'])==2
                return dict(assignments=[dict(slot=i,status='IDENTIFIED',initiative='Fixture shared employee program',feature=None,reason='fixture, not source adjudication') for i in ([1] if self.missing else [1,2])])
        final,audit=c.review_ai_identity(self.db,sample,initial,J());self.assertEqual(audit['slots'],[1,2]);self.assertEqual(len(final['groups']),2);self.assertEqual(final['dispositions'][2],initial['dispositions'][2]);self.assertNotEqual(a['detail'],b['detail'])
        partial,_=c.review_ai_identity(self.db,sample,initial,J(True));self.assertEqual(partial['dispositions'][1]['status'],'UNCERTAIN');self.assertEqual(partial['dispositions'][2]['initiative'],'Prior 3')
    def test_final_flow(self):
        calls=[]
        def send(wire):
            v=json.loads(wire['input']);stage=wire['text']['format']['name'].removeprefix('bankai_source_');calls.append(stage)
            if stage=='read_bound':
                rows=[]
                for x in v['cards']:
                    a=x['original'][0];q=dict(ref=a['ref'],quote=a['text']);claims=[]
                    if calls.count('read_bound')==1 and x['slot']==1:
                        d={k:None for k in c.s.BoundDetail.model_fields};d.update(kind='CAPABILITY',modality='OBSERVED',statement=a['text']);claims=[dict(scope='AI',initiative='Fixture only',feature=None,reason='test only',scope_support=[q],claim_support=[q],context=[],detail=d)]
                    rows.append(dict(slot=x['slot'],disposition='KEEP' if claims else 'EXCLUDE',reason='fixture only',basis=[q],claims=claims))
                response=dict(readings=rows)
            elif stage=='gap_scan':response=dict(blocks=[dict(slot=x['slot'],claims=[]) for x in v['blocks']])
            elif stage=='identity_flat':response=dict(assignments=[dict(slot=x['slot'],status='IDENTIFIED',initiative='Fixture only',feature=None,reason='fixture only') for x in v['claims']])
            elif stage=='dedup':response=dict(duplicates=[],distinct=[x['slot'] for x in v['claims']],uncertain=[])
            elif stage=='track_report':response=dict(links=[],no_link=[dict(slot=x['slot'],reason='fixture only') for x in v['details']])
            else:raise AssertionError(stage)
            return dict(status='completed',raw=json.dumps(response),provider_response_id='final-fixture-'+str(len(calls)),reported_model='fixture',usage=dict(input_tokens=1,output_tokens=1,total_tokens=2),seconds=0)
        with tempfile.TemporaryDirectory() as td,patch.object(c,'import_snapshot',return_value=self.imp):
            dest=Path(td)/c.BOFA_NEXT
            z=c.run(ROOT,dest,'fixture',send,cap=120,bank=c.BOFA_BANK,next_version=True,final_bank=True,db_factory=self.store)
            with zipfile.ZipFile(z) as f:r=json.loads(f.read('summary.json'))
            self.assertEqual(r['status'],'PROPOSALS_PROCESSED_NOT_APPROVED',r.get('error'));self.assertEqual(r['bank_fact_count'],382);self.assertEqual(calls.count('read_bound'),64);self.assertEqual(calls.count('identity_flat'),2);self.assertEqual(len(r['history']),175);self.assertEqual(r['identity_review']['status'],'REVIEWED_PROPOSALS')
            n=len(calls);self.assertEqual(c.run(ROOT,dest,'fixture',send,cap=120,bank=c.BOFA_BANK,next_version=True,final_bank=True,db_factory=self.store),z);self.assertEqual(len(calls),n)
if __name__=='__main__':unittest.main()
