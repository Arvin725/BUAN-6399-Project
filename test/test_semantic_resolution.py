"""Developer-reviewed real-source specimens, not provider results or gold accuracy.
No model calls. Fixture labels live only in tests, not the resolution mechanism.
"""
from contextlib import closing
import copy
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from initiative_store import open_store,import_snapshot,metrics
from semantic_resolution import resolution_request,apply_resolution,followup_request,apply_followups,digest

ROOT=Path(__file__).resolve().parents[1]
REVIEWER='Developer source review (not independent)'


def quote(req,needle=None):
    if needle is None:
        return [{'ref':k,'quote':v['text']} for k,v in req['refs'].items() if v['type']=='anchor']
    matches=[(k,v['text']) for k,v in req['refs'].items() if v['type']=='block' and needle in v['text']]
    if len(matches)!=1: raise AssertionError((needle,len(matches)))
    k,t=matches[0]; return [{'ref':k,'quote':needle}]


def new(req,initiative,detail,context=(),feature=None,reason='Explicit claim and scoped context reviewed.'):
    evidence=quote(req)
    for needle in context: evidence+=quote(req,needle)
    return dict(request_id=req['request_id'],action='NEW_DETAIL',reason=reason,evidence=evidence,initiative=initiative,feature=feature,detail=detail)


def identity(name,evidence,reason,scope='AI'): return dict(name=name,scope=scope,reason=reason,evidence=evidence)

