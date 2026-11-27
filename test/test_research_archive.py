import csv,io,json,os,sys,tempfile,unittest,shutil
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'code'))
from research_archive import load,render,csv_cases,acquired_filing_keys,load_case_summaries,FILES,ROOT_REL,source_index,evidence_origin,case_evidence_status,distinct_display_anchors,localized_select,valid_external_lead,show_readable_evidence,fact_display_kind,fact_display_label,case_views,initiative_counts,followed_detail_ids,FOLLOWUP_STATUSES
from workspace import Workspace
from test_ui import WidgetDouble
from retrieval import require_sec_contact
from baseline import sha

class ArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.data=load(ROOT)
    def test_actual_archive_counts_and_nulls(self):
        s,r,o,g=self.data;self.assertEqual((len(s.sources),len(s.facts),len(r['rows']),len(g['records'])),(25,1021,22,48));self.assertEqual(r['summary']['stated_fields'],34);self.assertEqual(len(r['dispositions']),78);self.assertEqual(r['summary']['mature_12_month_proxy'],15);self.assertEqual(r['summary']['mature_24_month_proxy'],10);self.assertTrue(all(c['positive_value_signal'] is None and not c['formal_eligible'] for c in r['rows']));self.assertEqual(len(o['reviewed_passages']),2)
    def test_value_lead(self):
        s,r,o,g=self.data;lead=next(x for x in o['reviewed_passages'] if '75%' in x['quote']);self.assertEqual(sha(lead['quote']),lead['block_sha256']);self.assertEqual(lead['window'],'WITHIN_24_MONTH_PROXY_ONLY');self.assertFalse(lead['formal_pair'])
    def test_csv(self):
        rows=list(csv.DictReader(io.StringIO(csv_cases(self.data[1]))));self.assertEqual(len(rows),22);self.assertTrue(all(x['formal_eligible']=='False' and x['positive_value_signal']=='' for x in rows))
    def test_tampered_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/ROOT_REL;p.mkdir(parents=True)
            for n in (*FILES,'research_archive_manifest.json'):shutil.copy(ROOT/ROOT_REL/n,p/n)
            (p/FILES[5]).write_text('{}')
            with self.assertRaises(ValueError):load(tmp)
    def test_bilingual_routes(self):
        for lang in ('zh','en'):
            for page in ('overview','library','results'):
                with self.subTest(lang=lang,page=page):
                    st=WidgetDouble();render(st,lang,None,ROOT,None,page,lambda *a:self.fail('Unexpected formal route'));self.assertTrue(st.seen);self.assertFalse(any(x[0]=='error' for x in st.seen))
    def test_library_does_not_claim_all_supplemental_content_unacquired(self):
        for lang,label in (('en','Supplemental filing inventory (not formally included)'),('zh','補充申報清單（尚未正式納入研究）')):
            st=WidgetDouble({'archive_library_inventory':True});render(st,lang,None,ROOT,None,'library',lambda *a:self.fail('Unexpected formal route'))
            self.assertTrue(any(n=='subheader' and a[0]==label for n,a,k in st.seen))
    def test_library_dates_and_default_hidden_inventory(self):
        expected={'2023-07-10','2025-08-13','2023-09-18','2024-10-10','2025-10-27','2025-10-21','2023-10-24','2022-10-24'}
        for lang,typ,press,day,doc,url,local in [('en','Type','Press release','Document date / year','Document','Source URL','Local file · URL not recorded'),('zh','類型','新聞稿','文件日期／年度','文件','來源網址','本機文件 · 未記錄網址')]:
            st=WidgetDouble();render(st,lang,None,ROOT,None,'library',lambda *a:self.fail('Unexpected formal route'))
            tables=[a[0] for n,a,k in st.seen if n=='dataframe'];self.assertEqual(len(tables),1)
            rows=[x for x in tables[0] if x[typ]==press];self.assertEqual(len(rows),9);self.assertEqual({x[day] for x in rows},expected)
            self.assertTrue(all(x[doc] for x in rows));self.assertEqual(sum(x[url]==local for x in rows),2)
            self.assertEqual(len(tables[0]),25)

    def test_overview_actions_and_counts(self):
        for lang in ('en','zh'):
            st=WidgetDouble();render(st,lang,None,ROOT,None,'overview',lambda *a:self.fail('Unexpected formal route'))
            metrics=[a[1] for n,a,k in st.seen if n=='metric'];self.assertEqual(metrics,[25,8,1021,3,6])
            for key,route in [('archive_start','analyze'),('archive_results','results')]:
                b=next(k for n,a,k in st.seen if n=='button' and k.get('key')==key)
                b['on_click'](*b['args'],**b['kwargs']);self.assertEqual(st.session_state['m4_nav'],route)
    def test_dashboard_counts_and_unique_initiative_identity(self):
        s,r,o,_=self.data;sm=load_case_summaries(ROOT,r);_,_,_,statuses,scopes=case_views(r,o,sm)
        self.assertEqual(initiative_counts(s,r,statuses,scopes),(8,3))
        self.assertEqual(initiative_counts(s,r,statuses,scopes,'US_Bancorp'),(5,2))
        self.assertEqual(initiative_counts(s,r,statuses,scopes,'Wells_Fargo'),(3,1))
        self.assertEqual(initiative_counts(s,r,statuses,scopes,'Citi'),(0,0))
        self.assertEqual(initiative_counts(s,r,statuses,scopes,'Bank_of_America'),(0,0))
        duplicate=dict(r,rows=r['rows']+r['rows']);self.assertEqual(initiative_counts(s,duplicate,statuses,scopes),(8,3))
        matched={x['scope'] for x in r['rows'] if scopes[x['origin_fact_id']]=='AI' and statuses[x['origin_fact_id']] in FOLLOWUP_STATUSES}
        self.assertEqual(matched,{'AI use in call-center operations','AI-supported software development and testing','Fargo customer rollout'})
        for lang,expected in [('zh',['已分析文件','已辨識 AI 計畫','已辨識計畫細節','具有後續證據的計畫','具有後續證據的計畫細節']),('en',['Analyzed Documents','Identified AI Initiatives','Identified Initiative Details','Initiatives with Follow-up Evidence','Initiative Details with Follow-up Evidence'])]:
            st=WidgetDouble();render(st,lang,None,ROOT,None,'overview',lambda *a:self.fail('Unexpected formal route'))
            self.assertEqual([a[0] for n,a,k in st.seen if n=='metric'],expected)
            table=next(a[0] for n,a,k in st.seen if n=='dataframe');self.assertEqual([sum(row[col] for row in table) for col in expected],[25,8,1021,3,6])
            st=WidgetDouble({'archive_scope_'+lang:'AI','archive_has_followup':True});render(st,lang,None,ROOT,None,'results',lambda *a:self.fail('Unexpected formal route'))
            self.assertTrue(any(n=='write' and a[0] in ('3 matching cases','符合篩選：3 個案例') for n,a,k in st.seen))
        with patch('research_archive.load_case_summaries',side_effect=ValueError('bad evidence')):
            st=WidgetDouble();render(st,'en',None,ROOT,None,'overview',lambda *a:self.fail('Unexpected formal route'))
            self.assertEqual([a[1] for n,a,k in st.seen if n=='metric'],[25,'—',1021,'—','—'])

    def test_followed_detail_ids_are_distinct_original_records(self):
        s,r,o,_=self.data;sm=load_case_summaries(ROOT,r);_,_,_,statuses,scopes=case_views(r,o,sm)
        found=followed_detail_ids(s,r,statuses,scopes)
        expected={'AI use in call-center operations','AI-supported software development and testing','Fargo customer rollout','Integrate tokenized deposits and smart contracts for cash management and trade finance','Strengthen regulatory reporting and data remediation','Bring digital onboarding into branches'}
        self.assertEqual({x['scope'] for x in r['rows'] if x['origin_fact_id'] in found},expected)
        self.assertEqual(len(found),6)
        self.assertTrue(found <= {x.fact_id for x in s.facts})
        self.assertEqual(sum(scopes[k]=='AI' for k in found),3)
        self.assertEqual(sum(scopes[k]=='DIGITAL' for k in found),3)
        self.assertEqual(followed_detail_ids(s,dict(r,rows=r['rows']*2),statuses,scopes),found)
        for bank,n in [('US_Bancorp',2),('Wells_Fargo',2),('Citi',2),('Bank_of_America',0)]:
            self.assertEqual(len(followed_detail_ids(s,r,statuses,scopes,bank)),n)
        self.assertEqual(followed_detail_ids(s,r,{},scopes),set())
        self.assertEqual(followed_detail_ids(s,r,statuses,{}),set())
        row=r['rows'][0];bad=dict(row,issuer_id='Other')
        self.assertEqual(followed_detail_ids(s,dict(r,rows=[bad]),{row['origin_fact_id']:'PROGRESS'},scopes),set())

    def test_metric_help_and_deployment_display_semantics(self):
        s,r,_,_=self.data
        observed=[f for f in s.facts if f.kind=='DEPLOYMENT' and f.modality=='OBSERVED']
        uncertain=[f for f in s.facts if f.kind=='DEPLOYMENT' and f.modality!='OBSERVED']
        self.assertEqual((len(observed),len(uncertain)),(265,9))
        self.assertTrue(all(fact_display_kind(f)=='DEPLOYMENT' for f in observed))
        self.assertTrue(all(fact_display_kind(f)=='DEPLOYMENT_UNCONFIRMED' for f in uncertain))
        for lang,live,pending in [('zh','已部署功能','部署計畫或狀態待確認'),('en','Deployed features','Planned or unconfirmed deployments')]:
            self.assertEqual(fact_display_label(observed[0],lang),live)
            self.assertEqual(fact_display_label(uncertain[0],lang),pending)
            st=WidgetDouble();render(st,lang,None,ROOT,None,'overview',lambda *a:self.fail('Unexpected formal route'))
            self.assertTrue(all(k.get('help') for n,a,k in st.seen if n=='metric'))
            bank=uncertain[0].issuer_id
            for kind,expected in [('DEPLOYMENT',live),('DEPLOYMENT_UNCONFIRMED',pending)]:
                st=WidgetDouble({'archive_issuer_'+lang:bank,'archive_show_raw':True,'archive_kind_'+bank+'_'+lang:kind});render(st,lang,None,ROOT,None,'results',lambda *a:self.fail('Unexpected formal route'))
                selector=next(k for n,a,k in st.seen if n=='selectbox' and k.get('key')=='archive_kind_'+bank+'_'+lang)
                self.assertEqual(selector['format_func'](kind),expected)
                count=next(a[1] for n,a,k in st.seen if n=='metric')
                self.assertEqual(count,sum(f.issuer_id==bank and fact_display_kind(f)==kind for f in s.facts))

    def test_upload_bank_language(self):
        from ui_pages import _r51_document_review,_r51_documents
        class BankWidget(WidgetDouble):
            def expander(self,*a,**kw):
                self.seen.append(('expander',a,kw));return self
        with tempfile.TemporaryDirectory() as tmp:
            ws=Workspace(Path(tmp))
            from test_b2 import RAW,setup_source
            _,source,*_=setup_source()
            (Path(tmp)/'data').mkdir();(Path(tmp)/source['path']).write_bytes(RAW)
            (Path(tmp)/'docs').mkdir();(Path(tmp)/'docs/source_registry.json').write_text(json.dumps({'version':'r2-source-registry-1','sources':[source]}))
            proposal={'sha256':'a'*64,'name':'sample.txt','candidates':[],'excerpt':'Sample','suggested_issuer':'NEW','suggested_name':'Sample Bank','source_type':'OTHER','fiscal_year':None}
            for lang,heading,confirmation,add in [('zh','上傳文件與新增銀行','確認文件所屬銀行','新增銀行'),('en','Upload documents and add banks','Confirm document bank','Add new bank')]:
                st=BankWidget();_r51_documents(st,lang,ws);_r51_document_review(st,lang,ws,proposal,b'sample')
                self.assertTrue(any(n=='expander' and a[0]==heading for n,a,k in st.seen))
                sel=next(k for n,a,k in st.seen if n=='selectbox' and a[0]==confirmation)
                self.assertEqual(sel['format_func']('NEW'),add)

    def test_case_precedes_raw_search_and_bilingual_codes(self):
        case=self.data[1]['rows'][4]['origin_fact_id']
        for lang,feature in [('en','Specificity'),('zh','具體程度')]:
            default=WidgetDouble({'archive_case_v2___False_'+lang:case});render(default,lang,None,ROOT,None,'results',lambda *a:self.fail('Unexpected formal route'))
            self.assertFalse(any(k.get('key')=='archive_query' for n,a,k in default.seen))
            self.assertFalse(any(n=='dataframe' for n,a,k in default.seen))
            st=WidgetDouble({'archive_case_v2___False_'+lang:case,'archive_case_details_'+case:True,'archive_show_raw':True,'archive_query':'no-such-bankai-evidence-84f6'});render(st,lang,None,ROOT,None,'results',lambda *a:self.fail('Unexpected formal route'))
            keys=[k.get('key') for n,a,k in st.seen];self.assertLess(keys.index('archive_cases_export'),keys.index('archive_query'))
            table=next(a[0] for n,a,k in st.seen if n=='dataframe');self.assertIn(feature,str(table))
            self.assertIn(0,[a[1] for n,a,k in st.seen if n=='metric'])
            export=next(a[1] for n,a,k in st.seen if n=='download_button' and k.get('key')=='archive_cases_export');self.assertEqual(len(list(csv.DictReader(io.StringIO(export)))),22)

    def test_case_scope_filter_and_raw_bank_binding(self):
        s,r,o,_=self.data;bank='Wells_Fargo';v=next(x for x in r['rows'] if x['scope']=='Launch Vantage for commercial clients');case=v['origin_fact_id']
        for top in ('',bank):
            st=WidgetDouble({'archive_issuer_en':top,'archive_case_v2_'+top+'__False_en':case,'archive_show_raw':True});render(st,'en',None,ROOT,None,'results',lambda *a:self.fail('Unexpected formal route'))
            n=next(a[1] for k,a,kw in st.seen if k=='metric');self.assertEqual(n,sum(x.issuer_id==bank for x in s.facts))
            self.assertTrue(any(n=='subheader' and a[0]=='Search candidate evidence · Wells Fargo' for n,a,k in st.seen))
            self.assertFalse(any(n=='write' and isinstance(a[0],str) and a[0].startswith('Citigroup · ') for n,a,k in st.seen))
        selected=WidgetDouble({'archive_issuer_en':bank,'archive_scope_en':'AI','archive_has_followup':True});render(selected,'en',None,ROOT,None,'results',lambda *a:self.fail('Unexpected formal route'))
        select=next(k for n,a,k in selected.seen if n=='selectbox' and k.get('key')=='archive_case_v2_Wells_Fargo_AI_True_en')
        self.assertIn('Wells Fargo',select['format_func'](case));self.assertNotIn('Indirect lead',select['format_func'](case))

    def test_sources_resolve_per_anchor_and_duplicates_are_display_only(self):
        s,r,o,_=self.data;index=source_index(s,Workspace(ROOT));summaries=load_case_summaries(ROOT,r)
        self.assertEqual(len(index),25);self.assertTrue(all(x['name'] for x in index.values()))
        anchors=[b for x in r['rows'] for b in x['baseline_anchors']]+[b for x in r['rows'] for l in x['followups'] for b in l['anchors']]+o['reviewed_passages']+[b for x in summaries.values() for b in x.get('supplemental_evidence',[])]
        for b in anchors:
            self.assertIn(b['file_sha256'],index)
            for lang in ('zh','en'):
                title,url,loc,name=evidence_origin(index,b,lang);self.assertTrue(name);self.assertIn(index[b['file_sha256']]['issuer'],title);self.assertEqual(loc,b['locator'])
        v=next(x for x in r['rows'] if x['scope']=='Launch Vantage for commercial clients');b=v['baseline_anchors'];self.assertEqual(len(b),2);self.assertEqual(len(distinct_display_anchors(b)),1)
        case=v['origin_fact_id'];st=WidgetDouble({'archive_case_v2___False_zh':case});render(st,'zh',None,ROOT,None,'results',lambda *a:self.fail('Unexpected formal route'))
        text=str(st.seen);self.assertIn('2023 · 年報 · PDF 第 8 頁',text);self.assertIn('2022 · 年報 · PDF 第 8 頁',text);self.assertIn('2025 · 年報 · PDF 第 8 頁',text);self.assertNotIn('BASELINE_OR_EARLIER',text);self.assertNotIn('block 9',text)
        self.assertEqual(len([a for n,a,k in st.seen if n=='write' and a[0]==b[0]['quote']]),1)

    def test_stale_case_cannot_cross_issuer_and_supplementary_quotes_replay(self):
        from extraction import r2_read_registered
        s,r,o,_=self.data;v=next(x for x in r['rows'] if x['scope']=='Launch Vantage for commercial clients')
        st=WidgetDouble({'archive_issuer_en':'Citi','archive_case_v2_Citi__False_en':v['origin_fact_id'],'archive_show_raw':True});render(st,'en',None,ROOT,None,'results',lambda *a:self.fail('Unexpected formal route'))
        self.assertTrue(any(n=='subheader' and a[0]=='Search candidate evidence · Citigroup' for n,a,k in st.seen))
        self.assertFalse(any(n=='subheader' and a[0]==v['scope'] for n,a,k in st.seen))
        reg={x['file_sha256']:x for x in Workspace(ROOT).originals()}; cache={}
        for row in load_case_summaries(ROOT,r).values():
            for b in row.get('supplemental_evidence',[]):
                h=b['file_sha256']
                if h not in cache:cache[h]=r2_read_registered(ROOT,reg[h])
                block=next(x for x in cache[h].blocks if x.block_id==b['block_id'])
                self.assertEqual(block.text,b['quote']);self.assertEqual(block.locator,b['locator']);self.assertEqual(sha(block.text),b['block_sha256'])

    def test_supplementary_leads_and_scope_not_formal(self):
        from collections import Counter
        s,r,o,_=self.data;sm=load_case_summaries(ROOT,r)
        self.assertEqual(Counter(x['display_scope'] for x in sm.values()),{'AI':8,'DIGITAL':10,'UNCERTAIN':4})
        self.assertEqual(sum(len(x.get('supplemental_evidence',[])) for x in sm.values()),7)
        self.assertEqual(sum(bool(x.get('supplemental_evidence')) for x in sm.values()),5)
        statuses=Counter(case_evidence_status(x,[b for b in o['reviewed_passages'] if b['origin_fact_id']==x['origin_fact_id']]+sm[x['origin_fact_id']].get('supplemental_evidence',[])+sm[x['origin_fact_id']].get('external_leads',[])) for x in r['rows'])
        self.assertEqual(statuses,{'VALUE':3,'PROGRESS':3,'RELATED':5,'CONTINUATION':2,'EARLIER':1,'NONE':8})
        self.assertTrue(all(not x['formal_eligible'] and x['positive_value_signal'] is None for x in r['rows']))
        none=next(x for x in r['rows'] if case_evidence_status(x,sm[x['origin_fact_id']].get('supplemental_evidence',[])+sm[x['origin_fact_id']].get('external_leads',[]))=='NONE');st=WidgetDouble({'archive_case_v2___False_en':none['origin_fact_id']});render(st,'en',None,ROOT,None,'results',lambda *a:self.fail('Unexpected formal route'))
        self.assertTrue(any(n=='info' and 'outcome unknown' in a[0] for n,a,k in st.seen))

    def test_language_switch_preserves_choice_and_refreshes_labels(self):
        st=WidgetDouble({'example_en':'AI'});opts=['','AI','DIGITAL']
        self.assertEqual(localized_select(st,'Scope',opts,key='example',lang='en',format_func=lambda x:x),'AI')
        st.values={};st.session_state['example_zh']='DIGITAL'
        self.assertEqual(localized_select(st,'計畫類型',opts,key='example',lang='zh',format_func=lambda x:{'AI':'明確涉及 AI','DIGITAL':'數位轉型','':'全部'}[x]),'AI')
        self.assertEqual(st.seen[-1][2]['format_func']('AI'),'明確涉及 AI')
        st.values={'example_zh':'DIGITAL'}
        self.assertEqual(localized_select(st,'計畫類型',opts,key='example',lang='zh',format_func=str),'DIGITAL')
        st.values={}
        self.assertEqual(localized_select(st,'Scope',['','AI'],key='example',lang='en',format_func=str),'')

    def test_external_leads_are_not_formal_and_sources_are_grouped(self):
        s,r,o,_=self.data;sm=load_case_summaries(ROOT,r);by={x['origin_fact_id']:x for x in r['rows']}
        self.assertEqual(sum(len(x.get('external_leads',[])) for x in sm.values()),7)
        self.assertEqual(sum(bool(x.get('external_leads')) for x in sm.values()),5)
        for cid,row in sm.items():
            for e in row.get('external_leads',[]):
                self.assertTrue(valid_external_lead(e,by[cid]['issuer_id']))
                self.assertFalse(valid_external_lead(dict(e,formal_pair=True),by[cid]['issuer_id']))
                self.assertFalse(valid_external_lead(dict(e,excerpt='altered'),by[cid]['issuer_id']))
                self.assertFalse(valid_external_lead(e,'Citi'))
        case=next(x for x in r['rows'] if x['scope']=='Introduce digital account-opening features')
        st=WidgetDouble();show_readable_evidence(st,source_index(s,Workspace(ROOT)),case['baseline_anchors'],sm[case['origin_fact_id']]['external_leads'],'zh','原文')
        links=[a[0] for n,a,k in st.seen if n=='markdown'];self.assertEqual(len(links),2)
        self.assertEqual(sum('privatebank.bankofamerica.com' in x for x in links),1)
        self.assertTrue(any(n=='write' and 'Best Digital CX' in a[0] for n,a,k in st.seen))

    def test_periodic_acquisition_records_not_formal(self):
        gaps=self.data[3];self.assertEqual(len(acquired_filing_keys(ROOT,gaps)),28)
        st=WidgetDouble({'archive_library_inventory':True});render(st,'en',None,ROOT,None,'library',lambda *a:self.fail('Unexpected formal route'))
        rows=[a[0] for n,a,k in st.seen if n=='dataframe'][-1];self.assertEqual(len(rows),48)
        self.assertEqual(sum(r['Acquisition status']=='Acquisition recorded' for r in rows),28)
        self.assertEqual(sum(r['Acquisition status']=='Inventory only' for r in rows),20)
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/ROOT_REL;p.mkdir(parents=True)
            self.assertEqual(acquired_filing_keys(tmp,gaps),set())
            for n in ('periodic_acquisition_plan.json','periodic_return_review.json'):shutil.copy(ROOT/ROOT_REL/n,p/n)
            report=json.loads((p/'periodic_return_review.json').read_text());report['filings'][0]['formal_approved']=True;(p/'periodic_return_review.json').write_text(json.dumps(report))
            with self.assertRaises(ValueError):acquired_filing_keys(tmp,gaps)
    def test_persisted_bilingual_summaries(self):
        s,r,o,g=self.data;rows=load_case_summaries(ROOT,r)
        self.assertEqual(set(rows),{x['origin_fact_id'] for x in r['rows']})
        for lang,title in [('zh','AI 輔助軟體開發與測試'),('en','AI-supported software development and testing')]:
            case=r['rows'][4]['origin_fact_id'];st=WidgetDouble({'archive_case_v2___False_'+lang:case});render(st,lang,None,ROOT,None,'results',lambda *a:self.fail('Unexpected formal route'))
            self.assertIn(title,[a[0] for n,a,k in st.seen if n=='subheader'])
            self.assertTrue(any('75%' in a[0] for n,a,k in st.seen if n=='write' and isinstance(a[0],str)))
            c=r['rows'][4];self.assertIn(c['baseline_anchors'][-1]['quote'],[a[0] for n,a,k in st.seen if n=='write'])
            select=next(k for n,a,k in st.seen if n=='selectbox' and k.get('key')=='archive_case_v2___False_'+lang);self.assertIn(title,select['format_func'](case))
    def test_summary_version_mismatch_fails_closed(self):
        r=self.data[1]
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/ROOT_REL;p.mkdir(parents=True)
            for n in (FILES[0],FILES[5],FILES[6],'exploratory_case_summaries.json'):shutil.copy(ROOT/ROOT_REL/n,p/n)
            self.assertEqual(len(load_case_summaries(tmp,r)),22)
            (p/FILES[6]).write_text('{}')
            with self.assertRaisesRegex(ValueError,'version mismatch'):load_case_summaries(tmp,r)
            (p/'exploratory_case_summaries.json').unlink();self.assertEqual(load_case_summaries(tmp,r),{})
    def test_sponsor_aggregate_reconciles_without_case_identifiers(self):
        r=self.data[1];path=ROOT/'docs/SPONSOR_CODED_SUMMARY.csv'
        rows=list(csv.DictReader(io.StringIO(path.read_text(encoding='utf-8'))))
        self.assertEqual(len(rows),28)
        self.assertEqual(set(rows[0]),{'section','measure','category','count','denominator','status'})
        for k in ('specificity','success_metric','timeframe','rollout','governance','tracking'):
            n=sum(c['coding'][k]['value'] is not None for c in r['rows'])
            for category,value in [('available',n),('unassessable',22-n)]:
                row=next(x for x in rows if x['section']=='coding_availability' and x['measure']==k and x['category']==category);self.assertEqual((int(row['count']),int(row['denominator'])),(value,22))
            for h in (12,24):
                row=next(x for x in rows if x['section']=='formal_analysis' and x['measure']==f'{h}_months' and x['category']==k);self.assertEqual((row['count'],row['denominator'],row['status']),('0','0','NOT_ESTIMABLE_NO_ELIGIBLE_ENDPOINTS'))
        for h in (12,24):
            row=next(x for x in rows if x['section']=='proxy_maturity' and x['measure']==f'{h}_months');self.assertEqual(int(row['count']),r['summary'][f'mature_{h}_month_proxy'])
        text=path.read_text(encoding='utf-8')+'\n'+(ROOT/'docs/SPONSOR_FINDINGS.md').read_text(encoding='utf-8')
        for c in r['rows']:
            self.assertNotIn(c['origin_fact_id'],text);self.assertNotIn(c['issuer_id'],text);self.assertNotIn(c['scope'],text)
        for name in ('Bank of America','Citigroup','Citi','Wells Fargo','U.S. Bancorp','CashPro','Fargo','Vantage','Paze','https://'):
            self.assertNotIn(name.casefold(),text.casefold())
    def test_formal_lane_unchanged(self):
        st=WidgetDouble({'research_lane_results':'formal'});calls=[];render(st,'en',None,ROOT,None,'results',lambda *a:calls.append(a));self.assertEqual(len(calls),1)
    def test_no_archive_new_route(self):
        with tempfile.TemporaryDirectory() as tmp:
            st=WidgetDouble({'research_lane_results':'new'});render(st,'en',None,tmp,None,'results',lambda *a:self.fail('Unexpected formal route'));self.assertTrue(any('No new analysis tasks' in str(x) for x in st.seen))
    def test_contact_no_prompt(self):
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{'SEC_CONTACT_EMAIL':''}),patch('getpass.getpass',side_effect=AssertionError('Must not prompt')):
            p=Path(tmp);(p/'.env').write_text('SEC_CONTACT_EMAIL=test@example.org\n');self.assertEqual(require_sec_contact(root=p),'test@example.org');(p/'.env').write_text('SEC_CONTACT_EMAIL=invalid\n')
            with self.assertRaisesRegex(ValueError,'SEC_CONTACT_EMAIL'):require_sec_contact(root=p)
    def test_diagnostics_contact_not_rendered(self):
        from ui_pages import _r5_diagnostics
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{'SEC_CONTACT_EMAIL':'test@example.org'}):
            st=WidgetDouble();_r5_diagnostics(st,'en',Path(tmp)/'unused.db',Path(tmp),'2026-11-25')
            self.assertNotIn('test@example.org',str(st.seen));self.assertFalse(any(x[0]=='text_input' and 'contact email' in str(x[1]).lower() for x in st.seen))
    def test_periodic_counts(self):
        g=self.data[3]['records'];self.assertEqual(len({(x['issuer_id'],x['accession']) for x in g}),48);self.assertEqual(sum(any(c['within_12'] for c in x['cases']) for x in g),36);self.assertEqual(sum(any(c['within_12'] and c['mature_12'] for c in x['cases']) for x in g),29)
if __name__=='__main__':unittest.main()
