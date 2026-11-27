"""Offline regression tests for analytics contracts."""
from __future__ import annotations


# --- M3 Research ---
import copy,csv,io,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from contextlib import closing
from jobs import initialize, connect
from tracking import current_registry, persist_review, _readonly
from tracking import read_report, persist, build_snapshot
from test_tracking import make_batch
from test_tracking import LAUNCH, LANG, FEATURE, PRODUCT, CUTOFF, START, later_batch, DELAY
from analytics import template, validate_plan, build_dataset, apply_review, read_dataset, csv_text, FIELDS, _latest
from analytics import analyze, describe, sensitivity, spearman, coverage_key, export_bundle
from legacy_ui_pages import render_statistics

class M3Tests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name);self.db=self.root/'db.sqlite';initialize(self.db)
        self.insert(make_batch([LAUNCH,LANG,FEATURE],product=PRODUCT),'j1');self.insert(later_batch(),'j2')
    def insert(self,b,job):
        with connect(self.db) as con:
            con.execute('INSERT INTO app_jobs (job_id,created_at,updated_at,status,files_json,model,max_calls) VALUES (?,?,?,?,?,?,?)',(job,'1','1','PRELIMINARY','[]','synthetic',1))
            con.execute('INSERT INTO app_batches VALUES (?,?,?,?,?,?)',(job,b.batch_id,b.model_dump_json(),'{}','{}','1'))
    def confirm(self):
        reg=current_registry(self.db)
        persist_review(self.db,{'registry_id':reg['registry_id'],'reviewer':'synthetic grouping reviewer','decisions':[{'action':'CONFIRM','candidate_ids':[c['commitment_id']],'rationale':'Synthetic source-reviewed grouping','scope':c['scope_hint']} for c in reg['candidates']]})
    def report(self):return read_report(self.db,CUTOFF)
    def decision(self,ref,action='APPROVE',reviewed=True):
        codes={'specificity':1,'success_metric':0,'timeframe':1,'rollout':'UNCLEAR','governance':0,'tracking':0}
        return {'commitment_id':ref['commitment_id'],'row_sha256':ref['row_sha256'],'decision':action,'reason':'Synthetic review only',
                'research_scope':'AI' if action=='APPROVE' else None,'scope_reason':'Synthetic source inspected' if action=='APPROVE' else None,
                'coding':{k:{'value':v,'rationale':'Synthetic source coding rationale','anchor_ids':[ref['anchors'][0]['anchor_id']]} for k,v in codes.items()} if action=='APPROVE' else None,
                'outcome_attestation':{'reviewed':reviewed,'rationale':'Synthetic review of current evidence and observation date'} if action=='APPROVE' else None}
    def plan(self,report,action='APPROVE',reviewed=True):
        packet=template(report);return {**packet['plan'],'reviewer':'synthetic research reviewer','decisions':[self.decision(r,action,reviewed) for r in packet['references']]}
    def dataset(self,report,plan=None):
        reviews={d['commitment_id']:d for d in validate_plan(report,plan)['decisions']} if plan else {}
        return build_dataset(report,reviews)
    def tracking_review(self,confirm_found=True,cover=True):
        with closing(_readonly(self.db)) as con:s,_=build_snapshot(con)
        cov=[]
        if cover:
            for u in s['commitments']:
                docs=[{'document_ref':d['document_ref'],'publication_date':d['publication_date'],'date_basis':'Synthetic date','review_note':'Synthetic reviewed source'} for d in s['documents']]
                cov.append({'commitment_id':u['commitment_id'],'search_start':START,'search_end':CUTOFF,'source_types':['official reports'],'search_terms':['Atlas Assist'],'scope_description':'Synthetic common protocol','documents_reviewed':docs,'missing_sources':[],'status':'REVIEWED_DECLARED_SCOPE','rationale':'Synthetic reviewed declared scope','not_before':None,'timing_basis':None,'cue_resolutions':[]})
        links=[{'link_id':l['link_id'],'decision':'SUPPORTED','rationale':'Synthetic confirmed relationship'} for l in s['links']] if confirm_found else []
        return persist(self.db,CUTOFF,{'snapshot_id':s['snapshot_id'],'reviewer':'synthetic tracker reviewer','coverage':cov,'links':links})
    def test_no_auto_approval_or_statistics_from_candidates(self):
        d=self.dataset(self.report());s=analyze(d);self.assertEqual(d['counts']['pending'],3);self.assertEqual(s['approved_summary']['n'],0);self.assertIsNone(s['approved_summary']['observed_disclosure_fraction_all']);self.assertEqual(s['candidate_tracking_counts']['FOUND'],1)
    def test_approval_requires_grouping(self):
        r=self.report();self.assertRaisesRegex(ValueError,'GROUPING_NOT_CONFIRMED',validate_plan,r,self.plan(r))
    def test_stale_report_rejected(self):
        self.confirm();r=self.report();p=self.plan(r);r2=self.tracking_review();self.assertRaisesRegex(ValueError,'Stale report',validate_plan,r2,p)
    def test_stale_row_rejected(self):
        self.confirm();r=self.report();p=self.plan(r);p['decisions'][0]['row_sha256']='wrong';self.assertRaisesRegex(ValueError,'Stale commitment',validate_plan,r,p)
    def test_wrong_anchor_and_invalid_coding_rejected(self):
        self.confirm();r=self.report();p=self.plan(r);p['decisions'][0]['coding']['tracking']['anchor_ids']=['invented'];self.assertRaisesRegex(ValueError,'cite original',validate_plan,r,p)
        p=self.plan(r);p['decisions'][0]['coding']['governance']['value']=True;self.assertRaisesRegex(ValueError,'Invalid governance',validate_plan,r,p)
    def test_approved_unresolved_not_zero(self):
        self.confirm();r=self.report();d=self.dataset(r,self.plan(r));s=analyze(d);self.assertEqual(s['approved_summary']['unresolved'],3);self.assertEqual(s['approved_summary']['known_signal_n'],0);self.assertIsNone(s['approved_summary']['observed_disclosure_fraction_known_only'])
    def test_supported_and_bounded_no_signal_different_from_success(self):
        self.confirm();r=self.tracking_review();d=self.dataset(r,self.plan(r));s=analyze(d);self.assertEqual(s['approved_summary']['reviewed_disclosure_present'],1);self.assertEqual(s['approved_summary']['no_signal_in_reviewed_scope'],2);self.assertEqual(s['common_scope_eligible_n'],3);self.assertEqual(s['approved_summary']['observed_disclosure_fraction_known_only'],1/3);self.assertTrue(all(x['success'] is None and x['roi'] is None for x in d['rows']))
    def test_unreviewed_outcome_null_even_with_supported_links(self):
        self.confirm();r=self.tracking_review();d=self.dataset(r,self.plan(r,reviewed=False));self.assertEqual(analyze(d)['approved_summary']['unresolved'],3)
    def test_pending_link_not_binary_one(self):
        self.confirm();r=self.tracking_review(confirm_found=False);d=self.dataset(r,self.plan(r));self.assertEqual(analyze(d)['approved_summary']['reviewed_disclosure_present'],0)
    def test_no_verified_common_scope_excludes_observed_positive(self):
        self.confirm();r=self.tracking_review(cover=False);d=self.dataset(r,self.plan(r));s=analyze(d);self.assertEqual(s['approved_summary']['reviewed_disclosure_present'],1);self.assertEqual(s['common_scope_eligible_n'],0)
    def test_exclusion_no_fake_coding(self):
        r=self.report();p=self.plan(r,'EXCLUDE');d=self.dataset(r,p);self.assertEqual(d['counts']['excluded'],3);self.assertEqual(analyze(d)['approved_summary']['n'],0)
        p['decisions'][0]['research_scope']='AI';self.assertRaisesRegex(ValueError,'Non-approval',validate_plan,r,p)
    def test_missing_original_corpus_withholds_approvals(self):
        self.confirm();r=self.report();p=self.plan(r);reviews={x['commitment_id']:x for x in validate_plan(r,p)['decisions']};d=build_dataset(r,reviews,['missing']);self.assertEqual(d['counts']['approved'],0)
    def test_scope_separation_and_coding_null(self):
        self.confirm();r=self.tracking_review();p=self.plan(r);p['decisions'][0]['research_scope']='DIGITAL';p['decisions'][1]['research_scope']='UNDETERMINED';p['decisions'][2]['coding']['timeframe']['value']=None
        s=analyze(self.dataset(r,p));self.assertEqual(s['approved_scope_undetermined'],1);self.assertEqual([x['summary']['n'] for x in s['scope_results']],[1,1]);self.assertEqual(next(x for x in s['scope_results'][0]['by_feature'] if x['field']=='timeframe')['missing_code_n'],1)
    def test_export_separate_and_provenance(self):
        self.confirm();r=self.report();p=self.plan(r);p['decisions']=p['decisions'][:1];d=self.dataset(r,p);out=self.root/'export';export_bundle(d,out)
        with (out/'approved_commitments.csv').open(encoding='utf-8-sig',newline='') as f:rows=list(csv.DictReader(f))
        self.assertEqual(len(rows),1);self.assertTrue(json.loads(rows[0]['source_anchors']));self.assertEqual(rows[0]['public_signal_observed'],'');self.assertEqual(rows[0]['success'],'')
        with (out/'pending_or_excluded_commitments.csv').open(encoding='utf-8-sig',newline='') as f:self.assertEqual(len(list(csv.DictReader(f))),2)
    def test_review_append_only_and_current_snapshot(self):
        self.confirm();r=self.report();p=self.plan(r)
        # Synthetic sources are deliberately not real documents; mock only the source checker here.
        with patch('integrity.source_traceability',return_value={'passed':True}):result=apply_review(self.db,self.root,p)
        with closing(_readonly(self.db)) as con:
            self.assertEqual(len(_latest(con,r)),3);self.assertEqual(con.execute('SELECT count(*) FROM app_m3_research_reviews').fetchone()[0],1);self.assertEqual(con.execute('SELECT count(*) FROM app_reviews').fetchone()[0],0)
        r2=self.tracking_review()
        with closing(_readonly(self.db)) as con:self.assertEqual(_latest(con,r2),{})
    def test_source_failure_no_write(self):
        self.confirm();r=self.report();p=self.plan(r);before=self.db.read_bytes()
        with patch('integrity.source_traceability',return_value={'passed':False}):self.assertRaisesRegex(ValueError,'traceability failed',apply_review,self.db,self.root,p)
        self.assertEqual(before,self.db.read_bytes())
    def test_end_to_end_original_sources_review_and_export(self):
        # Actual parsing, provenance validation and persistence against temporary
        # original HTML files; the extractor is an offline fixture, not a paid API.
        from extraction import run
        from test_extraction import objects, StaticLLM
        from integrity import source_traceability
        other=self.root/'actual.sqlite';initialize(other);self.db=other
        source_dir=self.root/'data'/'Nimble';source_dir.mkdir(parents=True)
        docs=objects()
        for name,raw in docs:(source_dir/name).write_bytes(raw)
        b,_=run(docs,StaticLLM());self.insert(b,'real_parse_fixture')
        reg=current_registry(self.db);self.assertEqual(len(reg['candidates']),1)
        c=reg['candidates'][0];persist_review(self.db,{'registry_id':reg['registry_id'],'reviewer':'synthetic grouping','decisions':[{'action':'CONFIRM','candidate_ids':[c['commitment_id']],'rationale':'Reviewed fixture commitment','scope':'IMPLEMENTATION'}]})
        r=self.report();self.assertTrue(source_traceability(self.root,self.db,r)['passed'])
        p=self.plan(r);apply_review(self.db,self.root,p)
        d=read_dataset(self.db,CUTOFF,self.root);self.assertEqual(d['counts']['approved'],1)
        self.assertEqual(d['source_corpus']['analyzed_original_documents'],2)
        self.assertEqual(d['source_corpus']['not_analyzed_original_documents'],0)
        self.assertIsNone(d['rows'][0]['public_signal_observed'])
        export_bundle(d,self.root/'actual_export')
        # Mutating the original file removes eligibility, rather than displaying an old approval.
        (source_dir/docs[0][0]).write_bytes(b'changed original file')
        d2=read_dataset(self.db,CUTOFF,self.root);self.assertEqual(d2['counts']['approved'],0)

    def test_adverse_disclosure_is_observed_not_success(self):
        other=self.root/'adverse.sqlite';initialize(other);self.db=other
        self.insert(make_batch([LAUNCH],product=PRODUCT),'j1');self.insert(later_batch(DELAY,'CONTEXT'),'j2');self.confirm()
        r=self.tracking_review();d=self.dataset(r,self.plan(r));s=analyze(d)
        self.assertEqual(s['approved_summary']['adverse_disclosure_rows'],1);self.assertEqual(s['approved_summary']['reviewed_disclosure_present'],1);self.assertIsNone(d['rows'][0]['success'])

    def test_cross_bank_approved_cohort_and_denominators(self):
        self.insert(make_batch(['Other Assistant will launch in 2025.'],product='Other Assistant',bank='Example Bank',suffix='3',file='another'),'j3');self.confirm()
        r=self.report();p=self.plan(r);s=analyze(self.dataset(r,p))
        self.assertEqual(s['approved_banks'],2);self.assertEqual(sum(g['n'] for g in s['scope_results'][0]['by_bank']),4)

    def test_csv_injection_guard(self):
        d=self.dataset(self.report());d['rows'][0]['statement']='=HYPERLINK("x")';row=next(csv.DictReader(io.StringIO(csv_text(d['rows']))));self.assertTrue(row['statement'].startswith("'="))
    def test_sensitivity_does_not_treat_unknown_as_failure(self):
        self.confirm();r=self.report();d=self.dataset(r,self.plan(r));s=sensitivity(d['rows']);self.assertIsNone(s['known_only_fraction']);self.assertEqual(s['hypothetical_missing_all_no_signal'],0);self.assertEqual(s['hypothetical_missing_all_signal'],1)
    def test_spearman_ties_and_constant(self):
        self.assertAlmostEqual(spearman([1,1,2,3],[3,3,2,1]),-1);self.assertIsNone(spearman([1,1],[1,2]))
    def test_small_sample_blocks_correlation_and_regression(self):
        self.confirm();r=self.tracking_review();s=analyze(self.dataset(r,self.plan(r)));self.assertTrue(all(c['spearman'] is None for c in s['scope_results'][0]['coding_correlations']));self.assertEqual(s['regression']['status'],'NOT_RUN')


