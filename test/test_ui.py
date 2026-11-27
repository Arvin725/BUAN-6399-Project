"""Offline regression tests for ui contracts."""
from __future__ import annotations


# --- M4 Product ---
import sys,unittest,runpy,tempfile,copy,sqlite3
from pathlib import Path
from datetime import date
from unittest.mock import patch
from contextlib import closing
from legacy_ui_pages import PAGES, context, diagnostics, read_original, submit_review, load_json_bytes
from legacy_ui_pages import grouping_form, tracking_form, research_form, review_center
from analytics import ROOT, DEFAULT_DB, template, FIELDS, read_dataset
from tracking import read_report
from tracking import current_registry
from integrity import table_fingerprints
from integrity import backup_database
from evaluation import build_scope, empty_review, validate_review
from jobs import initialize, connect

class WidgetDouble:
    def __init__(self,values=None):self.values=values or {};self.session_state={};self.seen=[];self.sidebar=self
    def __enter__(self):return self
    def __exit__(self,*args):return False
    def _value(self,name,args,kw,default=None):
        self.seen.append((name,args,kw));key=kw.get('key');label=args[0] if args else None
        return self.values.get(key,self.values.get(label,self.session_state.get(key,default)))
    def radio(self,label,options,**kw):return self._value('radio',(label,),kw,list(options)[kw.get('index',0)])
    def selectbox(self,label,options,**kw):return self._value('selectbox',(label,),kw,list(options)[kw.get('index',0)])
    def multiselect(self,label,options,**kw):return self._value('multiselect',(label,),dict(kw,recorded_options=list(options)),kw.get('default',[]))
    def segmented_control(self,label,options,**kw):return self._value('segmented_control',(label,),kw,kw.get('default'))
    def text_input(self,label,**kw):return self._value('text_input',(label,),kw,kw.get('value',''))
    def text_area(self,label,**kw):return self._value('text_area',(label,),kw,kw.get('value',''))
    def checkbox(self,label,**kw):return self._value('checkbox',(label,),kw,kw.get('value',False))
    def button(self,label,**kw):return self._value('button',(label,),kw,False) and not kw.get('disabled',False)
    def number_input(self,label,**kw):return self._value('number_input',(label,),kw,kw.get('value',1))
    def date_input(self,label,**kw):return self._value('date_input',(label,),kw,kw.get('value',date.today()))
    def columns(self,n,**kw):return [self for _ in range(n if isinstance(n,int) else len(n))]
    def tabs(self,n,**kw):return [self for _ in n]
    def expander(self,*a,**kw):return self
    def container(self,*a,**kw):return self
    def file_uploader(self,label,**kw):return self._value('file_uploader',(label,),kw,[] if kw.get('accept_multiple_files') else None)
    def fragment(self,**kw):return lambda fn:fn
    def get_option(self,name):
        # Match the isolated test project's actual Streamlit server configuration.
        # Do not mock the production safety guard away.
        import tomllib
        section,setting=name.split('.',1)
        with (ROOT/'.streamlit/config.toml').open('rb') as f:
            return tomllib.load(f).get(section,{}).get(setting)
    def rerun(self):self.seen.append(('rerun',(),{}))
    def __getattr__(self,name):
        if name in ('title','caption','write','markdown','html','metric','info','warning','error','success','progress','dataframe','download_button','bar_chart','divider','subheader','set_page_config','code'):
            return lambda *a,**kw:self.seen.append((name,a,kw))
        raise AttributeError(name)