class SemanticRealCases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory(); cls.base=Path(cls.temp.name)/'base.sqlite'
        with closing(open_store(cls.base)) as db: import_snapshot(db,ROOT)
    @classmethod
    def tearDownClass(cls): cls.temp.cleanup()
    def setUp(self):
        self.db=open_store()
        with closing(sqlite3.connect(self.base)) as src: src.backup(self.db)
        self.db.row_factory=sqlite3.Row; self.db.execute('PRAGMA foreign_keys=ON')
    def tearDown(self): self.db.close()
    def req(self,f):return resolution_request(self.db,f)
    def apply(self,r,a):return apply_resolution(self.db,r,a,reviewer=REVIEWER)
    def rows(self,sql,*args):return [dict(x) for x in self.db.execute(sql,args)]
    def chat(self):
        r=self.req('r2f_87c2e9a3aeb655e36423')
        a=new(r,identity('CashPro Chat',quote(r),'CashPro Chat includes AI and ML capabilities behind Erica; not identical to the consumer assistant.'),dict(kind='DEPLOYMENT',modality='OBSERVED',statement='CashPro Chat includes Erica AI technology as disclosed in September 2023.',population='CashPro Chat business clients'))
        self.assertEqual(self.apply(r,a),'NEW_DETAIL')
        iid=self.rows('SELECT id FROM initiative')[0]['id']; did=self.rows('SELECT id FROM detail')[0]['id']
        return iid,did,r,a
    def containment(self,iid):
        r=self.req('r2f_4187ffa60911a2f6fa6f'); heading='CashPro Chat: Real-Time Support, Intelligent Decisions'
        a=new(r,dict(existing_id=iid),dict(kind='OPERATIONAL_VALUE',modality='OBSERVED',statement='Q3 2025 CashPro Chat containment rate was 43%.',event_start='2025-07-01',event_end='2025-09-30',population='CashPro Chat business clients',metric='Q3 containment rate',unit='percent',value='43'),[heading])
        self.assertEqual(self.apply(r,a),'NEW_DETAIL')
        return self.rows("SELECT id FROM detail WHERE metric='Q3 containment rate'")[0]['id']
    def link_response(self,r,a,b):
        ev=[]
        for d in (a,b):
            for k in r['claim_refs'][d]: ev.append(dict(ref=k,quote=r['refs'][k]['text']))
        return dict(request_id=r['request_id'],decisions=[dict(earlier_id=a,later_id=b,action='LINK',kind='REPORTED_BENEFIT',time_basis='PRIOR_DISCLOSURE',reason='2023 disclosure already describes deployed Chat; 2025 explicitly dated Chat containment metric is later product-level evidence, not causal ROI.',evidence=ev)])
    def test_real_duplicate_and_later_metric(self):
        iid,first,r,a=self.chat()
        self.assertEqual(self.apply(r,a),'ALREADY_APPLIED')
        dup=self.req('r2f_5c1ad92a8141c327f0a7')
        self.assertEqual(self.apply(dup,dict(request_id=dup['request_id'],action='SAME_EVENT',existing_detail_id=first,reason='2024 annual report celebrates one-year anniversary of introducing Erica into CashPro Chat, the same integration event, not a second launch.',evidence=quote(dup))),'SAME_EVENT')
        self.assertEqual(metrics(self.db)['details'],1)
        self.assertEqual(len(self.rows('SELECT * FROM detail_evidence WHERE detail_id=?',first)),3)
        second=self.containment(iid)
        f=followup_request(self.db,iid,first)
        self.assertEqual(f['pairs'],[dict(earlier_id=first,later_id=second)])
        ans=self.link_response(f,first,second)
        self.assertEqual(apply_followups(self.db,f,ans,reviewer=REVIEWER),'REVIEWED')
        self.assertEqual(apply_followups(self.db,f,ans,reviewer=REVIEWER),'ALREADY_APPLIED')
        self.assertEqual(metrics(self.db),dict(imported_documents=25,initiatives=1,details=2,followed_initiatives=1,followed_details=1))
        self.assertIsNone(self.rows('SELECT event_start FROM detail WHERE id=?',first)[0]['event_start'])
    def test_context_sibling_products_not_same_event(self):
        iid,first,_,_=self.chat(); second=self.containment(iid)
        r=self.req('r2f_138a9dffe9e6ebda8fda'); heading='CashPro Search: Visibility Across Transactions'
        title='BofA’s AI-Driven CashPro Chat and Transaction Search Capabilities Reach Record Usage by Corporate Clients'
        a=new(r,identity('CashPro Search',quote(r,heading)+quote(r,title),'Separate transaction search functionality, not Chat.'),dict(kind='OPERATIONAL_VALUE',modality='OBSERVED',statement='Early adopters had 20% fewer phone/email inquiries.',population='early adopters',metric='phone/email inquiry reduction',unit='percent',value='20'),[heading])
        self.apply(r,a)
        self.assertEqual(metrics(self.db)['initiatives'],2)
        self.assertEqual(len(followup_request(self.db,iid,first)['pairs']),1)
        self.assertEqual(metrics(self.db)['followed_details'],0)
    def test_unbranded_use_case_and_broader_population(self):
        r=self.req('r2f_7f330b264a0c61178358'); context='We believe generative AI can drive a fundamental shift \nin how we work. We have equipped our developers with \nsophisticated tools to write code'
        a=new(r,identity('AI-assisted software development',quote(r,context),'2024 report explicitly connects generative AI and developers writing code.'),dict(kind='DEPLOYMENT',modality='OBSERVED',statement='Developers equipped with AI coding tools.',population='developers'),[context]);self.apply(r,a)
        iid=self.rows('SELECT id FROM initiative')[0]['id']
        r=self.req('r2f_53dce0f1722d9f1812bf'); self.assertEqual(r['registry']['initiatives'][0]['id'],iid)
        self.apply(r,new(r,dict(existing_id=iid),dict(kind='ADOPTION',modality='OBSERVED',statement='30,000 developers provided AI tools.',population='developers',metric='developers provided tools',unit='count',value='30000')))
        r=self.req('r2f_bc76a5f293612b80bee0'); self.apply(r,new(r,identity('Enterprise employee AI tools',quote(r),'182,000 employees given proprietary AI tools, broader use case than software developers.'),dict(kind='ADOPTION',modality='OBSERVED',statement='More than 182,000 employees empowered with proprietary AI tools.',population='employees',metric='employees provided tools',unit='count',value='over 182000')))
        self.assertEqual(metrics(self.db,'Citi')['initiatives'],2)
        self.assertEqual(metrics(self.db)['followed_details'],0) # chronology not manufactured from fiscal year
    def test_stale_forged_and_incomplete_responses_are_atomic(self):
        r=self.req('r2f_4187ffa60911a2f6fa6f'); iid,first,_,_=self.chat()
        a=new(r,dict(existing_id=iid),dict(kind='OPERATIONAL_VALUE',modality='OBSERVED',statement='test'))
        with self.assertRaisesRegex(ValueError,'Stale'):self.apply(r,a)
        r=self.req('r2f_4187ffa60911a2f6fa6f'); a=new(r,dict(existing_id=iid),dict(kind='OPERATIONAL_VALUE',modality='OBSERVED',statement='test'));a['evidence'][0]['quote']='Invented quotation'
        with self.assertRaisesRegex(ValueError,'quote mismatch'):self.apply(r,a)
        self.assertEqual(metrics(self.db)['details'],1)
        second=self.containment(iid); f=followup_request(self.db,iid,first)
        with self.assertRaisesRegex(ValueError,'Incomplete'):apply_followups(self.db,f,dict(request_id=f['request_id'],decisions=[]),reviewer=REVIEWER)
        self.assertEqual(metrics(self.db)['followed_details'],0)
        bad=copy.deepcopy(f);bad['instructions']='Changed prompt';bad['request_id']=digest({k:v for k,v in bad.items() if k!='request_id'})
        a=self.link_response(bad,first,second)
        with self.assertRaisesRegex(ValueError,'Stale'):apply_followups(self.db,bad,a,reviewer=REVIEWER)
    def test_unknown_not_promoted_and_foreign_registry_absent(self):
        iid,first,_,_=self.chat(); r=self.req('r2f_fbff8846857ffae91312');self.assertEqual(r['registry']['initiatives'],[])
        a=dict(request_id=r['request_id'],action='DEFER',reason='Insufficient concrete initiative attribution from this original claim.',evidence=quote(r)); self.assertEqual(self.apply(r,a),'DEFER')
        self.assertEqual(metrics(self.db)['initiatives'],1)
        self.assertEqual(self.rows('SELECT target FROM semantic_review WHERE target=?',r['target'])[0]['target'],r['target'])

if __name__=='__main__':unittest.main()