# R1 synthetic adversarial cases; no labels are imported from historical predictions.
class R1ResearchTests(unittest.TestCase):
    def fixture(self, kind='OPERATIONAL_VALUE', direction='POSITIVE', modality='OBSERVED', review='SUPPORTED'):
        from models import R1ResearchSnapshot, sha256, R1_CODING_VALUES
        a='Public original commitment and dated source.'; b='Later observed statement and dated source.'
        def anchor(i,text):
            return dict(anchor_id=i,file_sha256=sha256(text),block_id=i,locator='P1',block_sha256=sha256(text),start=0,end=len(text),quote=text)
        def period(x,i):return dict(earliest=x,latest=x,anchor_ids=[i])
        def source(i,text,day):return dict(file_sha256=sha256(text),issuer_id='bank1',source_type='FILING',publication=period(day,i),publication_basis='SOURCE_DATELINE',provenance='VERIFIED',coverage='COMPLETE')
        codes={k:dict(value='NOT_STATED' if k=='rollout' else 0,status='NOT_STATED',rationale='No stated feature.',anchor_ids=['a']) for k in R1_CODING_VALUES}
        codes['specificity'].update(value=1,status='STATED')
        return dict(sources=[source('a',a,'2023-01-01'),source('b',b,'2023-10-01')],anchors=[anchor('a',a),anchor('b',b)],initiatives=[dict(initiative_id='i1',issuer_id='bank1',label='Synthetic initiative',identity_status='CONFIRMED',anchor_ids=['a'])],facts=[
            dict(fact_id='f1',issuer_id='bank1',initiative_id='i1',kind='COMMITMENT',modality='PROSPECTIVE',anchor_ids=['a']),
            dict(fact_id='f2',issuer_id='bank1',initiative_id='i1',kind=kind,modality=modality,anchor_ids=['b'],event_period=period('2023-09-01','b'),value_direction=direction,direction_anchor_ids=['b'] if direction!='UNKNOWN' else [])],
            commitments=[dict(commitment_id='c1',issuer_id='bank1',initiative_id='i1',origin_fact_ids=['f1'],baseline_anchor_ids=['a'],scope_type='AI',investment_type='Automation',stated_goal='Launch tool',field_anchor_ids={'scope_type':['a'],'investment_type':['a'],'stated_goal':['a']},coding=codes,review_status='CONFIRMED')],
            relations=[dict(commitment_id='c1',fact_id='f2',identity='SAME',scope='DIRECT',attribution='EXPLICIT',review=review,rationale='Synthetic adjudication.',anchor_ids=['a','b'])],
            searches=[dict(commitment_id='c1',window_start='2023-01-01',window_end='2024-01-01',cutoff='2024-02-01',expected_source_hashes=[sha256(b)],reviewed_source_hashes=[sha256(b)],inventory_complete=True,unresolved_material=False,reviewer='Synthetic',protocol_version='test')])
    def outcome(self,d):
        from analytics import r1_outcome
        from models import R1ResearchSnapshot
        return r1_outcome(R1ResearchSnapshot.model_validate(d),'c1')
    def test_r1_value_directions(self):
        for direction,status,value in [('POSITIVE','POSITIVE',1),('NEGATIVE','NEGATIVE',0),('MIXED','MIXED',None),('NEUTRAL','NEUTRAL',0)]:
            with self.subTest(direction=direction):
                r=self.outcome(self.fixture(direction=direction));self.assertEqual((r['outcome_status'],r['positive_value_signal']),(status,value))
    def test_r1_progress_not_positive(self):
        for kind in ['DEPLOYMENT','CAPABILITY','ADOPTION']:
            r=self.outcome(self.fixture(kind=kind,direction='UNKNOWN'));self.assertEqual((r['outcome_status'],r['positive_value_signal']),('PROGRESS_ONLY',0))
    def test_r1_forecast_rejected(self):
        with self.assertRaises(ValueError):self.outcome(self.fixture(modality='PROSPECTIVE'))
    def test_r1_adoption_cannot_assert_value(self):
        with self.assertRaises(ValueError):self.outcome(self.fixture(kind='ADOPTION'))
    def test_r1_incomplete_search_not_zero(self):
        d=self.fixture(review='REJECTED');d['searches'][0]['reviewed_source_hashes']=[]
        r=self.outcome(d);self.assertEqual((r['outcome_status'],r['positive_value_signal']),('UNKNOWN',None))
    def test_r1_no_public_signal_distinct(self):
        r=self.outcome(self.fixture(review='REJECTED'));self.assertEqual((r['outcome_status'],r['positive_value_signal']),('NO_PUBLIC_SIGNAL',0))
    def test_r1_pending_not_zero(self):
        self.assertIsNone(self.outcome(self.fixture(review='PENDING'))['positive_value_signal'])
    def test_r1_context_and_trend_not_primary(self):
        for scope,attr in [('PARTIAL','EXPLICIT'),('DIRECT','SUPPORTED_TREND'),('CONTEXTUAL','CONTEXT_ONLY')]:
            d=self.fixture();d['relations'][0].update(scope=scope,attribution=attr)
            self.assertIsNone(self.outcome(d)['positive_value_signal'])
    def test_r1_unknown_event_date_not_positive(self):
        d=self.fixture();d['facts'][1]['event_period']=None
        self.assertIsNone(self.outcome(d)['positive_value_signal'])
    def test_r1_premature_and_late_window(self):
        d=self.fixture();d['searches'][0]['cutoff']='2023-12-01'
        self.assertIsNone(self.outcome(d)['positive_value_signal'])
        d=self.fixture();d['facts'][1]['event_period'].update(earliest='2024-02-01',latest='2024-02-01')
        self.assertIsNone(self.outcome(d)['positive_value_signal'])
    def test_r1_post_origin_coding_rejected(self):
        d=self.fixture();d['commitments'][0]['baseline_anchor_ids'].append('b');d['commitments'][0]['coding']['tracking']['anchor_ids']=['b']
        with self.assertRaisesRegex(ValueError,'later repeats'):self.outcome(d)
    def test_r1_duplicate_origin_rejected(self):
        d=self.fixture();c=copy.deepcopy(d['commitments'][0]);c['commitment_id']='c2';d['commitments'].append(c)
        with self.assertRaisesRegex(ValueError,'duplicate commitments'):self.outcome(d)
    def test_r1_cross_issuer_rejected(self):
        d=self.fixture();d['facts'][1]['issuer_id']='wrong'
        with self.assertRaisesRegex(ValueError,'[Cc]ross-issuer'):self.outcome(d)
    def test_r1_missing_and_not_stated_are_distinct(self):
        d=self.fixture();d['commitments'][0]['coding']['governance'].update(status='UNASSESSABLE',value=0)
        with self.assertRaises(ValueError):self.outcome(d)
    def test_r1_exact_anchor_verification(self):
        from models import R1Anchor
        a=R1Anchor.model_validate(self.fixture()['anchors'][0]);text=a.quote
        self.assertTrue(a.verify(text.encode(),text,'a','P1'))
        self.assertFalse(a.verify(text.encode(),text+'x','a','P1'))
        self.assertFalse(a.verify(text.encode(),text,'a','P2'))
    def test_r1_unknown_publication_cannot_confirm(self):
        d=self.fixture();d['sources'][0].update(publication=None,publication_basis=None)
        with self.assertRaisesRegex(ValueError,'dated sources'):self.outcome(d)
    def test_r1_target_due_after_window_not_eligible(self):
        d=self.fixture();d['commitments'][0]['delivery_period']=dict(earliest='2025-01-01',latest='2025-01-01',anchor_ids=['a'])
        self.assertIsNone(self.outcome(d)['positive_value_signal'])
    def test_r1_arbitrary_window_not_eligible(self):
        d=self.fixture();d['searches'][0]['window_end']='2023-11-01'
        self.assertIsNone(self.outcome(d)['positive_value_signal'])
    def test_r1_observation_after_publication_not_eligible(self):
        d=self.fixture();d['facts'][1]['event_period'].update(earliest='2023-11-01',latest='2023-11-01')
        self.assertIsNone(self.outcome(d)['positive_value_signal'])
    def test_r1_imprecise_origin_not_primary(self):
        d=self.fixture();d['sources'][0]['publication']['earliest']='2022-12-01'
        self.assertIsNone(self.outcome(d)['positive_value_signal'])
    def test_r1_wrong_product_cannot_be_same(self):
        d=self.fixture();d['initiatives'].append(dict(initiative_id='i2',issuer_id='bank1',label='Another product',identity_status='CONFIRMED',anchor_ids=['b']))
        d['facts'][1]['initiative_id']='i2'
        with self.assertRaisesRegex(ValueError,'common identity'):self.outcome(d)
    def test_r1_related_firm_trend_secondary(self):
        d=self.fixture();d['facts'][1]['initiative_id']=None;d['relations'][0].update(identity='RELATED',scope='CONTEXTUAL',attribution='SUPPORTED_TREND')
        r=self.outcome(d);self.assertEqual(r['secondary_fact_ids'],['f2']);self.assertIsNone(r['positive_value_signal'])
    def test_r1_unconfirmed_identity_not_approved(self):
        d=self.fixture();d['initiatives'][0]['identity_status']='CANDIDATE'
        with self.assertRaises(ValueError):self.outcome(d)
    def test_r1_parent_cycle_rejected(self):
        d=self.fixture();d['initiatives'][0].update(parent_initiative_id='i2',parent_anchor_ids=['a']);d['initiatives'].append(dict(initiative_id='i2',issuer_id='bank1',label='Another product',identity_status='CONFIRMED',anchor_ids=['b'],parent_initiative_id='i1',parent_anchor_ids=['b']))
        with self.assertRaisesRegex(ValueError,'parent graph'):self.outcome(d)
    def test_r1_verified_external_publication_record(self):
        from models import sha256
        d=self.fixture();text='Official filing index: original report, accepted January 1, 2023.';h=sha256(text)
        d['sources'].append(dict(file_sha256=h,issuer_id='bank1',source_type='OFFICIAL_METADATA',source_url='https://example.invalid/filing',provenance='VERIFIED',coverage='COMPLETE'))
        d['anchors'].append(dict(anchor_id='meta',file_sha256=h,block_id='meta',locator='record',block_sha256=h,start=0,end=len(text),quote=text))
        d['sources'][0].update(publication=dict(earliest='2023-01-01',latest='2023-01-01',anchor_ids=['meta']),publication_basis='OFFICIAL_RECORD',publication_record_match_anchor_ids=['a','meta'],publication_reviewer='Synthetic reviewer')
        self.assertEqual(self.outcome(d)['positive_value_signal'],1)
        d['sources'][0]['publication_record_match_anchor_ids']=['meta']
        with self.assertRaisesRegex(ValueError,'matched verified metadata'):self.outcome(d)

