import copy
import json
import os
import shutil
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch
import test_analytics as fixture
from test_retrieval import FakeHTTP
from test_extraction import discovery
from test_ui import WidgetDouble
from workspace import Workspace, worker
from jobs import _r2_write, _r2_read, r2_create_job, r2_run_job
from models import sha256
from legacy_ui_pages import LEGACY_R5_ROUTES as R5_ROUTES
from integrity import file_digest

CASE='case_'+'1'*24
CUTOFF=fixture.INTEGRATION_CUTOFF
ACTOR='Synthetic independent reviewer'
NOTE='Synthetic fixture only; exact source and review checked.'


def create_fixture(root):
    # Reuse the actual staged R4 integration fixture without duplicating its tests.
    f=type('FixtureOwner',(unittest.TestCase,),{})
    try:
        fixture.ResearchIntegrationTests.setUpClass.__func__(f)
        root=Path(root)
        for folder in ('data','docs','output'):
            shutil.copytree(f.root/folder,root/folder,dirs_exist_ok=True)
        shutil.copytree(f.case,root/'output/workspace/cases'/CASE)
        return {'job_key':'.|'+f.jid,'cid':f.cid,'fid':f.fid,'h0':f.h0,'h1':f.h1,'spec':copy.deepcopy(f.spec),'raw':copy.deepcopy(f.raw)}
    finally:f.doClassCleanups()


def reviewed_fixture(ws,ids,positive=True):
    m=ws.assemble([ids['job_key']],[CASE],CUTOFF)
    for h,url in [(ids['h0'],fixture.BASE),(ids['h1'],fixture.FOLLOW)]:
        m=ws.review_source(m['id'],h,url,ACTOR,NOTE,True)
    m=ws.review_commitment(m['id'],ids['cid'],'CONFIRMED',ACTOR,NOTE,True)
    if positive:m=ws.relation(m['id'],ids['cid'],ids['fid'],'SUPPORTED',ACTOR,NOTE,True,identity='SAME',scope='DIRECT',attribution='EXPLICIT')
    else:m=ws.relation(m['id'],ids['cid'],ids['fid'],'REJECTED',ACTOR,NOTE,True)
    for item in ids['spec']['inventory_reviews']:
        m=ws.inventory_review(m['id'],ids['cid'],item['horizon_months'],ACTOR,NOTE,True,channels=item['channels'],url_reviews=item['url_reviews'])
    return m


class EmptyModel:
    def extract_stage(self,stage,payload):
        if stage!='discover':raise AssertionError('No eligible candidates')
        return discovery(payload)


class WorkspaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory();cls.addClassCleanup(cls.temp.cleanup);cls.fixture=Path(cls.temp.name)
        cls.ids=create_fixture(cls.fixture)
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name);shutil.copytree(self.fixture,self.root,dirs_exist_ok=True);self.ws=Workspace(self.root)
    def new(self):return self.ws.assemble([self.ids['job_key']],[CASE],CUTOFF)
    def active(self,m):return self.ws.revision(m['id'])
    def row(self,m):return self.active(m)[3]['rows'][0]
    def test_assemble_real_stages_candidate_only(self):
        m=self.new();_,s,spec,d,a=self.active(m);self.assertEqual(len(s.commitments),1);self.assertEqual(a['primary']['eligible_n'],0);self.assertIsNone(d['rows'][0]['positive_value_signal']);self.assertEqual(len(s.sources),2)
    def test_complete_end_to_end_positive(self):
        m=reviewed_fixture(self.ws,self.ids);r=self.row(m);self.assertEqual(r['positive_value_signal'],1);self.assertTrue(r['coverage_complete']);self.assertEqual(self.active(m)[4]['primary']['eligible_n'],1)
    def test_complete_no_signal_not_failure(self):
        m=reviewed_fixture(self.ws,self.ids,False);r=self.row(m);self.assertEqual((r['outcome_status'],r['positive_value_signal']),('NO_PUBLIC_SIGNAL',0))
    def test_no_search_review_no_zero(self):
        m=self.new();m=self.ws.relation(m['id'],self.ids['cid'],self.ids['fid'],'REJECTED',ACTOR,NOTE,True);self.assertIsNone(self.row(m)['positive_value_signal'])
    def test_source_requires_exact_receipt_and_confirmation(self):
        m=self.new()
        with self.assertRaises(ValueError):self.ws.review_source(m['id'],self.ids['h0'],fixture.FOLLOW,ACTOR,NOTE,True)
        with self.assertRaises(ValueError):self.ws.review_source(m['id'],self.ids['h0'],fixture.BASE,ACTOR,NOTE,False)
        self.assertEqual(len(self.ws.revisions()),1)
    def test_commitment_cannot_confirm_unverified_baseline(self):
        m=self.new()
        with self.assertRaises(ValueError):self.ws.review_commitment(m['id'],self.ids['cid'],'CONFIRMED',ACTOR,NOTE,True)
    def test_revisions_are_immutable_and_hash_bound(self):
        m=self.new();p=self.ws.base/'revisions'/m['id']/'snapshot.json';before=p.read_bytes();n=self.ws.review_source(m['id'],self.ids['h0'],fixture.BASE,ACTOR,NOTE,True);self.assertNotEqual(n['id'],m['id']);self.assertEqual(p.read_bytes(),before);self.assertEqual(n['parent'],m['id'])
        q=self.ws.base/'revisions'/n['id']/'statistics.json';q.write_bytes(b'{}')
        with self.assertRaises(ValueError):self.ws.revision(n['id'])
    def test_duplicate_analysis_source_cannot_merge(self):
        with self.assertRaises(ValueError):self.ws.assemble([self.ids['job_key']]*2,[CASE],CUTOFF)
        p=self.ws.prepare(['data/0.html'],'fake');key='.|'+p['job_id'];self.ws.run(key,1,True,factory=lambda _:EmptyModel())
        with self.assertRaises(ValueError):self.ws.assemble([self.ids['job_key'],key],[CASE],CUTOFF)
    def test_original_source_bytes_verified_before_export(self):
        m=self.new();p=self.root/'data/0.html';p.write_bytes(p.read_bytes()+b'changed')
        with self.assertRaises(ValueError):self.ws.export(m['id'])
    def test_export_is_separate_and_anonymous(self):
        m=reviewed_fixture(self.ws,self.ids);out=self.ws.export(m['id']);a=(out/'aggregate_statistics.json').read_text();self.assertNotIn('Citi',a);self.assertNotIn(self.ids['cid'],a);self.assertTrue((out/'private_commitments.csv').exists())
    def test_paid_run_explicit_and_budget_limited(self):
        r=self.ws.prepare(['data/0.html'],'fake');key='.|'+r['job_id'];factory=lambda _:EmptyModel()
        for calls,confirm in [(1,False),(101,True),(True,True)]:
            with self.assertRaises(ValueError):self.ws.run(key,calls,confirm,factory=factory)
        p=self.ws.run(key,0,True,factory=lambda _:self.fail('No provider without authorization'));self.assertEqual(p['status'],'PAUSED');self.assertEqual(p['api_attempts'],0)
        p=self.ws.run(key,1,True,factory=factory);self.assertEqual(p['status'],'PRELIMINARY');self.assertEqual(p['api_attempts'],1)
    def test_worker_cannot_start_without_api_key_or_consent(self):
        p=self.ws.prepare(['data/0.html'],'fake');key='.|'+p['job_id']
        with patch.dict(os.environ,{},clear=True),patch('workspace.subprocess.Popen') as spawn:
            with self.assertRaises(ValueError):self.ws.launch(key,1,True)
            with self.assertRaises(ValueError):self.ws.launch(key,1,False)
            spawn.assert_not_called()
    def test_recover_dispatch_invalidates_old_ticket_without_spending(self):
        p=self.ws.prepare(['data/0.html'],'fake');key='.|'+p['job_id'];folder=self.root/'output/jobs'/p['job_id'];_r2_write(folder/'dispatch.json',{'status':'QUEUED','nonce':'old','calls':1})
        self.ws.recover_dispatch(key,True)
        with self.assertRaises(ValueError):worker(self.root,p['job_id'],'old')
        self.assertEqual(self.ws.job(key)[1]['api_attempts'],0)
    def test_official_search_no_paid_and_no_false_completeness(self):
        m=self.new();raw=self.ids['raw'];cid,r=self.ws.search(m['id'],self.ids['cid'],fixture.INTEGRATION_START,fixture.END,'test@example.com',100,10,True,client_factory=lambda issuer,contact,budget,store:FakeHTTP(raw,store,budget))
        self.assertFalse(r['inventory_complete']);self.assertEqual(r['api_calls'],0);self.assertTrue((self.ws.case(cid)/'search.json').exists());new=self.ws.add_cases(m['id'],[cid]);self.assertIn(cid,new['case_ids']);self.assertIsNone(self.row(new)['positive_value_signal'])
    def test_supplemental_import_prepared_without_paid(self):
        result=self.ws.import_files([('extra.html',b'<html><body><p>A new workflow disclosure.</p></body></html>')],'Citi','OTHER','fake');self.assertEqual(result['api_attempts'],0);self.assertEqual(self.ws.job(result['key'])[1]['status'],'PREPARED')
    def test_extend_preserves_source_reviews_and_reopens_inventory(self):
        m=reviewed_fixture(self.ws,self.ids);p=self.ws.import_files([('extra.html',b'<html><body><p>Another disclosure.</p></body></html>')],'Citi','OTHER','fake');self.ws.run(p['key'],1,True,factory=lambda _:EmptyModel());new=self.ws.extend(m['id'],[p['key']]);_,s,spec,d,a=self.active(new)
        self.assertEqual(len(s.sources),3);self.assertEqual(s.commitments[0].review_status,'CONFIRMED');self.assertTrue(any(x['file_sha256']==self.ids['h0'] and x['reviewer']==ACTOR for x in spec['source_reviews']));self.assertIsNone(d['rows'][0]['positive_value_signal']);self.assertEqual(self.row(m)['positive_value_signal'],1)
    def test_bilingual_summary_cache_no_extra_calls(self):
        m=self.new();s=self.active(m)[1];c=s.commitments[0];valid={'title_zh':'將推出自動化審查工具','title_en':'Will introduce an automated review tool','summary_zh':'計畫推出自動化審查工具','summary_en':'Plans to introduce an automated review tool'}
        self.assertIsNone(self.ws.display_summary(s,'COMMITMENT',c.baseline_anchor_ids))
        with self.assertRaises(ValueError):self.ws.generate_display_summary(s,'COMMITMENT',c.baseline_anchor_ids,'fake',False,generator=lambda _:self.fail('not authorized'))
        invalid={**valid,'summary_en':'Will introduce 99 automated review tools'}
        self.assertIsNone(self.ws.generate_display_summary(s,'COMMITMENT',c.baseline_anchor_ids,'fake',True,generator=lambda _:invalid))
        result=self.ws.generate_display_summary(s,'COMMITMENT',c.baseline_anchor_ids,'fake',True,generator=lambda _:valid);self.assertEqual(result,valid)
        self.assertEqual(self.ws.generate_display_summary(s,'COMMITMENT',c.baseline_anchor_ids,'fake',True,generator=lambda _:self.fail('cached')),valid)
        self.assertEqual(self.ws.display_summary(s,'COMMITMENT',c.baseline_anchor_ids),valid)
    def test_actual_source_and_job_hashes_unchanged_by_review(self):
        before={str(p):file_digest(p) for p in (self.root/'data').rglob('*') if p.is_file()};reviewed_fixture(self.ws,self.ids)
        self.assertEqual(before,{str(p):file_digest(p) for p in (self.root/'data').rglob('*') if p.is_file()})
    def test_populated_bilingual_all_routes(self):
        m=reviewed_fixture(self.ws,self.ids)
        for lang in ('zh','en'):
            for page,fn in R5_ROUTES.items():
                with self.subTest(lang=lang,page=page):
                    st=WidgetDouble();st.session_state['r5_revision']=m['id'];fn(st,lang,self.root/'absent.sqlite',self.root,str(CUTOFF));self.assertTrue(st.seen);self.assertFalse([x for x in st.seen if x[0]=='error'])
    def test_populated_review_sections(self):
        m=reviewed_fixture(self.ws,self.ids)
        for task in ('date','source','identity','commitment','relation','inventory'):
            with self.subTest(task=task):
                st=WidgetDouble({'r5_review_task':task});st.session_state['r5_revision']=m['id'];R5_ROUTES['review'](st,'en',self.root/'absent.sqlite',self.root,str(CUTOFF));self.assertTrue(st.seen)
    def test_code_correction_preserves_original_and_reopens_approval(self):
        m=reviewed_fixture(self.ws,self.ids);c=self.active(m)[1].commitments[0]
        n=self.ws.correct_code(m['id'],c.commitment_id,'tracking',1,'STATED',c.baseline_anchor_ids,ACTOR,NOTE,True)
        self.assertEqual(self.active(n)[1].commitments[0].coding['tracking'].value,1)
        self.assertEqual(self.active(n)[1].commitments[0].review_status,'CANDIDATE')
        self.assertEqual(self.active(m)[1].commitments[0].review_status,'CONFIRMED')
        self.assertIsNone(self.row(n)['positive_value_signal'])
        self.assertEqual(n['event']['type'],'CODE_CORRECTION')
    def test_code_correction_cannot_use_followup_or_unreviewed_source(self):
        m=self.new();s=self.active(m)[1];c=s.commitments[0];f=next(x for x in s.facts if x.fact_id==self.ids['fid'])
        with self.assertRaises(ValueError):self.ws.correct_code(m['id'],c.commitment_id,'tracking',1,'STATED',f.anchor_ids,ACTOR,NOTE,True)
        with self.assertRaises(ValueError):self.ws.correct_code(m['id'],c.commitment_id,'tracking',1,'STATED',c.baseline_anchor_ids,ACTOR,NOTE,True)
    def test_job_picker_identity_selection_and_restore(self):
        plan=self.ws.prepare(['data/0.html'],'offline-browser-fixture');prepared='.|'+plan['job_id'];completed=self.ids['job_key']
        st=WidgetDouble();st.session_state['r5_job_select']=completed
        analyze=R5_ROUTES['analyze']
        for lang,desired in [('en',prepared),('zh',completed),('en',prepared)]:
            st.values['r5_job_picker']=desired;st.seen.clear()
            analyze(st,lang,self.root/'absent.sqlite',self.root,str(CUTOFF))
            self.assertEqual(st.session_state['r5_job_select'],desired)
            self.assertEqual([x[2]['key'] for x in st.seen if x[0]=='selectbox' and x[1][0] in ('Select job','選擇工作')],['r5_job_picker'])
            if desired==prepared:
                self.assertTrue(next(x[2]['disabled'] for x in st.seen if x[0]=='button' and x[2].get('key')=='r5_run_'+plan['job_id']))
        st.values.clear();st.session_state.pop('r5_job_picker');analyze(st,'zh',self.root/'absent.sqlite',self.root,str(CUTOFF))
        self.assertEqual(st.session_state['r5_job_select'],prepared)
        self.assertEqual(self.ws.job(prepared)[1]['api_attempts'],0)

    def test_navigation_no_paid_or_network(self):
        m=self.new();st=WidgetDouble();st.session_state['r5_revision']=m['id']
        with patch('workspace.OfficialClient',side_effect=AssertionError('network')),patch('workspace.r2_run_job',side_effect=AssertionError('paid')),patch('retrieval.model_assess',side_effect=AssertionError('paid')):
            for fn in R5_ROUTES.values():fn(st,'en',self.root/'absent.sqlite',self.root,str(CUTOFF))



