import json,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'code'))
from compact_workspace import CompactWorkspace
import analysis_pipeline as ap
from jobs import _r2_write
from test_b2 import RAW,setup_source,code_reply

class CompactWorkspaceTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name)
        _,self.row,*_=setup_source();(self.root/'data').mkdir();(self.root/'data/test.html').write_bytes(RAW)
        _r2_write(self.root/'docs/source_registry.json',{'version':'r2-source-registry-1','sources':[self.row]})
        self.cw=CompactWorkspace(self.root);self.h=self.row['file_sha256'];self.calls=0
    def fake(self,model,prompt,payload,max_tokens):
        self.calls+=1
        if prompt==ap.DISCOVER:
            u=next(x for x in payload['units'] if 'will deploy' in x['text']);d={'candidates':[[{'id':u['id'],'phrase':None}]],'unresolved_target_ids':[]}
        elif prompt==ap.CLASSIFY:
            d={'decisions':[{'candidate_id':c['candidate_id'],'decision':'FACT','rationale':'Explicit future action','fact':{'kind':'COMMITMENT','modality':'PROSPECTIVE','issuer_attribution':'ISSUER'}} for c in payload['candidates']]}
        else:d=code_reply(payload)
        return {'status':'completed','raw':json.dumps(d),'usage':{'total_tokens':100},'seconds':0.01}
    def prep(self):return self.cw.prepare_source(self.row['path'],'test-model')
    def dispatch(self,n):
        t=self.cw.authorize(self.h,n,True);return t,self.cw.execute(self.h,t['nonce'],injected=self.fake)
    def test_prepare_idempotent_and_no_calls(self):
        self.assertEqual(self.prep(),self.h);self.assertEqual(self.prep(),self.h);self.assertEqual(len(list((self.root/'output/jobs').iterdir())),1);self.assertEqual(self.calls,0)
        with self.assertRaises(ValueError):self.cw.prepare_source(self.row['path'],'other-model')
    def test_explicit_budget_resume_export_and_revision(self):
        self.prep();t,s=self.dispatch(2);self.assertEqual(self.calls,2);self.assertEqual(s['facts'],1);self.assertEqual(s['coded_candidates'],0)
        _,snap=self.cw.result(self.h);self.assertEqual(len(snap.facts),1);self.assertIn('will deploy',self.cw.csv(self.h));self.assertIn('INJECTED_TEST',self.cw.csv(self.h))
        p=self.cw.folder(self.h);before=(p/'receipts/1.json').read_bytes();t2,s2=self.dispatch(1);self.assertEqual(self.calls,3);self.assertEqual(s2['coded_candidates'],1);self.assertEqual(before,(p/'receipts/1.json').read_bytes());self.assertTrue((p/'app_revisions'/t['nonce']/'candidate_snapshot.json').exists());self.assertTrue((p/'app_invocations'/t2['nonce']).with_suffix('.json').exists())
        with self.assertRaises(ValueError):self.cw.execute(self.h,t2['nonce'],injected=self.fake)
    def test_double_click_and_missing_consent(self):
        self.prep()
        for n,c in [(1,False),(101,True),(0,True)]:
            with self.assertRaises(ValueError):self.cw.authorize(self.h,n,c)
        self.cw.authorize(self.h,1,True)
        with self.assertRaises(ValueError):self.cw.authorize(self.h,1,True)
        self.assertEqual(self.calls,0)
    def test_old_job_prevents_new_paid_path(self):
        self.cw.ws.prepare([self.row['path']],'test-model')
        with self.assertRaises(ValueError):self.prep()
    def test_historical_archive_blocks_duplicate_even_without_job_folder(self):
        import shutil
        from research_archive import load,FILES,ROOT_REL
        project=Path(__file__).resolve().parents[1]
        archive_dir=self.root/ROOT_REL;archive_dir.mkdir(parents=True)
        for name in (*FILES,'research_archive_manifest.json'):
            shutil.copy2(project/ROOT_REL/name,archive_dir/name)
        snapshot=load(self.root)[0]
        self.assertEqual(len(snapshot.sources),25)
        known={r['file_sha256']:r for r in json.loads((project/'docs/source_registry.json').read_text(encoding='utf8'))['sources']}
        # All historical hashes block even when no Job folder exists. The
        # registry is supplied here to isolate the archive-level protection.
        for src in snapshot.sources:
            row=known[src.file_sha256]
            with self.subTest(path=row['path']),patch.object(self.cw.ws,'originals',return_value=[row]):
                with self.assertRaisesRegex(ValueError,'historical research source'):
                    self.cw.prepare_source(row['path'],'test-model')
        self.assertFalse((self.root/'output/jobs').exists())
        self.assertEqual(self.calls,0)
        # A genuinely new source is not prohibited by the frozen cohort.
        self.assertEqual(self.prep(),self.h)
        self.assertEqual(self.calls,0)

    def test_invalid_historical_archive_does_not_reopen_paid_path(self):
        from research_archive import ROOT_REL
        p=self.root/ROOT_REL;p.mkdir(parents=True)
        (p/'research_archive_manifest.json').write_text('{}')
        with self.assertRaises((ValueError,OSError,KeyError)):
            self.prep()
        self.assertFalse((self.root/'output/jobs').exists())
        self.assertEqual(self.calls,0)

    def test_tampered_snapshot_rejected(self):
        self.prep();self.dispatch(2);(self.cw.folder(self.h)/'candidate_snapshot.json').write_text('{}')
        with self.assertRaises(ValueError):self.cw.result(self.h)
    def test_transport_blocked_no_retry(self):
        self.prep();t=self.cw.authorize(self.h,3,True)
        s=self.cw.execute(self.h,t['nonce'],injected=lambda *a:{'status':'TRANSPORT_ERROR','raw':None,'usage':None})
        self.assertTrue(s['dispatch_blocked'])
        with self.assertRaises(ValueError):self.cw.authorize(self.h,1,True)
    def test_changed_source_prevents_authorization(self):
        self.prep();(self.root/'data/test.html').write_text('changed')
        with self.assertRaises(ValueError):self.cw.authorize(self.h,1,True)
    def test_no_key_no_launch(self):
        self.prep()
        with patch.dict('os.environ',{'OPENAI_API_KEY':''}):
            with self.assertRaises(ValueError):self.cw.launch(self.h,1,True)
        self.assertFalse((self.cw.folder(self.h)/'app_dispatch.json').exists())

    def test_new_issuer_registered_upload_to_candidate(self):
        name=self.cw.ws.register_issuer('Example Financial Holdings Inc.',True)
        raw=RAW.replace(b'The bank',b'Example Financial Holdings Inc.')
        r=self.cw.ws.register_document('new.html',raw,name,'PRESS_RELEASE',True)
        h=self.cw.prepare_source(r['path'],'test-model');t=self.cw.authorize(h,2,True)
        s=self.cw.execute(h,t['nonce'],injected=self.fake)
        self.assertEqual(s['facts'],1);self.assertEqual(self.cw.result(h)[1].sources[0].issuer_id,name)
    def test_bilingual_routes_no_automatic_dispatch(self):
        from compact_ui import render_route
        from test_ui import WidgetDouble
        self.prep();self.dispatch(2)
        for lang in ('en','zh'):
            st=WidgetDouble()
            with patch('compact_workspace.CompactWorkspace.launch',side_effect=AssertionError('Unexpected dispatch')):
                render_route(st,lang,self.root/'unused.db',self.root)
            self.assertTrue(any(k=='download_button' for k,*_ in st.seen));self.assertFalse(any(k=='error' for k,*_ in st.seen))
        self.assertEqual(self.calls,2)

    def test_each_invocation_requires_fresh_ui_consent(self):
        from compact_ui import render_route
        from test_ui import WidgetDouble
        self.prep()
        st=WidgetDouble();render_route(st,'en',self.root/'unused.db',self.root)
        old=next(k['key'] for n,a,k in st.seen if n=='checkbox' and k.get('key','').startswith('compact_confirm_'))
        self.dispatch(2)
        st=WidgetDouble({old:True,'compact_run_'+self.h:True})
        with patch('compact_workspace.CompactWorkspace.launch',side_effect=AssertionError('Stale consent cannot launch')):
            render_route(st,'en',self.root/'unused.db',self.root)
        keys=[k['key'] for n,a,k in st.seen if n=='checkbox' and k.get('key','').startswith('compact_confirm_')]
        self.assertEqual(len(keys),1);self.assertNotEqual(keys[0],old)
        self.assertEqual(self.calls,2)

    def test_changing_budget_requires_fresh_consent(self):
        from compact_ui import render_route
        from test_ui import WidgetDouble
        self.prep()
        st=WidgetDouble();render_route(st,'en',self.root/'unused.db',self.root)
        old=next(k['key'] for n,a,k in st.seen if n=='checkbox' and k.get('key','').startswith('compact_confirm_'))
        st=WidgetDouble({old:True,'compact_budget_'+self.h:20,'compact_run_'+self.h:True})
        with patch('compact_workspace.CompactWorkspace.launch',side_effect=AssertionError('Old budget consent cannot launch')):
            render_route(st,'en',self.root/'unused.db',self.root)
        key=next(k['key'] for n,a,k in st.seen if n=='checkbox' and k.get('key','').startswith('compact_confirm_'))
        self.assertNotEqual(key,old);self.assertEqual(self.calls,0)

    def test_stale_nonce_cannot_authorize_after_another_session_finishes(self):
        self.prep();self.dispatch(2)
        with self.assertRaisesRegex(ValueError,'Task changed since consent'):
            self.cw.authorize(self.h,3,True,expected_nonce=None)
        self.assertEqual(self.calls,2)
        current=self.cw.status(self.h)['dispatch']['nonce']
        self.assertEqual(self.cw.authorize(self.h,1,True,expected_nonce=current)['calls'],1)

    def test_changing_budget_back_also_invalidates_consent(self):
        from compact_ui import render_route
        from test_ui import WidgetDouble
        self.prep();st=WidgetDouble();render_route(st,'en',None,self.root)
        old=next(k['key'] for n,a,k in st.seen if n=='checkbox' and k.get('key','').startswith('compact_confirm_'))
        st.values={old:True,'compact_budget_'+self.h:20};st.seen=[];render_route(st,'en',None,self.root)
        st.values={old:True,'compact_budget_'+self.h:10,'compact_run_'+self.h:True};st.seen=[]
        with patch('compact_workspace.CompactWorkspace.launch',side_effect=AssertionError('Reused consent')):
            render_route(st,'en',None,self.root)
        self.assertNotEqual(next(k['key'] for n,a,k in st.seen if n=='checkbox' and k.get('key','').startswith('compact_confirm_')),old)

    def test_one_active_app_invocation_across_sources(self):
        self.prep();issuer=self.cw.ws.register_issuer('Other Example Financial Inc.',True)
        row=self.cw.ws.register_document('other.html',RAW+b' ',issuer,'PRESS_RELEASE',True)
        other=self.cw.prepare_source(row['path'],'test-model')
        t=self.cw.authorize(self.h,2,True)
        with self.assertRaisesRegex(ValueError,'Another App analysis'):
            self.cw.authorize(other,1,True)
        self.assertFalse((self.cw.folder(other)/'app_dispatch.json').exists())
        self.cw.execute(self.h,t['nonce'],injected=self.fake)
        self.assertEqual(self.cw.authorize(other,1,True)['calls'],1)
        self.assertEqual(self.calls,2)

    def test_calibration_model_scope_and_cost(self):
        from compact_workspace import estimate_work
        r=estimate_work('gpt-6-luna','ANNUAL_REPORT',100,20)
        self.assertEqual(r['estimated_total_calls'],139);self.assertEqual(r['calibration_documents'],15)
        self.assertAlmostEqual(r['estimated_invocation_usd'],20*(22048578*.10+547339*.50)/1e6/1534)
        self.assertEqual(estimate_work('gpt-6-luna','PRESS_RELEASE',2,10)['estimated_total_calls'],8)
        for model,typ in [('test-model','ANNUAL_REPORT'),('gpt-6-luna','FILING')]:
            self.assertIsNone(estimate_work(model,typ,2,10)['estimated_total_usd'])

    def test_progress_receipts_readonly_budget_and_unknowns(self):
        from compact_workspace import progress_metrics
        from b2 import bytes_digest
        with tempfile.TemporaryDirectory() as td:
            p=Path(td);a=[]
            for i in range(1,5):
                r={'attempt':i,'request_sha256':str(i),'execution_kind':'PROVIDER','status':'completed','reported_model':'gpt-6-luna','usage':{'input_tokens':1000,'output_tokens':200},'seconds':float(i)}
                h=_r2_write(p/'receipts'/f'{i}.json',r) if i<4 else None
                a.append({'attempt':i,'key':str(i),'request_sha256':str(i),'execution_kind':'PROVIDER','receipt_sha256':h})
            _r2_write(p/'state.json',{'attempts':a});before=bytes_digest(p/'state.json')
            m=progress_metrics(p,'gpt-6-luna',{'status':'RUNNING','prior_attempts':2,'calls':4},additional_calls=4)
            self.assertEqual((m['current_attempts'],m['finalized'],m['priced'],m['current_priced']),(2,1,3,1))
            self.assertAlmostEqual(m['cumulative_usd'],.0006);self.assertAlmostEqual(m['current_usd'],.0002)
            self.assertAlmostEqual(m['eta_seconds'],6);self.assertAlmostEqual(m['estimated_run_usd'],.0008)
            self.assertAlmostEqual(m['estimated_next_usd'],.0008)
            self.assertEqual(bytes_digest(p/'state.json'),before);self.assertFalse((p/'receipts/4.json').exists())
            unknown=progress_metrics(p,'unknown',{'status':'RUNNING','prior_attempts':2,'calls':4})
            self.assertIsNone(unknown['cumulative_usd']);self.assertIsNone(unknown['estimated_run_usd'])
            (p/'receipts/1.json').write_text('{}')
            with self.assertRaises(ValueError):progress_metrics(p,'gpt-6-luna',{'status':'RUNNING','prior_attempts':2,'calls':4})

    def test_live_fragment_no_dispatch_and_terminal_rerun(self):
        from compact_ui import render_route
        from test_ui import WidgetDouble
        self.prep();ticket=self.cw.authorize(self.h,2,True)
        class FragmentDouble(WidgetDouble):
            def fragment(self,**kw):
                self.seen.append(('fragment',(),kw))
                def deco(fn):self.poll=fn;return fn
                return deco
        ui=FragmentDouble()
        with patch('compact_workspace.CompactWorkspace.launch',side_effect=AssertionError('Polling must not launch')):
            render_route(ui,'en',None,self.root)
            self.assertEqual([kw['run_every'] for n,a,kw in ui.seen if n=='fragment'],[0.5])
            self.assertFalse(any(n=='checkbox' and kw.get('key','').startswith('compact_confirm_') for n,a,kw in ui.seen))
            self.assertFalse(any(n=='button' and kw.get('key')=='compact_refresh' for n,a,kw in ui.seen))
            ui.poll();ui.poll();self.assertEqual(self.calls,0)
            self.cw.execute(self.h,ticket['nonce'],injected=self.fake)
            ui.poll();self.assertTrue(any(n=='rerun' for n,a,kw in ui.seen))
            ui2=FragmentDouble();render_route(ui2,'en',None,self.root)
            self.assertFalse(any(n=='fragment' for n,a,kw in ui2.seen))
            self.assertFalse(any(n=='button' and kw.get('key')=='compact_refresh' for n,a,kw in ui2.seen))
            self.assertTrue(any(n=='download_button' for n,a,kw in ui2.seen))
        self.assertEqual(self.calls,2)

    def test_new_result_quotes_are_paginated_and_localized(self):
        from research_archive import render_candidate_quotes
        from test_ui import WidgetDouble
        from types import SimpleNamespace
        self.prep();self.dispatch(2);_,snapshot=self.cw.result(self.h)
        # Rendering fixture repeats a fact only to exercise page bounds.
        fixture=SimpleNamespace(anchors=snapshot.anchors,facts=[snapshot.facts[0]]*41)
        st=WidgetDouble({'quotes_3':3});render_candidate_quotes(st,'zh',fixture,'quotes')
        self.assertEqual(len([n for n,a,k in st.seen if n=='write']),len(snapshot.facts[0].anchor_ids))
        self.assertTrue(any('保留原始語言' in str(a) for n,a,k in st.seen if n=='caption'))

    def test_new_candidate_visible_in_results_without_paid_dispatch(self):
        from research_archive import render
        from test_ui import WidgetDouble
        self.prep();self.dispatch(2)
        st=WidgetDouble({'research_lane_results':'new'})
        with patch('compact_workspace.CompactWorkspace.launch',side_effect=AssertionError('Unexpected dispatch')):
            render(st,'en',None,self.root,None,'results',lambda *a:self.fail('Unexpected formal route'))
        self.assertTrue(any(k=='download_button' for k,*_ in st.seen))
        self.assertTrue(any('Injected test data' in str(x) for x in st.seen));self.assertEqual(self.calls,2)

    def summary_fixture(self,model='test-model'):
        self.cw.prepare_source(self.row['path'],model);self.dispatch(2)
        summary,snapshot=self.cw.result(self.h);fact=snapshot.facts[0]
        row=self.cw.display_summary(self.h,snapshot,fact,model)
        return summary,snapshot,fact,row['binding']

    def summary_reply(self,*args):
        self.summary_calls=getattr(self,'summary_calls',0)+1
        data={'title_zh':'計畫部署 AI 平台','title_en':'Will deploy an AI platform','summary_zh':'銀行將部署 AI 平台。','summary_en':'The bank will deploy an AI platform.'}
        return {'status':'completed','raw':json.dumps(data),'usage':{'input_tokens':100,'output_tokens':50},'reported_model':'gpt-6-luna','provider_response_id':'fixture-display'}

    def test_summary_single_attempt_persisted_and_shared_across_pages(self):
        from research_archive import render_candidate_quotes
        from test_ui import WidgetDouble
        summary,snap,f,binding=self.summary_fixture()
        p=self.cw.folder(self.h); original={n:(p/n).read_bytes() for n in ('state.json','candidate_snapshot.json','summary.json','audit.json')}
        self.assertEqual(self.cw.display_summary(self.h,snap,f,'test-model')['status'],'NOT_GENERATED')
        with self.assertRaisesRegex(ValueError,'Explicit authorization'):
            self.cw.generate_summary(self.h,f.fact_id,binding,summary['candidate_snapshot_sha256'],False,injected=self.summary_reply)
        r=self.cw.generate_summary(self.h,f.fact_id,binding,summary['candidate_snapshot_sha256'],True,injected=self.summary_reply)
        self.assertEqual(r['status'],'AVAILABLE');self.assertEqual(r['execution_kind'],'INJECTED_TEST');self.assertIsNone(r['cost_usd'])
        cw=CompactWorkspace(self.root)
        self.assertEqual(cw.generate_summary(self.h,f.fact_id,binding,summary['candidate_snapshot_sha256'],True,injected=lambda *a:self.fail('Duplicate request')),r)
        for lang,key in [('zh','compact'),('en','archive')]:
            st=WidgetDouble()
            with patch('compact_workspace.provider',side_effect=AssertionError('Unexpected paid call')):
                render_candidate_quotes(st,lang,snap,key,cw=cw,h=self.h,summary=summary)
            self.assertTrue(any(n=='write' and a[0]==r['summary']['summary_'+lang] for n,a,k in st.seen))
            self.assertTrue(any(n=='write' and 'will deploy' in str(a) for n,a,k in st.seen))
        self.assertEqual(self.summary_calls,1);self.assertEqual(self.calls,2)
        self.assertEqual(cw.summary_usage(self.h),{'provider_attempts':0,'priced':0,'injected_attempts':1,'uncertain_records':0,'reported_usd':0.0})
        self.assertEqual(original,{n:(p/n).read_bytes() for n in original})

    def test_summary_rejects_stale_binding_and_snapshot_and_test_provider_mix(self):
        s,snap,f,b=self.summary_fixture()
        for binding,version in [('bad',s['candidate_snapshot_sha256']),(b,'bad')]:
            with self.assertRaises(ValueError):self.cw.generate_summary(self.h,f.fact_id,binding,version,True,injected=self.summary_reply)
        with self.assertRaisesRegex(ValueError,'mix test'):
            self.cw.generate_summary(self.h,f.fact_id,b,s['candidate_snapshot_sha256'],True)
        self.assertFalse((self.cw.folder(self.h)/'display_summaries').exists())
        (self.root/'data/test.html').write_text('changed')
        with self.assertRaises(ValueError):self.cw.generate_summary(self.h,f.fact_id,b,s['candidate_snapshot_sha256'],True,injected=self.summary_reply)

    def test_summary_invalid_response_preserved_no_retry(self):
        s,snap,f,b=self.summary_fixture()
        def bad(*args):
            r=self.summary_reply(*args);obj=json.loads(r['raw']);obj['summary_en']='The bank will deploy 99 AI platforms.';r['raw']=json.dumps(obj);return r
        r=self.cw.generate_summary(self.h,f.fact_id,b,s['candidate_snapshot_sha256'],True,injected=bad)
        self.assertEqual(r['status'],'NOT_AVAILABLE');self.assertIsNone(r['summary'])
        p=self.cw.folder(self.h)/'display_summaries'/b
        self.assertIn('99 AI platforms',(p/'receipt.json').read_text())
        self.assertEqual(self.cw.generate_summary(self.h,f.fact_id,b,s['candidate_snapshot_sha256'],True,injected=lambda *a:self.fail('retry')),r)

    def test_summary_transport_error_preserved_and_uncertain_no_retry(self):
        s,snap,f,b=self.summary_fixture()
        def failed(*a):raise TimeoutError('fixture only')
        r=self.cw.generate_summary(self.h,f.fact_id,b,s['candidate_snapshot_sha256'],True,injected=failed)
        self.assertEqual(r['status'],'NOT_AVAILABLE')
        p=self.cw.folder(self.h)/'display_summaries'/b
        state=json.loads((p/'state.json').read_bytes());state.pop('receipt_sha256');_r2_write(p/'state.json',state)
        r=self.cw.generate_summary(self.h,f.fact_id,b,s['candidate_snapshot_sha256'],True,injected=lambda *a:self.fail('uncertain repeat'))
        self.assertEqual(r['status'],'UNCERTAIN')
        self.assertEqual(self.cw.summary_usage(self.h)['uncertain_records'],1)

    def test_summary_tampered_receipt_fails_closed(self):
        s,snap,f,b=self.summary_fixture();self.cw.generate_summary(self.h,f.fact_id,b,s['candidate_snapshot_sha256'],True,injected=self.summary_reply)
        p=self.cw.folder(self.h)/'display_summaries'/b/'receipt.json';p.write_text('{}')
        with self.assertRaises(ValueError):self.cw.display_summary(self.h,snap,f,'test-model')
        with self.assertRaises(ValueError):self.cw.generate_summary(self.h,f.fact_id,b,s['candidate_snapshot_sha256'],True,injected=lambda *a:self.fail('corrupt repeat'))

    def test_summary_priced_provider_branch_with_mock_no_key_and_actual_usage(self):
        # Mock the provider boundary, not a live provider response. All writes are isolated.
        s,snap,f,b=self.summary_fixture('gpt-6-luna');s={**s,'injected_attempts':0}
        with patch.object(self.cw,'result',return_value=(s,snap)),patch('compact_workspace.provider',side_effect=self.summary_reply) as mock:
            with patch.dict('os.environ',{'OPENAI_API_KEY':''}):
                with self.assertRaisesRegex(ValueError,'API_KEY missing'):self.cw.generate_summary(self.h,f.fact_id,b,s['candidate_snapshot_sha256'],True)
            mock.assert_not_called()
            with patch.dict('os.environ',{'OPENAI_API_KEY':'fixture-not-a-real-key'}):
                r=self.cw.generate_summary(self.h,f.fact_id,b,s['candidate_snapshot_sha256'],True)
                self.assertEqual(r['status'],'AVAILABLE');self.assertGreater(r['estimated_usd'],0);self.assertAlmostEqual(r['cost_usd'],.000035)
                self.cw.generate_summary(self.h,f.fact_id,b,s['candidate_snapshot_sha256'],True)
            self.assertEqual(mock.call_count,1)
            self.assertEqual(mock.call_args.args[3],1200)
            usage=self.cw.summary_usage(self.h);self.assertEqual(usage['provider_attempts'],1);self.assertEqual(usage['priced'],1);self.assertAlmostEqual(usage['reported_usd'],.000035)

    def test_summary_paid_button_requires_explicit_click(self):
        from research_archive import render_candidate_quotes
        from test_ui import WidgetDouble
        s,snap,f,b=self.summary_fixture('gpt-6-luna');s={**s,'injected_attempts':0}
        key='quotes_summary_'+b
        for lang in ('zh','en'):
            with patch.object(self.cw,'generate_summary') as mock:
                render_candidate_quotes(WidgetDouble(),lang,snap,'quotes',cw=self.cw,h=self.h,summary=s)
                mock.assert_not_called()
                ui=WidgetDouble({key:True});render_candidate_quotes(ui,lang,snap,'quotes',cw=self.cw,h=self.h,summary=s)
                mock.assert_called_once_with(self.h,f.fact_id,b,s['candidate_snapshot_sha256'],True)
        with patch.object(self.cw,'generate_summary') as mock:
            render_candidate_quotes(WidgetDouble({key:True}),'en',snap,'quotes',cw=self.cw,h=self.h,summary={**s,'injected_attempts':2})
            mock.assert_not_called()

if __name__=='__main__':unittest.main()