class M4Tests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.temp=Path(tmp.name);self.db=self.temp/'db.sqlite3';self.cutoff=date.today().isoformat()
        # Real parsing + source hashes, but small offline fixture. Avoid parsing the
        # 200-page real annual report repeatedly for each UI write-boundary test.
        from test_extraction import objects, StaticLLM
        from extraction import run
        self.root=self.temp;d=self.root/'data'/'Nimble';d.mkdir(parents=True)
        old='Nimble Trust plans to expand Atlas Assist to four markets during the second half of 2023.'
        new='Nimble Trust plans to launch Atlas Assist in the coming months.'
        docs=[(name,raw.replace(old.encode(),new.encode())) for name,raw in objects()]
        class FixtureLLM(StaticLLM):
            def extract(self,payload):
                payload=copy.deepcopy(payload)
                for part in payload['sources']:part['text']=part['text'].replace(new,old)
                out=super().extract(payload)
                for item in out['evidence']:item['quote']=item['quote'].replace(old,new)
                return out
        for name,raw in docs:(d/name).write_bytes(raw)
        initialize(self.db)
        for i,doc in enumerate(docs):
            batch,_=run([doc],FixtureLLM());jid='fixture_'+str(i)
            with connect(self.db) as con:
                con.execute('INSERT INTO app_jobs (job_id,created_at,updated_at,status,files_json,model,max_calls) VALUES (?,?,?,?,?,?,?)',(jid,'1','1','PRELIMINARY','[]','offline-fixture',1))
                con.execute('INSERT INTO app_batches VALUES (?,?,?,?,?,?)',(jid,batch.batch_id,batch.model_dump_json(),'{}','{}','1'))
    def test_four_main_and_two_advanced_navigation_keys(self):
        from legacy_ui_pages import MAIN_PAGES, ADVANCED_PAGES
        self.assertEqual(tuple(MAIN_PAGES),('overview','analyze','results','library'));self.assertEqual(tuple(ADVANCED_PAGES),('review','diagnostics'));self.assertEqual(len(PAGES),6);self.assertEqual(len({x[0] for x in PAGES.values()}),6);self.assertEqual(len({x[1] for x in PAGES.values()}),6)
    def test_readonly_context_and_diagnostics(self):
        before=table_fingerprints(self.db);ds,s=context(self.db,self.root,self.cutoff);d=diagnostics(self.db,self.root,self.cutoff);self.assertEqual(d['integrity'],['ok']);self.assertEqual(ds['counts']['approved'],s['approved_summary']['n']);self.assertEqual(before,table_fingerprints(self.db))
    def test_original_download_uses_verified_hash(self):
        ds,_=context(self.db,self.root,self.cutoff);r=ds['source_corpus']['original_documents'][0];p,raw=read_original(r['sha256'],self.root);import hashlib;self.assertEqual(hashlib.sha256(raw).hexdigest(),r['sha256']);self.assertTrue(p.is_relative_to(self.root))
        with self.assertRaises(ValueError):read_original('nonexistent',self.root)
    def test_review_requires_explicit_confirmation(self):
        before=table_fingerprints(self.db)
        for kind in ('grouping','tracking','research'):
            with self.assertRaisesRegex(ValueError,'confirmation'):submit_review(kind,{},db=self.db,root=self.root,confirmed=False)
        self.assertEqual(before,table_fingerprints(self.db))
    def test_stale_grouping_fails_closed(self):
        before=table_fingerprints(self.db)
        with self.assertRaisesRegex(ValueError,'Stale registry'):submit_review('grouping',{'registry_id':'wrong','reviewer':'Synthetic','decisions':[]},db=self.db,root=self.root,confirmed=True)
        self.assertEqual(before,table_fingerprints(self.db))
    def test_json_import_rejects_nonobject(self):
        with self.assertRaises(ValueError):load_json_bytes(b'[]')
        self.assertEqual(load_json_bytes(b'{"x":1}'),{'x':1})
    def test_grouping_form_actual_save_on_copy(self):
        reg=current_registry(self.db);c=next(x for x in reg['candidates'] if not any(a['source_flags'] for a in x['sources']))
        ui=WidgetDouble({'Grouping decision':'CONFIRM','Candidate commitment':c['commitment_id'],'Confirmed scope':'FEATURE_OR_CAPABILITY','Decision rationale':'Synthetic UI test on copied database only','I reviewed original sources and confirm this grouping decision.':True,'Save grouping decision':True})
        grouping_form(ui,'en',self.db,self.root,self.cutoff,'Synthetic reviewer')
        self.assertFalse([x for x in ui.seen if x[0]=='error']);self.assertTrue(any(x[0]=='rerun' for x in ui.seen));r=read_report(self.db,self.cutoff);self.assertTrue(any(x['commitment_id']==c['commitment_id'] and x['grouping_status']=='CONFIRMED_GROUPING' for x in r['rows']));self.assertEqual(context(self.db,self.root,self.cutoff)[0]['counts']['approved'],0)
    def test_tracking_form_actual_save_on_copy(self):
        r=read_report(self.db,self.cutoff);row=next(x for x in r['rows'] if x['links']);cid=row['commitment_id']
        ui=WidgetDouble({'Commitment':cid,'Review candidate link':True,'Link decision':'SUPPORTED','Link rationale':'Synthetic link review on copied DB only','I reviewed the originals and confirm these are my human judgments.':True,'Save evidence / coverage review':True})
        tracking_form(ui,'en',self.db,self.root,self.cutoff,'Synthetic reviewer')
        self.assertFalse([x for x in ui.seen if x[0]=='error']);r2=read_report(self.db,self.cutoff);self.assertTrue(any(l['review_status']=='SUPPORTED' for x in r2['rows'] for l in x['links'] if x['commitment_id']==cid));self.assertEqual(context(self.db,self.root,self.cutoff)[0]['counts']['approved'],0)
    def test_review_forms_do_not_write_without_submit(self):
        before=table_fingerprints(self.db)
        for lang in ('zh','en'):
            for fn in (grouping_form,tracking_form,research_form):
                ui=WidgetDouble();fn(ui,lang,self.db,self.root,self.cutoff,'Synthetic reviewer');self.assertTrue(ui.seen);self.assertFalse([x for x in ui.seen if x[0]=='error'])
        self.assertEqual(before,table_fingerprints(self.db))
    def test_research_form_approval_uses_backend(self):
        reg=current_registry(self.db);c=next(x for x in reg['candidates'] if not any(a['source_flags'] for a in x['sources']) and all(a['publication_date'] for a in x['sources']));cid=c['commitment_id']
        submit_review('grouping',{'registry_id':reg['registry_id'],'reviewer':'Synthetic','decisions':[{'action':'CONFIRM','candidate_ids':[cid],'rationale':'Synthetic UI test','scope':'FEATURE_OR_CAPABILITY'}]},db=self.db,root=self.root,cutoff=self.cutoff,confirmed=True)
        r=read_report(self.db,self.cutoff);ref=next(a for a in template(r)['references'] if a['commitment_id']==cid)
        from evaluation import digest
        prefix='m4_r_'+digest([r['report_id'],cid])[:20];values={'Commitment':cid,'Inclusion decision':'APPROVE','Inclusion / exclusion rationale':'Synthetic test inclusion','Research scope':'AI','Scope rationale (source locator)':'Synthetic source locator test','Outcome rationale (including if unresolved)':'Synthetic unresolved outcome','I confirm the original sources, coding and inclusion decision.':True,'Save research review':True}
        for f in FIELDS:values.update({prefix+f+'value':None,prefix+f+'why':'Synthetic code not assessed',prefix+f+'anchors':[ref['anchors'][0]['anchor_id']]})
        ui=WidgetDouble(values);research_form(ui,'en',self.db,self.root,self.cutoff,'Synthetic reviewer');self.assertFalse([x for x in ui.seen if x[0]=='error']);self.assertEqual(context(self.db,self.root,self.cutoff)[0]['counts']['approved'],1)
        row=next(x for x in read_dataset(self.db,self.cutoff,self.root)['rows'] if x['commitment_id']==cid);self.assertIsNone(row['public_signal_observed']);self.assertIsNone(row['success']);self.assertIsNone(row['roi'])
    def test_all_routes_bilingual_headless(self):
        # Unified routing against actual saved data. No actual UI/browser claimed.
        import importlib
        if not DEFAULT_DB.exists():self.skipTest('Project DB unavailable')
        script=ROOT/'demo'/'bankai.py';before=table_fingerprints(DEFAULT_DB)
        for lang in ('zh','en'):
            for page in PAGES:
                with self.subTest(lang=lang,page=page):
                    fake=WidgetDouble({'m4_language_v4':lang});fake.session_state['m4_nav']=page
                    with patch.dict(sys.modules,{'streamlit':fake}):
                        sys.modules.pop('research_workbench',None);sys.modules.pop('research_showcase_en',None)
                        runpy.run_path(str(script),run_name='__main__')
                    self.assertTrue(fake.seen);self.assertFalse([x for x in fake.seen if x[0]=='error'],str([x for x in fake.seen if x[0]=='error']))
        self.assertEqual(before,table_fingerprints(DEFAULT_DB))
    def test_refined_dashboard_navigation_and_live_metrics(self):
        from legacy_ui_pages import dashboard
        ds,_=context(self.db,self.root,self.cutoff);ui=WidgetDouble();before=table_fingerprints(self.db)
        dashboard(ui,'en',self.db,self.root,self.cutoff)
        from bs4 import BeautifulSoup
        metrics={card.select_one('.bankai-kpi-label').get_text():int(card.select_one('.bankai-kpi-value').get_text()) for n,a,k in ui.seen if n in ('markdown','html') and 'bankai-kpi-grid' in a[0] for card in BeautifulSoup(a[0],'html.parser').select('.bankai-kpi')}
        self.assertEqual(metrics['Tracked commitments'],ds['counts']['tracked'])
        self.assertEqual(metrics['Approved commitments'],0)
        button=next(k for n,a,k in ui.seen if n=='button' and k.get('key')=='dash_results');button['on_click'](*button['args'],**button['kwargs']);self.assertEqual(ui.session_state['m4_nav'],'results')
        self.assertEqual(before,table_fingerprints(self.db))
    def test_refined_library_reanalysis_requires_consent(self):
        from legacy_ui_pages import library, analyze_page
        ui=WidgetDouble();before=table_fingerprints(self.db);library(ui,'en',self.db,self.root,self.cutoff)
        button=next(k for n,a,k in ui.seen if n=='button' and k.get('key')=='lib_analyze');button['on_click'](*button['args'],**button['kwargs']);self.assertEqual(ui.session_state['m4_nav'],'analyze')
        ui.values['ref_start']=True
        with patch('legacy_ui_pages.submit_job') as submit,patch('legacy_ui_pages.start_worker') as worker:
            analyze_page(ui,'en',self.db,self.root,self.cutoff);submit.assert_not_called();worker.assert_not_called()
        self.assertEqual(before,table_fingerprints(self.db))
    def test_refined_results_trace_and_review_navigation(self):
        from legacy_ui_pages import results_page
        ds,_=context(self.db,self.root,self.cutoff);row=next(x for x in ds['rows'] if x['links']);cid=row['commitment_id'];ui=WidgetDouble();ui.session_state['m4_trace_target']=cid
        before=table_fingerprints(self.db);results_page(ui,'en',self.db,self.root,self.cutoff)
        self.assertTrue(any(n=='write' and a and a[0]==row['statement'] for n,a,k in ui.seen))
        self.assertTrue(any(n=='write' and a and a[0]==row['links'][0]['pairs'][0]['later_anchor']['original_quote'] for n,a,k in ui.seen))
        button=next(k for n,a,k in ui.seen if n=='button' and k.get('key')=='review_'+cid);button['on_click'](*button['args'],**button['kwargs']);self.assertEqual(ui.session_state['m4_review_target'],cid)
        review_center(ui,'en',self.db,self.root,self.cutoff);self.assertEqual(ui.session_state['m4_r_cid'],cid);self.assertEqual(before,table_fingerprints(self.db))
    def test_refined_statistics_guard_and_saved_analysis_bilingual(self):
        from legacy_ui_pages import results_page
        before=table_fingerprints(self.db)
        for lang in ('en','zh'):
            ui=WidgetDouble();ui.session_state['m4_result_mode']='statistics';results_page(ui,lang,self.db,self.root,self.cutoff)
            self.assertTrue(any(n=='info' and ('No approved research sample' in a[0] or '尚無正式核准研究樣本' in a[0]) for n,a,k in ui.seen))
            ui=WidgetDouble();ui.session_state.update(m4_result_mode='saved',m4_result_job='fixture_0')
            with patch('legacy_ui_pages.submit_repair') as submit,patch('legacy_ui_pages.summarize_existing_job') as summary:
                results_page(ui,lang,self.db,self.root,self.cutoff);submit.assert_not_called();summary.assert_not_called()
            self.assertTrue(any(n in ('markdown','html') and 'bankai-kpi-grid' in a[0] for n,a,k in ui.seen))
        self.assertEqual(before,table_fingerprints(self.db))
    def test_refined_fragment_action_updates_route(self):
        from legacy_ui_pages import fragment_action
        ui=WidgetDouble({'click':True});fragment_action(ui,'Open','results','click',m4_result_job='fixture_0')
        self.assertEqual(ui.session_state['m4_nav'],'results');self.assertTrue(any(n=='rerun' for n,a,k in ui.seen))
    def test_refinement_v2_matched_default_and_search(self):
        from legacy_ui_pages import results_page, evidence_first, comparison_label
        ds,_=context(self.db,self.root,self.cutoff);matched=next(x for x in ds['rows'] if x['links']);cid=matched['commitment_id'];before=table_fingerprints(self.db)
        self.assertTrue(evidence_first(ds['rows'])[0]['links'])
        for lang in ('en','zh'):
            ui=WidgetDouble();results_page(ui,lang,self.db,self.root,self.cutoff)
            self.assertTrue(any(n=='write' and a[0]==matched['statement'] for n,a,k in ui.seen))
            self.assertTrue(any(n=='markdown' and 'bankai-role' in a[0] for n,a,k in ui.seen))
        ui=WidgetDouble({'ref_evidence_mode_None':'matched','ref_search_None':matched['initiative']});results_page(ui,'en',self.db,self.root,self.cutoff)
        self.assertTrue(any(n=='write' and a[0]==matched['statement'] for n,a,k in ui.seen))
        ui=WidgetDouble({'ref_evidence_mode_None':'unmatched'});results_page(ui,'en',self.db,self.root,self.cutoff)
        self.assertFalse(any(n=='write' and a[0]==matched['statement'] for n,a,k in ui.seen))
        self.assertEqual(before,table_fingerprints(self.db))
    def test_refinement_v2_real_fargo_visible_and_traceable(self):
        from legacy_ui_pages import dashboard, results_page, evidence_metrics
        if not DEFAULT_DB.exists():self.skipTest('Project DB unavailable')
        ds,_=context(DEFAULT_DB,ROOT,self.cutoff);matches=[r for r in ds['rows'] if any('600 million' in v for v,e,a in evidence_metrics(r))]
        if not matches:self.skipTest('Historical Fargo candidate not present in this project snapshot')
        row=matches[0];cid=row['commitment_id'];before=table_fingerprints(DEFAULT_DB)
        for lang in ('en','zh'):
            ui=WidgetDouble();dashboard(ui,lang,DEFAULT_DB,ROOT,self.cutoff)
            button=next(k for n,a,k in ui.seen if n=='button' and k.get('key')=='dash_evidence_'+cid)
            button['on_click'](*button['args'],**button['kwargs']);self.assertEqual(ui.session_state['m4_trace_target'],cid)
            ui.seen=[];results_page(ui,lang,DEFAULT_DB,ROOT,self.cutoff)
            self.assertTrue(any(n=='markdown' and 'bankai-number' in a[0] and '600 million' in a[0] for n,a,k in ui.seen))
            self.assertTrue(any(n=='write' and 'nearly 600 million' in str(a[0]) for n,a,k in ui.seen))
        ui=WidgetDouble({'ref_search_None':'600 million'});results_page(ui,'en',DEFAULT_DB,ROOT,self.cutoff)
        self.assertTrue(any(n=='write' and 'nearly 600 million' in str(a[0]) for n,a,k in ui.seen))
        self.assertEqual(before,table_fingerprints(DEFAULT_DB))
    def test_v4_kpi_markup_live_values_and_escape(self):
        from ui_components import kpi_html
        from bs4 import BeautifulSoup
        m=BeautifulSoup(kpi_html([('blue','<unsafe>',42,'A & B','bank')]),'html.parser')
        self.assertEqual(m.select_one('.bankai-kpi-label').get_text(),'<unsafe>')
        self.assertEqual(m.select_one('.bankai-kpi-value').get_text(),'42')
        self.assertEqual(m.select_one('.bankai-kpi-note').get_text(),'A & B')
        self.assertIsNone(m.find('unsafe'))
        self.assertIsNone(m.select_one('.bankai-kpi-icon'))
        self.assertIsNone(m.select_one('svg'))
        self.assertEqual(m.select_one('.bankai-kpi-digits').get_text(),'42')

    def test_v41_native_vertical_spacing_and_no_orphan_icons(self):
        from ui_components import CSS_PATH
        import re
        css=CSS_PATH.read_text(encoding='utf-8')
        for rule in re.findall(r'\[data-testid="stMainBlockContainer"\][^{]*\{([^}]+)\}',css):
            self.assertNotRegex(rule,r'(?<![\w-])padding(?:-top|-bottom|-block(?:-start|-end)?)?\s*:')
        self.assertNotIn('.bankai-kpi-icon',css)

    def test_v4_no_results_recovery_keeps_data_and_evidence(self):
        from legacy_ui_pages import results_page
        ui=WidgetDouble({'ref_search_None':'no_such_initiative_123'})
        ui.session_state['ref_search_None']='no_such_initiative_123'
        before=table_fingerprints(self.db)
        results_page(ui,'en',self.db,self.root,self.cutoff)
        reset=next(k for n,a,k in ui.seen if n=='button' and k.get('key')=='ref_empty_reset_None')
        reset['on_click'](*reset['args'])
        self.assertEqual(ui.session_state['ref_search_None'],'')
        ui.values.clear();ui.seen.clear();results_page(ui,'en',self.db,self.root,self.cutoff)
        self.assertTrue(any(n in ('markdown','html') and 'bankai-kpi-grid' in a[0] for n,a,k in ui.seen))
        self.assertTrue(any(n=='markdown' and 'bankai-role' in a[0] and 'Follow-up evidence' in a[0] for n,a,k in ui.seen))
        self.assertEqual(before,table_fingerprints(self.db))

    def test_v5_dashboard_distribution_and_next_action(self):
        from ui_components import distribution_html, brand_html
        from bs4 import BeautifulSoup
        from legacy_ui_pages import dashboard
        from jobs import list_jobs

        def button(ui,key):
            matches=[k for n,a,k in ui.seen if n=='button' and k.get('key')==key]
            self.assertEqual(len(matches),1,f'Expected one dashboard action: {key}')
            return matches[0]

        def check(db,root,lang):
            ds,stats=context(db,root,self.cutoff)
            ui=WidgetDouble();dashboard(ui,lang,db,root,self.cutoff)
            m=next(a[0] for n,a,k in ui.seen if n=='html' and 'bankai-distribution-bar' in a[0])
            soup=BeautifulSoup(m,'html.parser')
            self.assertEqual(sum(int(x.get_text()) for x in soup.select('.bankai-distribution-item b')),sum(stats['candidate_tracking_counts'].values()))
            c=ds['source_corpus']
            blocked=[j for j in list_jobs(db=db,limit=1000) if j['status']=='BLOCKED']
            pending=c['analyzed_original_documents']<c['distinct_original_documents']
            if blocked:
                b=button(ui,'dash_blocked_job');b['on_click'](*b['args'],**b['kwargs'])
                self.assertEqual(ui.session_state['m4_nav'],'analyze')
                self.assertEqual(ui.session_state['m4_active_job'],blocked[0]['job_id'])
                self.assertNotIn('dash_library',[k.get('key') for n,a,k in ui.seen if n=='button'])
            elif pending:
                b=button(ui,'dash_library');b['on_click'](*b['args'],**b['kwargs'])
                self.assertEqual(ui.session_state['m4_nav'],'library')
                self.assertEqual(ui.session_state['ref_lib_status'],'pending')
            elif ds['counts']['pending']>0:
                b=button(ui,'dash_next_review');b['on_click'](*b['args'],**b['kwargs'])
                self.assertEqual(ui.session_state['m4_nav'],'review')
            else:
                b=button(ui,'dash_library');b['on_click'](*b['args'],**b['kwargs'])
                self.assertEqual(ui.session_state['m4_nav'],'library')

        # Verify the project with its actual corpus, regardless of growth.
        for lang in ('en','zh'):
            with self.subTest(corpus='project',lang=lang):check(DEFAULT_DB,ROOT,lang)
        # Exercise the pending branch independently of live project state.
        extra=self.root/'data'/'Nimble'/'unprocessed.txt'
        extra.write_text('New unprocessed source for dashboard routing regression.',encoding='utf8')
        c=context(self.db,self.root,self.cutoff)[0]['source_corpus']
        self.assertLess(c['analyzed_original_documents'],c['distinct_original_documents'])
        self.assertFalse([j for j in list_jobs(db=self.db,limit=1000) if j['status']=='BLOCKED'])
        for lang in ('en','zh'):
            with self.subTest(corpus='unprocessed fixture',lang=lang):check(self.db,self.root,lang)
        # Quality review takes priority when both conditions are true.
        with connect(self.db) as con:
            con.execute("UPDATE app_jobs SET status='BLOCKED' WHERE job_id='fixture_0'")
        for lang in ('en','zh'):
            with self.subTest(corpus='blocked + unprocessed fixture',lang=lang):check(self.db,self.root,lang)
        self.assertEqual(distribution_html([('A',0,'blue')]),'')
        self.assertIn('&lt;unsafe&gt;',distribution_html([('<unsafe>',2,'teal')]))
        self.assertIsNone(BeautifulSoup(brand_html('Research'),'html.parser').find('svg'))

    def test_gold_editor_shows_original_text_not_predictions(self):
        from legacy_ui_pages import review_editor
        r=read_report(self.db,self.cutoff);h=r['documents'][0]['file_sha256'];scope,text=build_scope(self.root,self.db,[h],self.cutoff);review=empty_review(scope);ui=WidgetDouble();review_editor(ui,'en',scope,text,review,'test_gold');self.assertTrue(any(x[0]=='text_area' and x[2].get('disabled') for x in ui.seen));self.assertFalse(review['independent_source_review'])
        with self.assertRaises(ValueError):validate_review(review,scope,text)