# --- Dynamic issuers and document ingestion ---
import json
import tempfile
import unittest
from pathlib import Path
from datetime import date
from unittest.mock import patch
from workspace import Workspace
from issuers import (context, ISSUERS, audit_catalog, TICKERS_URL, catalog_path,
                     names_match, SPONSOR_COHORT, verified_sec_entry)
from retrieval import official_url, sec_inventory
from extraction import r2_registry
from models import sha256, R1Fact
from jobs import _r2_read
from test_extraction import row, PROMISE, discovery, span, classify_reply, coding_reply
from test_retrieval import FakeHTTP
from test_ui import WidgetDouble
from legacy_ui_pages import LEGACY_R5_ROUTES as R5_ROUTES

NAME='JPMorgan Chase & Co.'
CIK='0000019617'
SUB='https://data.sec.gov/submissions/CIK'+CIK+'.json'
RAW=('<html><body><h1>JPMorgan Chase &amp; Co.</h1><p>2025 Annual Report</p><p>'+PROMISE+'</p></body></html>').encode()
TICKERS=json.dumps({'0':{'cik_str':19617,'ticker':'JPM','title':'JPMORGAN CHASE & CO'}}).encode()
SUBMISSION=json.dumps({'cik':19617,'name':'JPMORGAN CHASE & CO','website':'https://www.jpmorganchase.com','investorWebsite':'https://www.jpmorganchase.com/ir','filings':{'recent':{'accessionNumber':[],'filingDate':[],'form':[],'primaryDocument':[],'reportDate':[]},'files':[]}}).encode()

