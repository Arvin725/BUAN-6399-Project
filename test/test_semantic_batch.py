"""Real-source development protocol tests. No provider dispatch or accuracy claims."""
from contextlib import closing
import copy
from pathlib import Path
import sqlite3
import tempfile
import unittest
from initiative_store import open_store,import_snapshot,metrics
from semantic_batch import batch_request,apply_batch,planned_batches
from semantic_resolution import canonical,resolution_request
from semantic_pilot import SPECIMENS

ROOT=Path(__file__).resolve().parents[1]
ACTOR='Developer source review, not model output'


def refs(r,f):
    p=next(x for x in r['packets'] if x['fact']['id']==f)
    return {k:r['refs'][k] for k in p['refs'].values()}


def evidence(r,f):
    return [dict(ref=k,quote=v['text']) for k,v in refs(r,f).items() if v['type']=='anchor']


def new(r,f,initiative,kind,statement,**kwargs):
    return dict(fact_id=f,action='NEW_DETAIL',reason='Source reviewed for this development test.',evidence=evidence(r,f),initiative=initiative,feature=None,detail=dict(kind=kind,modality='OBSERVED',statement=statement,**kwargs))


def identity(r,f,name,scope='AI'):
    return dict(name=name,scope=scope,reason='Explicit source scope.',evidence=evidence(r,f))


class SemanticBatchRealCases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory();cls.base=Path(cls.temp.name)/'base.sqlite'
        with closing(open_store(cls.base)) as db: import_snapshot(db,ROOT)
    @classmethod
    def tearDownClass(cls):cls.temp.cleanup()
    def setUp(self):
        self.db=open_store()
        with closing(sqlite3.connect(self.base)) as s:s.backup(self.db)
        self.db.row_factory=sqlite3.Row
    def tearDown(self):self.db.close()
    def apply(self,r,ds):return apply_batch(self.db,r,dict(request_id=r['request_id'],decisions=ds),reviewer=ACTOR)
    def test_same_identity_alias_and_distinct_employee_product(self):
        a,b,c=SPECIMENS[0][:3];d=SPECIMENS[0][3];r=batch_request(self.db,[a,b,c,d]);
        ds=[new(r,a,identity(r,a,'Erica'),'DEPLOYMENT','Erica deployed in 2018.',event_start='2018-01-01',event_end='2018-12-31'),
            new(r,b,dict(existing_id='local:'+a),'ADOPTION','More than 2.5 billion interactions.',metric='cumulative interactions',unit='count',value='over 2500000000'),
            new(r,c,dict(existing_id='local:'+b),'ADOPTION','More than 3.2 billion interactions.',metric='cumulative interactions',unit='count',value='over 3200000000'),
            new(r,d,identity(r,d,'Erica for Employees'),'DEPLOYMENT','Employee technology support since 2020.')]
        self.apply(r,ds);self.assertEqual(metrics(self.db)['initiatives'],2);self.assertEqual(metrics(self.db)['details'],4)
        self.assertEqual(self.apply(r,ds),'ALREADY_APPLIED')
    def test_duplicate_same_event_and_trade_separation(self):
        a,b,c,d=SPECIMENS[1];r=batch_request(self.db,[a,b,c,d]);ds=[new(r,a,identity(r,a,'Citi Token Services for Cash','DIGITAL'),'DEPLOYMENT','Global cash management pilot.'),new(r,b,dict(existing_id='local:'+a),'DEPLOYMENT','Moved from pilot to commercial solution.'),dict(fact_id=c,action='SAME_EVENT',reason='Annual report repeats the commercial transition.',evidence=evidence(r,c),existing_detail_id='local:'+b),new(r,d,identity(r,d,'Citi Token Services for Trade','DIGITAL'),'DEPLOYMENT','First real-world trade pilot.')]
        self.apply(r,ds);self.assertEqual(metrics(self.db,scope='DIGITAL')['details'],3);self.assertEqual(metrics(self.db,scope='DIGITAL')['initiatives'],2)
    def split_case(self):
        f=SPECIMENS[0][4];r=batch_request(self.db,[f]);ev=evidence(r,f);q=ev[0]['quote'];parts=[]
        spans=[('active users \nincreasing 21%','active users','21%'),('sign-ins increasing 24%','sign-ins','24%'),('35% increase in quarterly CashPro app payment approvals','quarterly payment approvals growth','35%'),('record value of $245 billion','quarterly payment approvals value','$245 billion')]
        for j,(quote,metric,value) in enumerate(spans):
            self.assertIn(quote,q);p=new(r,f,identity(r,f,'CashPro App','DIGITAL') if j==0 else dict(existing_id='local:'+f+'#1'),'ADOPTION',quote,metric=metric,value=value);p.pop('fact_id');p['claim']=[dict(ref=ev[0]['ref'],quote=quote)];parts.append(p)
        return r,[dict(fact_id=f,action='SPLIT',reason='Four distinct measured claims in one paragraph.',parts=parts)]
    def test_compound_split_atomic_spans(self):
        r,ds=self.split_case();self.apply(r,ds);self.assertEqual(metrics(self.db,scope='DIGITAL')['details'],4)
        self.assertEqual(self.db.execute('SELECT COUNT(DISTINCT anchor_id) FROM detail_evidence').fetchone()[0],4)
    def test_overlapping_split_rolls_back(self):
        r,ds=self.split_case();ds[0]['parts'][1]['claim']=ds[0]['parts'][0]['claim']
        with self.assertRaisesRegex(ValueError,'overlaps'):self.apply(r,ds)
        self.assertEqual(metrics(self.db,scope='DIGITAL')['details'],0)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM initiative').fetchone()[0],0)
    def test_incomplete_or_cross_fact_evidence_rejected(self):
        a,b=SPECIMENS[0][:2];r=batch_request(self.db,[a,b]);first=new(r,a,identity(r,a,'Erica'),'DEPLOYMENT','Deployed AI assistant.')
        with self.assertRaisesRegex(ValueError,'Incomplete'):self.apply(r,[first])
        ds=[first,new(r,b,dict(existing_id='local:'+a),'ADOPTION','Cumulative interactions.')];ds[1]['evidence']=evidence(r,a)
        with self.assertRaises(ValueError):self.apply(r,ds)
        self.assertEqual(metrics(self.db)['details'],0)
    def test_batch_reduces_context_for_neighboring_claims(self):
        # A real paragraph with nearby metrics/claims; shared source blocks occur once.
        ids=SPECIMENS[1];r=batch_request(self.db,ids)
        self.assertLess(len(canonical(r)),sum(len(canonical(resolution_request(self.db,x))) for x in ids))
        self.assertEqual(set(sum(planned_batches(self.db,ids),[])),set(ids))
        with self.assertRaisesRegex(ValueError,'One bank'):batch_request(self.db,[SPECIMENS[0][0],ids[0]])

if __name__=='__main__':unittest.main()