class BilingualNavigationUiTests(unittest.TestCase):
    def test_summary_language_switch_preserves_source_and_composite_boundary(self):
        from legacy_ui_pages import commitment_navigation
        from test_extraction import AnalysisModeNavigationTests
        from models import Evidence
        quote='Nimble Trust plans to expand Atlas Assist to four markets during the second half of 2023.'
        e=Evidence(evidence_id='e',document_id='d',section_id='s',source_locator='1',verbatim_quote=quote,evidence_type='COMMITMENT',navigation=AnalysisModeNavigationTests.nav())
        a={'job_id':'job','evidence_id':'e','selected_quote':quote}
        row={'source_anchors':[a],'statement':quote}
        for lang in ('zh','en'):
            title,summary,ai=commitment_navigation(row,{('job','e'):e},lang)
            self.assertEqual(title,e.navigation['title_'+lang]);self.assertEqual(summary,e.navigation['summary_'+lang]);self.assertTrue(ai)
        a['selected_quote']='plans to expand Atlas Assist';self.assertFalse(commitment_navigation(row,{('job','e'):e},'zh')[2])

    def test_card_navigation_uses_saved_metadata_without_new_api(self):
        from legacy_ui_pages import results_page,context
        from test_extraction import AnalysisModeNavigationTests
        from models import ResearchBatch
        case=M4Tests('test_refinement_v2_matched_default_and_search');case.setUp();self.addCleanup(case.doCleanups)
        # Fixture uses a changed quote, so provide summaries explicitly grounded in it.
        nav={'title_zh':'計畫推出 Atlas Assist','title_en':'Plans to launch Atlas Assist',
             'summary_zh':'Nimble Trust 計畫在未來幾個月推出 Atlas Assist。','summary_en':'Nimble Trust plans to launch Atlas Assist in the coming months.'}
        with connect(case.db) as con:
            rows=con.execute('SELECT job_id,batch_json FROM app_batches').fetchall()
            for row in rows:
                b=ResearchBatch.model_validate_json(row['batch_json'])
                for e in b.evidence:
                    if e.evidence_type.value=='COMMITMENT':e.navigation=nav
                con.execute('UPDATE app_batches SET batch_json=? WHERE job_id=?',(b.model_dump_json(),row['job_id']))
        before=table_fingerprints(case.db)
        for lang in ('zh','en'):
            ui=WidgetDouble({'ref_search_None':nav['title_'+lang]})
            with patch('legacy_ui_pages.summarize_existing_job') as summary,patch('legacy_ui_pages.start_worker') as worker:
                results_page(ui,lang,case.db,case.root,case.cutoff);summary.assert_not_called();worker.assert_not_called()
            self.assertTrue(any(n=='button' and a[0]==nav['title_'+lang] for n,a,k in ui.seen))
            self.assertTrue(any(n=='write' and a[0]==nav['summary_'+lang] for n,a,k in ui.seen))
        self.assertEqual(before,table_fingerprints(case.db))