class DynamicIssuerTests(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory();self.addCleanup(d.cleanup);self.root=Path(d.name)
        (self.root/'data').mkdir();(self.root/'docs').mkdir()
        old=b'<html><body><p>Citigroup Inc.</p><p>Baseline disclosure.</p></body></html>'
        (self.root/'data/old.html').write_bytes(old)
        (self.root/'docs/source_registry.json').write_text(json.dumps({'version':'r2-source-registry-1','sources':[row(old,'data/old.html')]}))
        self.ws=Workspace(self.root)
    def new(self):return self.ws.register_issuer(NAME,True)
    def upload(self):
        k=self.new();r=self.ws.register_document('report.html',RAW,k,'ANNUAL_REPORT',True,fiscal_year=2025);return k,r
    def verify(self,k,submission=SUBMISSION,tickers=TICKERS):
        def factory(issuer,contact,requests,store):
            Path(store).mkdir(parents=True,exist_ok=True)
            return FakeHTTP({TICKERS_URL:tickers,SUB:submission},store,requests)
        return self.ws.verify_issuer(k,'test@example.com',True,client_factory=factory)
    def test_upload_detection_without_network(self):
        with patch('workspace.OfficialClient',side_effect=AssertionError('network')):
            p=self.ws.inspect('other_bank_name.html',RAW)
        self.assertEqual(p['suggested_name'],NAME);self.assertEqual(p['fiscal_year'],2025);self.assertIsNone(p['suggested_issuer']);self.assertEqual(len(self.ws.issuers()),4)
    def test_known_and_ambiguous_document_not_silently_attributed(self):
        p=self.ws.inspect('wrong.html',b'<html><h1>Citigroup Inc.</h1><p>Wells Fargo &amp; Company</p></html>');self.assertIsNone(p['suggested_issuer']);self.assertEqual(len(p['candidates']),2)
        with self.assertRaises(ValueError):self.ws.register_document('a.html',RAW,'Citi','OTHER',False)
    def test_new_issuer_persists_and_dedupes(self):
        k=self.new();self.assertEqual(Workspace(self.root).issuer_labels()[k],NAME);self.assertEqual(self.ws.register_issuer('JPMORGAN CHASE & CO',True),k);self.assertEqual(self.ws.register_issuer('Citigroup Inc.',True),'Citi');self.assertEqual(len(self.ws.issuers()),5)
    def test_upload_persistent_without_preparing_paid_job(self):
        k,r=self.upload();self.assertEqual(self.ws.jobs(),[]);self.assertEqual((self.root/r['path']).read_bytes(),RAW);self.assertEqual(r['source_url'],None);self.assertEqual(self.ws.display_name(r),'report.html');self.assertIn(r,r2_registry(self.root));self.assertTrue(audit_catalog(self.root)['passed'])
    def test_duplicate_upload_conflicting_identity_rejected(self):
        k,r=self.upload();self.assertEqual(self.ws.register_document('another.html',RAW,k,'ANNUAL_REPORT',True,fiscal_year=2025),r)
        with self.assertRaises(ValueError):self.ws.register_document('same.html',RAW,'Citi','ANNUAL_REPORT',True)
        self.assertEqual(len(self.ws.originals()),2)
    def test_local_auto_discovery_and_register(self):
        p=self.root/'data/new.html';p.write_bytes(RAW);pending=self.ws.pending_local();self.assertEqual(pending[0]['suggested_name'],NAME);self.assertEqual(len(self.ws.pending_local_paths()),1)
        k=self.new();r=self.ws.register_document(p.name,RAW,k,'ANNUAL_REPORT',True,local_path='data/new.html',fiscal_year=2025);self.assertEqual(r['path'],'data/new.html');self.assertEqual(self.ws.pending_local(),[]);self.assertIn(r,r2_registry(self.root))
    def test_changed_local_document_not_registered(self):
        p=self.root/'data/new.html';p.write_bytes(RAW+b'changed')
        with self.assertRaises(ValueError):self.ws.register_document(p.name,RAW,self.new(),'OTHER',True,local_path='data/new.html')
    def test_distinct_legal_entities_not_collapsed(self):
        a=self.ws.register_issuer('Example Bank LLC',True);b=self.ws.register_issuer('Example Bank Inc.',True);self.assertNotEqual(a,b)
    def test_duplicate_pending_local_paths_only_one_review(self):
        (self.root/'data/a.html').write_bytes(RAW);(self.root/'data/b.html').write_bytes(RAW);self.assertEqual(len(self.ws.pending_local()),1)
    def test_scope_isolation_between_projects(self):
        k=self.new();self.assertNotIn(k,ISSUERS)
        with context(self.root):self.assertIn(k,ISSUERS)
        self.assertNotIn(k,ISSUERS)
    def test_free_sec_binding_and_exact_source_authority(self):
        k=self.new();v=self.verify(k);self.assertEqual(v['cik'],CIK);self.assertEqual(v['ticker'],'JPM');self.assertEqual(v['verification'],'SEC_VERIFIED');self.assertTrue(audit_catalog(self.root)['passed'])
        with context(self.root):
            self.assertEqual(official_url('https://www.jpmorganchase.com/ir',k),'https://www.jpmorganchase.com/ir')
            for url in ('https://evil.example/ir','https://jpmorganchase.com.evil.example/ir','https://data.sec.gov/submissions/CIK0000831001.json','https://www.sec.gov/Archives/edgar/data/831001/file.htm','https://www.sec.gov/Archives/edgar/data/19617/../831001/file.htm'):
                with self.assertRaises(ValueError):official_url(url,k)
            def factory():
                store=self.root/'raw';return FakeHTTP({SUB:SUBMISSION},store)
            rows,_,errors=sec_inventory(factory(),k,date(2025,1,1),date(2025,12,31));self.assertEqual(rows,[]);self.assertFalse(errors)
    def test_mismatch_sec_does_not_grant_access(self):
        k=self.new();wrong=json.loads(SUBMISSION);wrong['name']='Another Company'
        with self.assertRaises(ValueError):self.verify(k,json.dumps(wrong).encode())
        self.assertIsNone(self.ws.issuers()[k]['cik'])
    def test_unverified_issuer_cannot_download(self):
        k=self.new()
        with self.assertRaises(ValueError):self.ws.fetch_record(k,'https://www.sec.gov/file','a@b.com',10,True)
    def test_tampered_catalog_receipts_fail_audit(self):
        k=self.new();v=self.verify(k);p=self.root/v['receipt']['path']/'raw'/v['receipt']['submission_sha256'];p.write_bytes(b'{}');self.assertFalse(audit_catalog(self.root)['passed'])
    def test_tampered_source_fail_audit(self):
        _,r=self.upload();(self.root/r['path']).write_bytes(b'altered');self.assertFalse(audit_catalog(self.root)['passed'])
    def test_full_dynamic_r2_r4_flow_and_scope(self):
        k,r=self.upload();job=self.ws.prepare([r['path']],'fake-only');key='.|'+job['job_id'];self.assertEqual(job['api_attempts'],0)
        class Model:
            def extract_stage(self,stage,payload):
                assert payload['issuer_name']==NAME
                if stage=='discover':return discovery(payload,[[span(s)] for s in payload['targets'] if PROMISE in s['text']])
                if stage=='classify':return classify_reply(payload['candidates'])
                return coding_reply([R1Fact.model_validate(f) for f in payload['commitment_facts']])
        self.ws.run(key,10,True,factory=lambda _:Model());m=self.ws.assemble([key],[],CUTOFF,cohort=[k]);_,s,_,d,stats=self.ws.revision(m['id'])
        self.assertEqual(s.commitments[0].issuer_id,k);self.assertEqual(stats['primary']['n'],1);self.assertEqual(stats['primary']['eligible_n'],0);self.assertIsNone(d['rows'][0]['positive_value_signal']);self.assertEqual(m['cohort_issuers'],[k]);self.assertTrue(d['rows'][0]['included_in_study_scope'])
        other=self.ws.assemble([key],[],CUTOFF,cohort=['Citi']);_,_,_,d,stats=self.ws.revision(other['id']);self.assertEqual(stats['primary']['n'],0);self.assertFalse(d['rows'][0]['included_in_study_scope'])
    def test_dynamic_ui_filter_and_no_paid_actions(self):
        k,r=self.upload();st=WidgetDouble({'r5_analyze_bank':k})
        with patch('workspace.OfficialClient',side_effect=AssertionError('network')),patch('workspace.r2_run_job',side_effect=AssertionError('paid')):R5_ROUTES['analyze'](st,'zh',self.root/'absent.db',self.root,str(CUTOFF))
        select=next(x for x in st.seen if x[0]=='multiselect' and x[2].get('key')=='r5_analyze_paths_'+k);self.assertEqual(select[2]['recorded_options'],[r['path']]);self.assertEqual(self.ws.jobs(),[])