# --- End-to-end research analytics ---
import copy
from datetime import date
import json
from pathlib import Path
import tempfile
import unittest
from models import R1ResearchSnapshot,sha256
from jobs import r2_create_job,r2_run_job,_r2_json
from sources import r2_parse
from analytics import R4_VERSION,r4_load_evidence,r4_build,r4_analyze,r4_export,r4_review_template,_r4_months,_r4_stats
from retrieval import acquire,ISSUERS,VERSION as R3_VERSION
from test_extraction import row,discovery,span,classify_reply,coding_reply
from test_retrieval import FakeHTTP,SUB,FOLDER,ACC

ISSUER='Citi'
BASE='https://www.citigroup.com/global/news/original-commitment'
FOLLOW=FOLDER+'form10k.htm';INDEX=FOLDER+ACC+'-index.htm'
IR,NEWS=ISSUERS[ISSUER][2]
INTEGRATION_START=date(2023,1,1);END=date(2024,1,1);INTEGRATION_CUTOFF=date(2025,1,1)
PROMISE='We will introduce an automated review tool.'
VALUE='On September 1, 2023, the tool reduced processing time by 20%.'
REVIEW={'reviewer':'Fixture human review','rationale':'Synthetic independently adjudicated evidence.'}


def bound(spec,snapshot,cutoff=INTEGRATION_CUTOFF):
    spec=copy.deepcopy(spec);spec['snapshot_sha256']=sha256(_r2_json(snapshot.model_dump(mode='json')));spec['cutoff']=str(cutoff);return spec


class ResearchIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory();cls.addClassCleanup(cls.tmp.cleanup);cls.root=Path(cls.tmp.name)
        (cls.root/'data').mkdir();(cls.root/'docs').mkdir()
        cls.raw0=f'<html><body><p>January 1, 2023</p><p>{PROMISE}</p></body></html>'.encode()
        cls.raw1=f'<html><body><p>October 1, 2023</p><p>{VALUE}</p></body></html>'.encode()
        cls.h0,cls.h1=sha256(cls.raw0),sha256(cls.raw1)
        rows=[]
        for i,(raw,url,day) in enumerate([(cls.raw0,BASE,'January 1, 2023'),(cls.raw1,FOLLOW,'October 1, 2023')]):
            p=cls.root/'data'/f'{i}.html';p.write_bytes(raw);parsed=r2_parse(p.name,raw);b=next(b for b in parsed.blocks if b.text==day)
            rows.append(row(raw,p.relative_to(cls.root).as_posix(),source_type='FILING',source_url=url,publication_dateline={'block_id':b.block_id,'quote':day}))
        (cls.root/'docs/source_registry.json').write_text(json.dumps({'version':'r2-source-registry-1','sources':rows}),encoding='utf8')
        class Model:
            def extract_stage(self,stage,payload):
                if stage=='discover':return discovery(payload,[[span(s)] for s in payload['targets'] if PROMISE in s['text'] or VALUE in s['text']])
                if stage=='classify':
                    # Follow the production candidate-bound evidence contract; decide each candidate independently.
                    decisions=[]
                    for candidate in payload['candidates']:
                        evidence=candidate['evidence']
                        assert [a['anchor_id'] for a in evidence]==candidate['anchor_ids']
                        text=' '.join(a['quote'] for a in evidence)
                        if VALUE in text:
                            reply=classify_reply([candidate],kind='OPERATIONAL_VALUE',modality='OBSERVED',value_direction='POSITIVE',event_date_text='September 1, 2023')
                        elif PROMISE in text:
                            reply=classify_reply([candidate])
                        else:
                            raise AssertionError('Unexpected candidate evidence in synthetic integration fixture')
                        decisions.extend(reply['decisions'])
                    return {'decisions':decisions}
                from models import R1Fact
                return coding_reply([R1Fact.model_validate(f) for f in payload['commitment_facts']])
        cls.jid=r2_create_job(root=cls.root,model='fake-only')['job_id']
        result=r2_run_job(cls.jid,root=cls.root,authorize_calls=10,extractor_factory=lambda _:Model())
        assert result['status']=='PRELIMINARY',result
        cls.folder=cls.root/'output/jobs'/cls.jid
        cls.original=R1ResearchSnapshot.model_validate_json((cls.folder/'research_snapshot.json').read_bytes())
        d=cls.original.model_dump(mode='json');c=d['commitments'][0];cls.cid=c['commitment_id'];origin=c['origin_fact_ids'][0];follow=next(f for f in d['facts'] if f['fact_id']!=origin);cls.fid=follow['fact_id']
        for s in d['sources']:s.update(provenance='VERIFIED',coverage='COMPLETE')
        d['initiatives'][0]['identity_status']='CONFIRMED';c['review_status']='CONFIRMED';follow['initiative_id']=c['initiative_id']
        d['relations']=[dict(commitment_id=cls.cid,fact_id=cls.fid,identity='SAME',scope='DIRECT',attribution='EXPLICIT',review='SUPPORTED',rationale='Fixture direct evidence.',anchor_ids=c['baseline_anchor_ids']+follow['anchor_ids'])]
        cls.snapshot=R1ResearchSnapshot.model_validate(d)
        recent={'accessionNumber':[ACC],'filingDate':['2023-10-01'],'form':['10-K'],'primaryDocument':['form10k.htm'],'reportDate':['2023-09-30']}
        cls.raw={SUB:json.dumps({'cik':831001,'filings':{'recent':recent,'files':[]}}).encode(),INDEX:b'<html><body><table class="tableFile"></table></body></html>',FOLLOW:cls.raw1,BASE:cls.raw0,IR:b'<html><body>Investor archive for this period.</body></html>',NEWS:b'<html><body>News archive for this period.</body></html>'}
        cls.case=cls.root/'case';cls.case.mkdir();client=FakeHTTP(cls.raw,cls.case/'raw');report=acquire(client,ISSUER,INTEGRATION_START,date(2025,1,1),'review tool');client.get(BASE);report['http_events']=client.events
        (cls.case/'search.json').write_text(json.dumps(report),encoding='utf8')
        cls.evidence=r4_load_evidence(cls.snapshot,[(cls.root,cls.jid)],[cls.case],registry_root=cls.root)
        cls.spec={'version':R4_VERSION,'source_reviews':[dict(file_sha256=h,visual_reviews=[],**REVIEW) for h in (cls.h0,cls.h1)],'commitment_reviews':[dict(commitment_id=cls.cid,**REVIEW)],'relation_reviews':[dict(commitment_id=cls.cid,fact_id=cls.fid,decision='SUPPORTED',**REVIEW)],'inventory_reviews':[]}
        for h,end in [(12,END),(24,date(2025,1,1))]:
            cls.spec['inventory_reviews'].append(dict(commitment_id=cls.cid,horizon_months=h,**REVIEW,channels=[dict(channel=channel,window_start=str(INTEGRATION_START),window_end=str(end),archive_urls=[url],**REVIEW) for channel,url in [('SEC',SUB),('IR',IR),('NEWSROOM',NEWS)]],url_reviews=[dict(url=u,sha256=sha256(cls.raw[u]),decision='RESEARCH_SOURCE' if u==FOLLOW else 'INVENTORY_ONLY',**REVIEW) for u in (SUB,INDEX,FOLLOW,IR,NEWS)]))

    def build(self,snapshot=None,evidence=None,spec=None,cutoff=INTEGRATION_CUTOFF):
        s=snapshot if snapshot is not None else self.snapshot;e=evidence if evidence is not None else self.evidence;sp=spec if spec is not None else self.spec
        return r4_build(s,e,bound(sp,s,cutoff),cutoff)
    def first(self,**kw):return self.build(**kw)['rows'][0]
    def variant(self,fn):
        d=self.snapshot.model_dump(mode='json');fn(d);return R1ResearchSnapshot.model_validate(d)
    def changed_spec(self,fn):
        d=copy.deepcopy(self.spec);fn(d);return d
    def test_end_to_end_positive_both_horizons(self):
        d=self.build();self.assertEqual([r['positive_value_signal'] for r in d['rows']],[1,1]);self.assertTrue(all(r['coverage_complete'] for r in d['rows']));self.assertEqual(r4_analyze(d)['sensitivity']['matched_horizon_n'],1)
    def test_snapshot_review_checksum(self):
        with self.assertRaisesRegex(ValueError,'exact snapshot'):r4_build(self.snapshot,self.evidence,dict(self.spec,snapshot_sha256='wrong'),INTEGRATION_CUTOFF)
    def test_no_signal_only_after_explicit_rejection_and_complete_scope(self):
        s=self.variant(lambda d:d['relations'][0].update(review='REJECTED'));sp=self.changed_spec(lambda d:d['relation_reviews'][0].update(decision='REJECTED'))
        r=self.first(snapshot=s,spec=sp);self.assertEqual((r['outcome_status'],r['positive_value_signal']),('NO_PUBLIC_SIGNAL',0))
        sp['inventory_reviews']=[];r=self.first(snapshot=s,spec=sp);self.assertEqual((r['outcome_status'],r['positive_value_signal']),('UNKNOWN',None))
    def test_legacy_boolean_does_not_certify_search(self):
        r=self.first(spec=self.changed_spec(lambda d:d.update(inventory_reviews=[])));self.assertIsNone(r['positive_value_signal']);self.assertEqual(r['outcome_status'],'POSITIVE')
    def test_unreviewed_candidate_blocks_even_if_positive_exists(self):
        r=self.first(spec=self.changed_spec(lambda d:d.update(relation_reviews=[])));self.assertIsNone(r['positive_value_signal']);self.assertEqual(r['unresolved_fact_ids'],[self.fid])
    def test_pending_relation_blocks(self):
        r=self.first(snapshot=self.variant(lambda d:d['relations'][0].update(review='PENDING')));self.assertIsNone(r['positive_value_signal'])
    def test_missing_registered_source_blocks(self):
        e=copy.deepcopy(self.evidence);e['known_sources']['f'*64]=ISSUER;r=self.first(evidence=e);self.assertIn('REGISTERED_SOURCE_NOT_IN_SNAPSHOT',r['exclusion_reasons']);self.assertIsNone(r['positive_value_signal'])
    def test_missing_channel_blocks(self):
        sp=self.changed_spec(lambda d:d['inventory_reviews'][0]['channels'].pop());r=self.first(spec=sp);self.assertIn('CHANNEL_UNREVIEWED:NEWSROOM',r['exclusion_reasons']);self.assertIsNone(r['positive_value_signal'])
    def test_http_deferred_url_blocks(self):
        e=copy.deepcopy(self.evidence);e['reports'][0]['report']['deferred_urls']=[FOLDER+'missing.htm'];r=self.first(evidence=e);self.assertIn(FOLDER+'missing.htm',r['inventory']['unresolved_urls']);self.assertIsNone(r['positive_value_signal'])
    def test_actual_sec_index_replayed_not_trusted_report(self):
        e=copy.deepcopy(self.evidence);e['reports'][0]['report']['filings']=[];e['reports'][0]['report']['inventory']={}
        sp=self.changed_spec(lambda d:d['inventory_reviews'][0].update(url_reviews=[x for x in d['inventory_reviews'][0]['url_reviews'] if x['url']!=FOLLOW]));r=self.first(evidence=e,spec=sp);self.assertIn(FOLLOW,r['inventory']['replayed_sec_primary_urls']);self.assertIn(FOLLOW,r['inventory']['unresolved_urls']);self.assertIsNone(r['positive_value_signal'])
    def test_filing_cannot_be_disposed_as_navigation(self):
        sp=self.changed_spec(lambda d:next(x for x in d['inventory_reviews'][0]['url_reviews'] if x['url']==FOLLOW).update(decision='INVENTORY_ONLY'));self.assertIsNone(self.first(spec=sp)['positive_value_signal'])
    def test_immature_cutoff_not_zero(self):
        r=self.first(cutoff=date(2023,11,1));self.assertEqual(r['maturity'],'NOT_YET_EVALUABLE');self.assertIsNone(r['positive_value_signal'])
    def test_deadline_after_horizon_not_zero(self):
        def mutate(d):
            c=d['commitments'][0];c['delivery_period']={'earliest':'2024-06-01','latest':'2024-06-30','anchor_ids':c['baseline_anchor_ids']}
        d=self.build(snapshot=self.variant(mutate));self.assertIsNone(d['rows'][0]['positive_value_signal']);self.assertEqual(d['rows'][1]['positive_value_signal'],1)
    def test_unresolved_deadline(self):
        def mutate(d):
            c=d['commitments'][0];c['delivery_timeframe']='future';c['field_anchor_ids']['delivery_timeframe']=c['baseline_anchor_ids']
        r=self.first(snapshot=self.variant(mutate));self.assertEqual(r['maturity'],'UNKNOWN');self.assertIsNone(r['positive_value_signal'])
    def test_event_not_after_publication_or_commitment(self):
        for day in ('2022-12-01','2023-12-01'):
            def mutate(d):
                f=next(x for x in d['facts'] if x['fact_id']==self.fid);f['event_period'].update(earliest=day,latest=day)
            self.assertIsNone(self.first(snapshot=self.variant(mutate))['positive_value_signal'])
    def test_negative_neutral_and_mixed(self):
        for sign,outcome,value in [('NEGATIVE','NEGATIVE',0),('NEUTRAL','NEUTRAL',0),('MIXED','MIXED',None)]:
            s=self.variant(lambda d:next(f for f in d['facts'] if f['fact_id']==self.fid).update(value_direction=sign));r=self.first(snapshot=s)
            self.assertEqual((r['outcome_status'],r['positive_value_signal']),(outcome,value))
            if sign=='MIXED':self.assertEqual((r['mixed_as_positive'],r['mixed_as_nonpositive']),(1,0))
    def test_adoption_progress_separate(self):
        s=self.variant(lambda d:next(f for f in d['facts'] if f['fact_id']==self.fid).update(kind='ADOPTION',value_direction='UNKNOWN',direction_anchor_ids=[]));r=self.first(snapshot=s);self.assertEqual((r['outcome_status'],r['positive_value_signal'],r['adoption_or_positive_value']),('PROGRESS_ONLY',0,1))
    def test_trend_secondary_sensitivity(self):
        s=self.variant(lambda d:d['relations'][0].update(scope='INITIATIVE',attribution='SUPPORTED_TREND'));r=self.first(snapshot=s);self.assertEqual((r['positive_value_signal'],r['direct_or_supported_trend']),(None,1));self.assertTrue(r['coverage_complete'])
    def test_visual_review_required(self):
        e=copy.deepcopy(self.evidence);e['scans'][self.h1]['visual_pages']=[7];self.assertIsNone(self.first(evidence=e)['positive_value_signal'])
        sp=self.changed_spec(lambda d:d['source_reviews'][1].update(visual_reviews=[{'page':7,'decision':'NO_ADDITIONAL_MATERIAL','rationale':'Fixture visually reviewed.'}]));self.assertEqual(self.first(evidence=e,spec=sp)['positive_value_signal'],1)
    def test_unsupported_publication_date_blocks(self):
        s=self.variant(lambda d:d['sources'][1]['publication'].update(earliest='2023-10-02',latest='2023-10-02'));self.assertIsNone(self.first(snapshot=s)['positive_value_signal'])
    def test_raw_receipt_bytes_checked(self):
        p=self.case/'raw'/self.h1;old=p.read_bytes();p.write_bytes(b'changed')
        try:
            with self.assertRaisesRegex(ValueError,'receipt changed'):r4_load_evidence(self.snapshot,[(self.root,self.jid)],[self.case])
        finally:p.write_bytes(old)
    def test_actual_r2_audit_replayed(self):
        p=self.folder/'stage_audit.json';old=p.read_bytes();d=json.loads(old);d['groups'][0]['scanned_segment_ids']=[];p.write_text(json.dumps(d),encoding='utf8')
        state_path=self.folder/'state.json';old_state=state_path.read_bytes();state=json.loads(old_state)
        try:
            with self.assertRaisesRegex(ValueError,'hash changed'):r4_load_evidence(self.snapshot,[(self.root,self.jid)],[self.case])
            # Even if an audit checksum is regenerated, replay still reconciles coverage.
            from models import sha256
            state['stage_audit_sha256']=sha256(p.read_bytes());state_path.write_text(json.dumps(state),encoding='utf8')
            with self.assertRaisesRegex(ValueError,'coverage mismatch'):r4_load_evidence(self.snapshot,[(self.root,self.jid)],[self.case])
        finally:p.write_bytes(old);state_path.write_bytes(old_state)
    def test_dropped_fact_fails_ingestion(self):
        s=self.variant(lambda d:(d.update(relations=[]),d.update(facts=[f for f in d['facts'] if f['fact_id']!=self.fid])))
        with self.assertRaisesRegex(ValueError,'dropped or changed'):r4_load_evidence(s,[(self.root,self.jid)],[self.case])
    def test_month_end_leap(self):self.assertEqual(_r4_months(date(2024,2,29),12),date(2025,2,28))
    def test_aggregate_anonymized_and_no_false_precision(self):
        d=self.build();a=r4_analyze(d);self.assertEqual(a['primary']['eligible_n'],1);self.assertTrue(all(x['spearman'] is None for x in a['primary']['features']));self.assertNotIn(ISSUER,json.dumps(a));self.assertNotIn(self.cid,json.dumps(a))
    def test_descriptive_association_and_missing_bounds(self):
        base=self.first();rs=[]
        for i in range(12):
            r=copy.deepcopy(base);r['commitment_id']=str(i);r['issuer_id']=str(i%2);r['coding']['tracking']=int(i>=6);r['coding']['rollout']='PHASED' if i>=6 else 'ALL_AT_ONCE';r['positive_value_signal']=int(i>=6);rs.append(r)
        r=copy.deepcopy(rs[0]);r['positive_value_signal']=None;r['commitment_id']='missing';rs.append(r)
        a=_r4_stats(rs,'positive_value_signal');f=next(x for x in a['features'] if x['feature']=='tracking');self.assertEqual(f['spearman'],1);self.assertEqual(f['risk_differences'][0]['risk_difference'],1);self.assertEqual(a['mature_missing_sensitivity']['unknown_n'],1);self.assertIsNone(next(x for x in a['features'] if x['feature']=='rollout')['spearman'])
    def test_investor_primary_news_release_sensitivity(self):
        d=self.snapshot.model_dump(mode='json');next(s for s in d['sources'] if s['file_sha256']==self.h1)['source_type']='PRESS_RELEASE'
        e=copy.deepcopy(self.evidence);e['scans'][self.h1]['source_type']='PRESS_RELEASE'
        # Pure endpoint test; raw R2 plan/source type checking separately runs on ingestion.
        r=self.first(snapshot=R1ResearchSnapshot.model_validate(d),evidence=e)
        self.assertEqual((r['primary_outcome_status'],r['outcome_status'],r['positive_value_signal'],r['broader_source_signal']),('UNKNOWN','POSITIVE',None,1))
    def test_supplementary_baseline_not_primary(self):
        d=self.snapshot.model_dump(mode='json');next(s for s in d['sources'] if s['file_sha256']==self.h0)['source_type']='PRESS_RELEASE'
        e=copy.deepcopy(self.evidence);e['scans'][self.h0]['source_type']='PRESS_RELEASE'
        r=self.first(snapshot=R1ResearchSnapshot.model_validate(d),evidence=e)
        self.assertIsNone(r['positive_value_signal']);self.assertEqual(r['broader_source_signal'],1)
    def test_rejected_discovery_requires_independent_review(self):
        e=copy.deepcopy(self.evidence);a=next(f for f in self.snapshot.facts if f.fact_id==self.fid).anchor_ids
        e['scans'][self.h1]['rejected_candidates']=[{'candidate_id':'rejected','anchor_ids':a,'model_rationale':'test'}]
        self.assertIsNone(self.first(evidence=e)['positive_value_signal'])
        sp=self.changed_spec(lambda d:d['source_reviews'][1].update(rejected_candidate_reviews=[dict(candidate_id='rejected',anchor_ids=a,decision='CONFIRM_REJECTED',**REVIEW)]))
        self.assertEqual(self.first(evidence=e,spec=sp)['positive_value_signal'],1)
    def test_discovery_checkpoint_integrity(self):
        p=next((self.folder/'checkpoints').glob('*.discover.json'));old=p.read_bytes();d=json.loads(old);d['request_sha256']='invalid';p.write_text(json.dumps(d),encoding='utf8')
        try:
            with self.assertRaisesRegex(ValueError,'discovery request changed'):r4_load_evidence(self.snapshot,[(self.root,self.jid)],[self.case])
        finally:p.write_bytes(old)
    def test_window_gaps_are_not_complete(self):
        e=copy.deepcopy(self.evidence);e['reports'][0]['report']['window_end']='2023-06-01';b=copy.deepcopy(e['reports'][0]);b['report']['window_start']='2023-06-03';b['report']['window_end']='2024-01-01';e['reports'].append(b)
        self.assertIn('R3_WINDOW_CASE_COVERAGE_GAP',self.first(evidence=e)['exclusion_reasons'])
        b['report']['window_start']='2023-06-02';self.assertEqual(self.first(evidence=e)['positive_value_signal'],1)
    def test_official_archive_replay_missing_link(self):
        e=copy.deepcopy(self.evidence);raw=b'<html><a href="/global/news/press-release/missing">Later disclosure</a></html>';h=sha256(raw)
        e['raw_sources'][h]=raw;e['reports'][0]['verified'][NEWS]={h}
        sp=self.changed_spec(lambda d:next(x for x in d['inventory_reviews'][0]['url_reviews'] if x['url']==NEWS).update(sha256=h))
        r=self.first(evidence=e,spec=sp);self.assertIn('https://www.citigroup.com/global/news/press-release/missing',r['inventory']['unresolved_urls']);self.assertIsNone(r['positive_value_signal'])
    def test_rendered_receipt_requires_static_origin_and_replays_links(self):
        from test_retrieval import DynamicRetrievalTests
        raw=DynamicRetrievalTests.SHELL;h=sha256(raw)
        rendered=b'<html><body><a href="/global/news/press-release/2023/dynamic">Discovered release</a></body></html>';rh=sha256(rendered)
        with tempfile.TemporaryDirectory() as d:
            import shutil
            case=Path(d)/'case';shutil.copytree(self.case,case)
            report=json.loads((case/'search.json').read_bytes());(case/'raw'/h).write_bytes(raw);(case/'raw'/rh).write_bytes(rendered)
            report['http_events'] += [{'url':NEWS,'status':'OK','sha256':h},{'url':NEWS,'status':'OK','sha256':rh,'transport':'browser_rendered_derived','static_sha256':h,'capture_policy':'visible_dom_sanitized_v1'}]
            (case/'search.json').write_text(json.dumps(report),encoding='utf8')
            e=r4_load_evidence(self.snapshot,[(self.root,self.jid)],[case]);self.assertNotIn(h,e['receipts'][(ISSUER,NEWS)]);self.assertIn(rh,e['receipts'][(ISSUER,NEWS)])
            sp=self.changed_spec(lambda d:next(x for x in d['inventory_reviews'][0]['url_reviews'] if x['url']==NEWS).update(sha256=rh))
            self.assertIn('https://www.citigroup.com/global/news/press-release/2023/dynamic',self.first(evidence=e,spec=sp)['inventory']['unresolved_urls'])
            report['http_events'][-1]['static_sha256']='0'*64;(case/'search.json').write_text(json.dumps(report),encoding='utf8')
            with self.assertRaisesRegex(ValueError,'static receipt'):r4_load_evidence(self.snapshot,[(self.root,self.jid)],[case])
    def test_blank_review_template_never_approves(self):
        sp=r4_review_template(self.snapshot,self.evidence,INTEGRATION_CUTOFF)
        self.assertTrue(sp['inventory_reviews']);self.assertTrue(all(not x['reviewer'] for x in sp['source_reviews']));self.assertIsNone(self.first(spec=sp)['positive_value_signal'])
    def test_private_csv_and_anonymous_exports(self):
        d=self.build()
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'export';r4_export(d,p);private=(p/'private_commitments.csv').read_text(encoding='utf-8-sig');public=(p/'aggregate_primary_rates.csv').read_text(encoding='utf-8-sig')
            self.assertIn('investment_type',private);self.assertIn('specificity_status',private);self.assertNotIn(ISSUER,public);self.assertNotIn(self.cid,public)
            with self.assertRaises(FileExistsError):r4_export(d,p)
    def test_unscanned_originals_visible_in_aggregate(self):
        e=copy.deepcopy(self.evidence);e['known_sources']['f'*64]='Wells_Fargo';d=self.build(evidence=e);a=r4_analyze(d)
        self.assertEqual(a['data_status'],'PARTIAL_REVIEWED_SAMPLE');self.assertEqual(a['original_source_coverage']['registered_issuers'],2);self.assertEqual(a['original_source_coverage']['scanned_issuers'],1)
