"""Offline regression tests for tracking contracts."""
from __future__ import annotations


# --- Commitment Registry ---
import copy
import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path

from tracking import build_registry, current_registry, persist_registry, persist_review, review_grouping
from models import ResearchBatch, Document, SourceSection, Initiative, Evidence, EvidenceType, ParserStatus, SupportStatus, AttributionStatus, CommitmentCoding, Rollout
from jobs import commitment_registry, initialize, connect

A='Atlas Assist will offer Spanish language support next year.'
B='Atlas Assist will provide account management services.'
C='Atlas Assist will roll out to clients in the coming months.'
COMPOSITE=A+' '+B


def make_batch(quotes, *, file='file1', bank='Nimble Trust', product='Atlas Assist',
               published=date(2024,1,15), source=None, supported=True, suffix='1'):
    sha=hashlib.sha256(file.encode()).hexdigest()
    doc=Document(document_id='d'+suffix, file_sha256=sha, filename=file+'.txt',file_type='txt',
                 publication_date=published,parser_status=ParserStatus.COMPLETE)
    section=SourceSection(section_id='s'+suffix,document_id=doc.document_id,
                          source_locator='paragraph 1',text=source or '\n'.join(quotes))
    i=Initiative(initiative_id='i'+suffix,bank_name=bank,canonical_name=product)
    ev=[];codes=[]
    for n,quote in enumerate(quotes):
        item=Evidence(evidence_id=f'e{suffix}_{n}',document_id=doc.document_id,
                      section_id=section.section_id,source_locator=section.source_locator,
                      initiative_id=i.initiative_id,verbatim_quote=quote,
                      evidence_type=EvidenceType.COMMITMENT,publication_date=published,
                      source_support_status=SupportStatus.EXACT,
                      product_attribution_status=AttributionStatus.SUPPORTED if supported else AttributionStatus.AMBIGUOUS)
        ev.append(item)
        codes.append(CommitmentCoding(coding_id=f'c{suffix}_{n}',evidence_id=item.evidence_id,
            specificity=1,success_metric=0,timeframe=1,rollout=Rollout.UNCLEAR,governance=0,tracking=0,
            coding_rationale='Source-backed preliminary coding.'))
    return ResearchBatch(batch_id='b'+suffix,documents=[doc],initiatives=[i],source_sections=[section],evidence=ev,coding=codes)


def snap(b,job='j1',rev=0,status='PRELIMINARY'):
    return job,rev,status,b,hashlib.sha256(b.model_dump_json().encode()).hexdigest()


def plan(reg,action,ids,**kwargs):
    return {'registry_id':reg['registry_id'],'reviewer':'test-reviewer',
            'decisions':[{'action':action,'candidate_ids':ids,'rationale':'Synthetic contract test',**kwargs}]}


class RegistryTests(unittest.TestCase):
    def test_exact_same_source_duplicate_import_and_stable_id(self):
        b1=make_batch([A]); b2=make_batch([A],suffix='2')
        r1=build_registry([snap(b1)])
        r2=build_registry([snap(b2,'j2'),snap(b1)])
        self.assertEqual(r2['counts']['candidate_commitments'],1)
        self.assertEqual(r2['candidates'][0]['commitment_id'],r1['candidates'][0]['commitment_id'])
        self.assertEqual(len(r2['candidates'][0]['sources']),2)
        self.assertEqual(r2,build_registry([snap(b1),snap(b2,'j2')]))

    def test_full_composite_partition_retains_both_source_anchors(self):
        b=make_batch([A,B,COMPOSITE],source=COMPOSITE)
        r=build_registry([snap(b)])
        self.assertEqual(r['counts']['candidate_commitments'],2)
        self.assertEqual(r['counts']['partitioned_composite_evidence'],1)
        self.assertEqual(r['counts']['source_anchor_links'],4)
        self.assertEqual({c['statement'] for c in r['candidates']},{A,B})
        for c in r['candidates']:
            self.assertEqual(len(c['sources']),2)
            split=next(a for a in c['sources'] if a['evidence_id']=='e1_2')
            self.assertEqual(split['original_quote'][split['quote_start']:split['quote_end']],c['statement'])
            self.assertEqual(split['coding_scope'],'PARENT_ONLY_RECODE_REQUIRED')
            self.assertEqual(split['coding_references'][0]['evidence_id'],'e1_2')

    def test_unresolved_compound_not_silently_discarded_or_split(self):
        r=build_registry([snap(make_batch([A,COMPOSITE],source=COMPOSITE))])
        self.assertEqual(r['counts']['candidate_commitments'],2)
        self.assertEqual(r['counts']['partitioned_composite_evidence'],0)
        comp=next(c for c in r['candidates'] if c['statement']==COMPOSITE)
        self.assertIn('POSSIBLE_COMPOUND_REVIEW',comp['flags'])
        self.assertEqual(len(r['restatement_proposals']),1)

    def test_different_documents_same_relative_timing_do_not_auto_merge(self):
        r=build_registry([snap(make_batch([A],file='x')),snap(make_batch([A],file='y',suffix='2',published=date(2025,1,1)),'j2')])
        self.assertEqual(r['counts']['candidate_commitments'],2)
        self.assertEqual(len(r['restatement_proposals']),1)
        self.assertTrue(all(c['timing_text']==['next year'] for c in r['candidates']))

    def test_different_banks_never_merge(self):
        r=build_registry([snap(make_batch([A])),snap(make_batch([A],bank='Different Bank',suffix='2'),'j2')])
        self.assertEqual(r['counts']['candidate_commitments'],2)
        self.assertEqual(r['restatement_proposals'],[])
        with self.assertRaisesRegex(ValueError,'different banks'):
            review_grouping(r,plan(r,'MERGE',[c['commitment_id'] for c in r['candidates']],scope='FEATURE_OR_CAPABILITY'))

    def test_same_product_distinct_feature_and_product_scope(self):
        r=build_registry([snap(make_batch([A,B,C]))])
        scopes={c['statement']:c['scope_hint'] for c in r['candidates']}
        self.assertEqual(scopes[A],'FEATURE_OR_CAPABILITY')
        self.assertEqual(scopes[B],'FEATURE_OR_CAPABILITY')
        self.assertEqual(scopes[C],'PRODUCT_ROLLOUT')
        self.assertTrue(all(c['outcome_signal']=='SEARCH_INCOMPLETE' and c['outcome_assessment']=='NOT_RUN' for c in r['candidates']))
        self.assertEqual(r['counts']['formal_research_approvals_created'],0)

    def test_at_launch_plural_feature_is_not_product_rollout(self):
        q='At launch, Atlas Assist will support debit cards and credit limits.'
        r=build_registry([snap(make_batch([q]))]);self.assertEqual(r['candidates'][0]['scope_hint'],'FEATURE_OR_CAPABILITY')

    def test_blocked_or_unverified_records_preserved_separately(self):
        r=build_registry([snap(make_batch([A])),snap(make_batch([A],source='Other content only.',suffix='2'),'j2',0,'BLOCKED')])
        self.assertEqual(r['counts']['candidate_commitments'],2)
        bad=next(c for c in r['candidates'] if 'BLOCKED_SOURCE' in c['flags'])
        self.assertIn('SOURCE_ANCHOR_NOT_EXACT',bad['flags'])
        with self.assertRaisesRegex(ValueError,'source/identity'):
            review_grouping(r,plan(r,'CONFIRM',[bad['commitment_id']],scope='FEATURE_OR_CAPABILITY'))

    def test_no_silent_merging_unattributed(self):
        r=build_registry([snap(make_batch([A],bank=None))]);self.assertIn('IDENTITY_NEEDS_REVIEW',r['candidates'][0]['flags'])

    def test_manual_merge_keeps_all_evidence_and_no_outcome_approval(self):
        r=build_registry([snap(make_batch([A],file='x')),snap(make_batch([A],file='y',suffix='2'),'j2')])
        ids=[c['commitment_id'] for c in r['candidates']]
        result=review_grouping(r,plan(r,'MERGE',ids,scope='FEATURE_OR_CAPABILITY'))
        self.assertEqual(result['status'],'GROUPING_REVIEW_ONLY_NOT_RESEARCH_APPROVAL')
        self.assertEqual(len(result['decisions'][0]['groups'][0]['sources']),2)
        self.assertEqual(result['unreviewed_candidate_ids'],[])

    def test_manual_split_requires_exact_full_coverage_and_keeps_coding_parent_only(self):
        r=build_registry([snap(make_batch([COMPOSITE]))]);cid=r['candidates'][0]['commitment_id']
        parts=[{'quote':A,'scope':'FEATURE_OR_CAPABILITY'},{'quote':B,'scope':'FEATURE_OR_CAPABILITY'}]
        reviewed=review_grouping(r,plan(r,'SPLIT',[cid],parts=parts))
        self.assertEqual(len(reviewed['decisions'][0]['groups']),2)
        self.assertTrue(all(a['coding_scope']=='PARENT_ONLY_RECODE_REQUIRED' for g in reviewed['decisions'][0]['groups'] for a in g['sources']))
        parts[1]['quote']='Atlas Assist will offer a new service.'
        with self.assertRaisesRegex(ValueError,'complete parent'):
            review_grouping(r,plan(r,'SPLIT',[cid],parts=parts))

    def test_stale_and_double_review_rejected(self):
        r=build_registry([snap(make_batch([A]))]);cid=r['candidates'][0]['commitment_id']
        p=plan(r,'UNCERTAIN',[cid]);p['registry_id']='old'
        with self.assertRaisesRegex(ValueError,'Stale'):review_grouping(r,p)
        p=plan(r,'UNCERTAIN',[cid]);p['decisions']*=2
        with self.assertRaisesRegex(ValueError,'conflicting'):review_grouping(r,p)

    def test_sqlite_reads_latest_revision_and_append_only_persistence(self):
        with tempfile.TemporaryDirectory() as temp:
            db=Path(temp)/'test.sqlite3';initialize(db)
            base=make_batch([A]);new=make_batch([A,B])
            with connect(db) as con:
                con.execute("INSERT INTO app_jobs (job_id,created_at,updated_at,status,files_json,model,max_calls) VALUES ('j1','1','1','PRELIMINARY','[]','fake',1)")
                con.execute('INSERT INTO app_batches VALUES (?,?,?,?,?,?)',('j1',base.batch_id,base.model_dump_json(),'{}','{}','1'))
                con.execute('INSERT INTO app_batch_revisions VALUES (?,?,?,?,?,?,?,?)',('j1',1,'r1',new.model_dump_json(),'{}','{}','[]','2'))
            before=db.read_bytes();r=commitment_registry(db)
            self.assertEqual(before,db.read_bytes());self.assertEqual(r['counts']['candidate_commitments'],2)
            self.assertEqual(r['batch_snapshots'][0]['revision'],1)
            self.assertEqual(r,persist_registry(db));self.assertEqual(r,persist_registry(db))
            p=plan(r,'CONFIRM',[r['candidates'][0]['commitment_id']],scope='FEATURE_OR_CAPABILITY')
            persist_review(db,p)
            with connect(db) as con:
                self.assertEqual(con.execute('SELECT count(*) FROM app_commitment_registry_snapshots').fetchone()[0],1)
                self.assertEqual(con.execute('SELECT count(*) FROM app_commitment_grouping_reviews').fetchone()[0],1)
                self.assertEqual(con.execute('SELECT batch_json FROM app_batches').fetchone()[0],base.model_dump_json())
                self.assertEqual(con.execute('SELECT batch_json FROM app_batch_revisions').fetchone()[0],new.model_dump_json())
                self.assertEqual(con.execute('SELECT count(*) FROM app_reviews').fetchone()[0],0)
                self.assertEqual(con.execute('PRAGMA foreign_key_check').fetchall(),[])
                con.execute('UPDATE app_batch_revisions SET batch_json=? WHERE job_id=?',(base.model_dump_json(),'j1'))
            with self.assertRaisesRegex(ValueError,'Stale'):persist_review(db,p)

    def test_missing_db_does_not_create_file(self):
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/'missing.db'
            with self.assertRaises(FileNotFoundError):current_registry(p)
            self.assertFalse(p.exists())


# --- Research Tracker ---
import copy
import csv
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from contextlib import closing

from jobs import connect, initialize, historical_candidates
from tracking import current_registry, persist_review, _readonly
from models import EvidenceType, ParserStatus
from identity import evaluate_relation, negative_signal
from tracking import build_snapshot, read_report, persist, review_template, validate_plan, export_csv

START='2024-01-15'; CUTOFF='2025-12-31'
PRODUCT='Atlas Assist'; LAUNCH='Atlas Assist will launch in the coming months.'
FEATURE='At launch, Atlas Assist will provide debit cards and credit limits.'
LANG='Atlas Assist will provide Spanish language support next year.'
USAGE='Atlas Assist handled 600 million customer interactions in 2025.'
DELAY='Atlas Assist was cancelled in 2025.'


def later_batch(quote=USAGE,kind='ADOPTION', *, file='later', suffix='2', bank='Nimble Trust',product=PRODUCT,partial=False):
    b=make_batch([quote],file=file,suffix=suffix,bank=bank,product=product,published=date(2025,12,30))
    e=b.evidence[0];e.evidence_type=EvidenceType(kind);b.coding=[]
    if kind=='ADOPTION':e.metric_name='Customer interactions';e.metric_value='600 million';e.metric_period='2025'
    if partial:b.documents[0].parser_status=ParserStatus.PARTIAL
    return b


class TrackerTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name);self.db=self.root/'test.db';initialize(self.db)

    def insert(self,b,job):
        with connect(self.db) as con:
            con.execute('INSERT INTO app_jobs (job_id,created_at,updated_at,status,files_json,model,max_calls) VALUES (?,?,?,?,?,?,?)',(job,'1','1','PRELIMINARY','[]','fake',1))
            con.execute('INSERT INTO app_batches VALUES (?,?,?,?,?,?)',(job,b.batch_id,b.model_dump_json(),'{}','{}','1'))

    def early(self,quotes=(LAUNCH,FEATURE,LANG)):
        self.insert(make_batch(list(quotes),product=PRODUCT),'j1')

    def snapshot(self):
        with closing(_readonly(self.db)) as con:return build_snapshot(con)[0]

    def confirm(self, statement,scope='FEATURE_OR_CAPABILITY'):
        reg=current_registry(self.db);c=next(x for x in reg['candidates'] if x['statement']==statement)
        persist_review(self.db,{'registry_id':reg['registry_id'],'reviewer':'test reviewer','decisions':[{'action':'CONFIRM','candidate_ids':[c['commitment_id']],'rationale':'Synthetic grouping decision','scope':scope}]})
        return c['commitment_id']

    def coverage(self,snap,cid,*,status='REVIEWED_DECLARED_SCOPE',not_before=None):
        docs=[{'document_ref':d['document_ref'],'publication_date':d['publication_date'],
               'date_basis':'Synthetic source date','review_note':'Manually inspected synthetic document'} for d in snap['documents']]
        return {'commitment_id':cid,'search_start':START,'search_end':CUTOFF,'source_types':['official reports'],
                'search_terms':['Atlas Assist','Spanish'],'scope_description':'Synthetic complete corpus only',
                'documents_reviewed':docs,'missing_sources':[],'status':status,'rationale':'Synthetic manual coverage check',
                'not_before':not_before,'timing_basis':'Synthetic reviewed timing source' if not_before else None,'cue_resolutions':[]}

    def plan(self,snap,coverage=None,links=None):
        return {'snapshot_id':snap['snapshot_id'],'reviewer':'test reviewer','coverage':coverage or [],'links':links or []}

    def test_aggregate_usage_links_only_product_rollout(self):
        self.early();self.insert(later_batch(),'j2');r=read_report(self.db,CUTOFF)
        self.assertEqual(r['counts']['candidate_links'],1)
        self.assertEqual(r['counts']['outcome_signals'],{'FOUND':1,'SEARCH_INCOMPLETE':2})
        row=next(x for x in r['rows'] if x['outcome_signal']=='FOUND');self.assertEqual(row['statement'],LAUNCH)
        self.assertIsNone(row['success']);self.assertIsNone(row['roi']);self.assertFalse(row['formal_research_approved'])
        self.assertEqual(len(historical_candidates('j2',self.db)),1)
        anchor=row['links'][0]['pairs'][0]['later_anchor'];self.assertEqual(anchor['original_quote'],USAGE)
        self.assertEqual(anchor['source_locator'],'paragraph 1');self.assertEqual(len(anchor['document']['file_sha256']),64)

    def test_explicit_adverse_is_found_not_success(self):
        self.early();self.insert(later_batch(DELAY,'CONTEXT'),'j2');r=read_report(self.db,CUTOFF)
        row=next(x for x in r['rows'] if x['outcome_signal']=='FOUND')
        self.assertEqual(row['statement'],LAUNCH);self.assertEqual(row['disclosure_types'],['ADVERSE_DISCLOSURE']);self.assertIsNone(row['success'])

    def test_no_followup_is_not_failure(self):
        self.early([LANG]);r=read_report(self.db,CUTOFF)
        self.assertEqual(r['rows'][0]['outcome_signal'],'SEARCH_INCOMPLETE');self.assertIsNone(r['rows'][0]['success'])

    def test_bounded_search_no_signal_requires_confirmed_grouping_and_review(self):
        self.early([LANG]);self.insert(later_batch(),'j2');cid=self.confirm(LANG)
        s=self.snapshot();c=self.coverage(s,cid);r=persist(self.db,CUTOFF,self.plan(s,[c]))
        self.assertEqual(r['rows'][0]['outcome_signal'],'SEARCHED_NO_PUBLIC_SIGNAL')
        self.assertEqual(r['rows'][0]['coverage']['reviewer'],'test reviewer');self.assertIsNone(r['rows'][0]['success'])
        self.assertEqual(read_report(self.db,'2026-01-01')['rows'][0]['outcome_signal'],'SEARCH_INCOMPLETE')

    def test_no_signal_rejects_unreviewed_grouping(self):
        self.early([LANG]);self.insert(later_batch(),'j2');s=self.snapshot();cid=s['commitments'][0]['commitment_id']
        with self.assertRaisesRegex(ValueError,'confirmed grouping'):validate_plan(s,self.plan(s,[self.coverage(s,cid)]))

    def test_incomplete_parser_prevents_coverage(self):
        self.early([LANG]);self.insert(later_batch(partial=True),'j2');cid=self.confirm(LANG);s=self.snapshot()
        with self.assertRaisesRegex(ValueError,'Incomplete/blocked'):validate_plan(s,self.plan(s,[self.coverage(s,cid)]))

    def test_missing_sources_prevent_complete_coverage(self):
        self.early([LANG]);self.insert(later_batch(),'j2');cid=self.confirm(LANG);s=self.snapshot();c=self.coverage(s,cid);c['missing_sources']=['2025 press releases']
        with self.assertRaisesRegex(ValueError,'no known missing'):validate_plan(s,self.plan(s,[c]))

    def test_baseline_only_cannot_establish_absence(self):
        self.early([LANG]);cid=self.confirm(LANG);s=self.snapshot()
        with self.assertRaisesRegex(ValueError,'distinct later'):validate_plan(s,self.plan(s,[self.coverage(s,cid)]))

    def test_not_yet_evaluable_requires_explicit_timing_review(self):
        self.early([LANG]);cid=self.confirm(LANG);s=self.snapshot();c=self.coverage(s,cid,status='INCOMPLETE',not_before='2026-12-31')
        r=persist(self.db,CUTOFF,self.plan(s,[c]));self.assertEqual(r['rows'][0]['outcome_signal'],'NOT_YET_EVALUABLE')
        c['timing_basis']=''
        with self.assertRaisesRegex(ValueError,'timing rationale'):validate_plan(s,self.plan(s,[c]))

    def test_unknown_identity_stays_visible(self):
        b=make_batch([LANG],bank=None);self.insert(b,'j1')
        self.assertEqual(read_report(self.db,CUTOFF)['counts']['outcome_signals'],{'UNKNOWN':1})

    def test_link_review_separate_from_research_approval(self):
        self.early([LAUNCH]);self.insert(later_batch(),'j2');s=self.snapshot();l=s['links'][0]['link_id']
        r=persist(self.db,CUTOFF,self.plan(s,links=[{'link_id':l,'decision':'SUPPORTED','rationale':'Synthetic link review'}]))
        self.assertEqual(r['rows'][0]['supported_link_count'],1);self.assertEqual(r['counts']['formal_research_approvals_created'],0)
        with connect(self.db) as con:self.assertEqual(con.execute('select count(*) from app_reviews').fetchone()[0],0)

    def test_rejected_link_is_not_positive_or_failure(self):
        self.early([LAUNCH]);self.insert(later_batch(),'j2');s=self.snapshot();l=s['links'][0]['link_id']
        r=persist(self.db,CUTOFF,self.plan(s,links=[{'link_id':l,'decision':'REJECTED','rationale':'Synthetic rejection'}]))
        self.assertEqual(r['rows'][0]['outcome_signal'],'SEARCH_INCOMPLETE');self.assertEqual(r['rows'][0]['links'][0]['review_status'],'REJECTED')

    def test_revision_invalidates_old_review_without_deleting_history(self):
        self.early([LAUNCH]);self.insert(later_batch(),'j2');s=self.snapshot();l=s['links'][0]['link_id'];p=self.plan(s,links=[{'link_id':l,'decision':'SUPPORTED','rationale':'Synthetic link review'}]);persist(self.db,CUTOFF,p)
        b=later_batch('Atlas Assist handled 600 million customer interactions in 2025.','ADOPTION');b.evidence[0].metric_name='Different metric'
        with connect(self.db) as con:con.execute('INSERT INTO app_batch_revisions VALUES (?,?,?,?,?,?,?,?)',('j2',1,'rev',b.model_dump_json(),'{}','{}','[]','2'))
        self.assertEqual(read_report(self.db,CUTOFF)['counts']['supported_link_reviews'],0)
        with self.assertRaisesRegex(ValueError,'Stale'):persist(self.db,CUTOFF,p)
        with connect(self.db) as con:self.assertEqual(con.execute('select count(*) from app_tracking_reviews').fetchone()[0],1)

    def test_read_only_idempotent_and_append_only(self):
        self.early();self.insert(later_batch(),'j2');before=self.db.read_bytes();a=read_report(self.db,CUTOFF);self.assertEqual(before,self.db.read_bytes())
        self.assertEqual(a,persist(self.db,CUTOFF));self.assertEqual(a,persist(self.db,CUTOFF))
        with connect(self.db) as con:
            self.assertEqual(con.execute('select count(*) from app_tracking_reports').fetchone()[0],1)
            self.assertEqual(con.execute('select count(*) from app_batches').fetchone()[0],2)
            self.assertEqual(con.execute('PRAGMA foreign_key_check').fetchall(),[])
        out=self.root/'tracker.csv';export_csv(a,out)
        with out.open(encoding='utf-8-sig',newline='') as f:rows=list(csv.DictReader(f))
        self.assertEqual(len(rows),3);self.assertTrue(json.loads(rows[0]['source_anchors']))

    def test_different_products_not_matched(self):
        self.early([LAUNCH]);self.insert(later_batch('Another Product handled 600 million customer interactions in 2025.',product='Another Product'),'j2')
        self.assertEqual(read_report(self.db,CUTOFF)['counts']['candidate_links'],0)

    def test_old_observation_in_new_report_not_matched(self):
        self.early([LAUNCH]);self.insert(later_batch('Atlas Assist handled 600 million customer interactions in 2023.'),'j2')
        self.assertEqual(read_report(self.db,CUTOFF)['counts']['candidate_links'],0)

    def test_template_never_creates_reviews(self):
        self.early();before=self.db.read_bytes();t=review_template(self.db);self.assertEqual(t['plan']['links'],[]);self.assertEqual(t['plan']['coverage'],[]);self.assertEqual(before,self.db.read_bytes())


class RulesTests(unittest.TestCase):
    def test_plural_feature_and_different_languages(self):
        self.assertIsNone(evaluate_relation('COMMITMENT',FEATURE,'ADOPTION',USAGE,PRODUCT,later_metric='600 million'))
        self.assertIsNone(evaluate_relation('COMMITMENT',LANG,'CAPABILITY','Atlas Assist now provides French language support.',PRODUCT))
        self.assertIsNotNone(evaluate_relation('COMMITMENT',LANG,'CAPABILITY','Atlas Assist now provides Spanish language support.',PRODUCT))

    def test_new_feature_launch_not_product_launch(self):
        self.assertIsNone(evaluate_relation('COMMITMENT','Atlas Assist will launch biometric authentication next year.','ADOPTION',USAGE,PRODUCT,later_metric='600 million'))

    def test_transaction_cancellation_not_product_cancellation(self):
        self.assertIsNone(evaluate_relation('COMMITMENT',LAUNCH,'CONTEXT','Atlas Assist handles subscription cancellation.',PRODUCT))
        self.assertIsNotNone(evaluate_relation('COMMITMENT',LAUNCH,'CONTEXT','Atlas Assist rollout was delayed in 2025.',PRODUCT))

    def test_no_adverse_from_hypothetical_or_denial(self):
        for text in ['Atlas Assist was not cancelled.','Atlas Assist might be delayed.','If Atlas Assist is delayed, the bank will review.']:
            self.assertFalse(negative_signal(text),text)

    def test_parent_child_not_conflated(self):
        from jobs import _product_identity
        from types import SimpleNamespace
        self.assertFalse(_product_identity(SimpleNamespace(canonical_name='CashPro Chat',aliases=[]))&_product_identity(SimpleNamespace(canonical_name='CashPro',aliases=[])))


# --- Research Discovery ---
import unittest,tempfile
from pathlib import Path
from datetime import date
from contextlib import closing
from jobs import initialize, connect, list_jobs
from identity import bank_key
from tracking import _readonly
from tracking import build_snapshot, read_report
from analytics import read_dataset
from models import audit_batch, EvidenceType
from tracking import research_group, local_candidate_batch, session_label, inventory_from_snapshots, discovery_leads, future_classification_cues, source_inventory_summary, read_discovery

class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.db=Path(t.name)/'test.db';initialize(self.db)
    def insert(self,b,job,status='PRELIMINARY'):
        with connect(self.db) as c:
            c.execute('INSERT INTO app_jobs (job_id,created_at,updated_at,status,files_json,model,max_calls) VALUES (?,?,?,?,?,?,?)',(job,'2025-01-01T00:00:00+00:00','1',status,'[]','fake',1))
            c.execute('INSERT INTO app_batches VALUES (?,?,?,?,?,?)',(job,b.batch_id,b.model_dump_json(),'{}','{}','1'))
    def test_group_affiliation_not_legal_equivalence(self):
        self.assertNotEqual(bank_key('U.S. Bank'),bank_key('U.S. Bancorp'))
        self.assertEqual(research_group('U.S. Bank'),research_group('U.S. Bancorp'))
        self.assertNotEqual(research_group('Unrelated U.S. Bank Holdings')[0],research_group('U.S. Bank')[0])
    def test_deployment_only_documents_count(self):
        b=later_batch(bank='U.S. Bank');self.insert(b,'a')
        inv=source_inventory_summary(self.db);self.assertEqual(inv['groups']['usbancorp']['documents'],1)
        self.assertEqual(len(read_report(self.db,'2025-12-31')['rows']),0)
    def test_blocked_later_record_does_not_exclude_valid_neighbor(self):
        self.insert(make_batch([LAUNCH]),'a')
        b=later_batch()
        # model_copy bypasses hash validation; create via same typed fixture instead
        from models import Evidence, sha256
        bad=b.evidence[0].model_copy(update={'evidence_id':'bad','verbatim_quote':'invented unsupported statement','quote_hash':sha256('invented unsupported statement')})
        b.evidence.append(bad);a=audit_batch(b);self.assertIn('bad',a.blocked_ids);self.assertTrue(local_candidate_batch('BLOCKED',a))
        self.insert(b,'b','BLOCKED');r=read_report(self.db,'2025-12-31')
        self.assertEqual(r['counts']['candidate_links'],1)
        self.assertEqual(r['rows'][0]['links'][0]['pairs'][0]['later_anchor']['original_quote'],USAGE)
        self.assertFalse(r['rows'][0]['formal_research_approved'])
    def test_unexplained_blocked_batch_fails_closed(self):
        self.assertFalse(local_candidate_batch('BLOCKED',audit_batch(later_batch())))
    def test_review_leads_are_not_formal_links_and_cross_bank_never_matched(self):
        self.insert(make_batch([LAUNCH]),'a');b=later_batch()
        from models import AttributionStatus
        b.evidence[0].product_attribution_status=AttributionStatus.AMBIGUOUS
        self.insert(b,'b');self.insert(later_batch(bank='Another Bank',file='other',suffix='3'),'c')
        report=read_report(self.db,'2025-12-31');self.assertEqual(report['counts']['candidate_links'],0)
        leads=read_discovery(self.db,report['rows'],'2025-12-31');xs=next(iter(leads.values()));self.assertTrue(xs);self.assertTrue(all(x['job_id']=='b' for x in xs));self.assertEqual(xs[0]['quote'],USAGE)
        self.assertEqual(read_discovery(self.db,report['rows'],'2025-01-01'),{})
    def test_future_classification_is_review_cue_only(self):
        b=make_batch(['Atlas Assist will integrate additional capabilities.']);b.evidence[0].evidence_type=EvidenceType.CAPABILITY;b.coding=[]
        cues=future_classification_cues(b);self.assertEqual(len(cues),1);self.assertEqual(cues[0]['current_type'],'CAPABILITY');self.assertEqual(b.evidence[0].evidence_type,EvidenceType.CAPABILITY)
    def test_session_label_compact_and_dates(self):
        j={'groups':['Citigroup','U.S. Bancorp','Bank of America'],'filenames':['very-long-file-name.html']*8,'created_at':'2026-11-24T05:45:00+00:00'}
        l=session_label(j,'zh');self.assertIn('3 家銀行',l);self.assertIn('8 份文件',l);self.assertIn('2026-11-24 05:45 UTC',l);self.assertNotIn('very-long-file',l)


# --- Bank Identity ---
import hashlib
import unittest
from collections import Counter
from pathlib import Path
from identity import bank_key, bank_label, resolve, alias_review_candidates, issuer_mentioned
from tracking import build_registry
from extraction import prepare, build_batch
from analytics import read_dataset, DEFAULT_DB, ROOT
from legacy_ui_pages import diagnostics
from legacy_ui_pages import results_page, evidence_metrics
from test_ui import WidgetDouble


class IssuerIdentityTests(unittest.TestCase):
    def test_cohort_aliases(self):
        for variants in [('Wells Fargo','Wells Fargo & Company','WELLS FARGO AND COMPANY'),
                         ('Bank of America','Bank of America Corporation','BofA'),
                         ('Citigroup','Citigroup Inc.','Citi'),
                         ('U.S. Bancorp','US Bancorp'),('U.S. Bank','US Bank')]:
            self.assertEqual(len({bank_key(x) for x in variants}),1)
            self.assertEqual({bank_label(x) for x in variants},{variants[0]})

    def test_no_subsidiary_or_prefix_merge(self):
        for a,b in [('Wells Fargo','Wells Fargo Bank N.A.'),('Wells Fargo','Wells Fargo Advisors'),
                    ('Citigroup','Citibank'),('Citi','Citi Commercial Bank'),
                    ('U.S. Bancorp','U.S. Bank'),('Bank of America','Bank of America N.A.'),
                    ('North Shore Bank','Northshore Bank'),('New Arbor','New Arbor Corporation')]:
            self.assertNotEqual(bank_key(a),bank_key(b))
        self.assertEqual(bank_key(' New Arbor Bank '),bank_key('NEW ARBOR BANK'))
        self.assertEqual(resolve('New Arbor Bank').status,'UNLISTED_CANDIDATE')
        self.assertEqual(alias_review_candidates(['New Arbor','New Arbor Corporation','Wells Fargo','Wells Fargo & Company']),[['New Arbor','New Arbor Corporation']])

    def test_unknown_is_not_an_issuer_or_match(self):
        for s in [None,'Unknown','unknown bank','Unconfirmed','N/A','銀行','未確認']:
            self.assertFalse(bank_key(s));self.assertIsNone(bank_label(s))
        self.assertFalse(issuer_mentioned('This is Acmebank only','Acme'))

    def test_registry_uses_canonical_key_and_preserves_raw_names(self):
        x=make_batch([A],bank='Wells Fargo');y=make_batch([A],bank='Wells Fargo & Company',suffix='2')
        reg=build_registry([snap(x),snap(y,'j2')]);self.assertEqual(reg['counts']['candidate_commitments'],1)
        c=reg['candidates'][0];self.assertEqual(c['bank'],'Wells Fargo')
        self.assertEqual({a['bank_raw'] for a in c['sources']},{'Wells Fargo','Wells Fargo & Company'})
        self.assertEqual({a['bank_key'] for a in c['sources']},{'wellsfargo'})
        self.assertEqual({a['original_quote'] for a in c['sources']},{A})

    def test_cross_document_exact_restatements_remain_reviewable(self):
        x=make_batch([A],bank='BofA');y=make_batch([A],file='different',bank='Bank of America Corporation',suffix='2')
        r=build_registry([snap(x),snap(y,'j2')]);self.assertEqual(r['counts']['candidate_commitments'],2)
        self.assertEqual(len(r['restatement_proposals']),1)

    def test_pipeline_aliases_and_same_product_different_banks(self):
        docs=[('one.txt',b'Wells Fargo plans to launch Atlas Assist.'),
              ('two.txt',b'Wells Fargo & Company launched Atlas Assist.'),
              ('three.txt',b'New Arbor Bank launched Atlas Assist.')]
        p=prepare(docs);replies=[]
        for group in p.call_groups:
            entries=[];evidence=[]
            for sec in group:
                for name in ('Wells Fargo & Company','Wells Fargo','New Arbor Bank'):
                    if sec.text.startswith(name):break
                entries.append({'name':'Atlas Assist','bank':name,'aliases':[]})
                evidence.append({'section_id':sec.section_id,'quote':sec.text,'initiative':'Atlas Assist','type':'DEPLOYMENT'})
            replies.append({'initiatives':entries,'evidence':evidence})
        batch,_=build_batch(p,replies,'offline-identity')
        self.assertEqual(len(batch.initiatives),2)
        self.assertEqual(len(batch.evidence),3)
        lookup={i.initiative_id:bank_key(i.bank_name) for i in batch.initiatives}
        for e in batch.evidence:
            expected='wellsfargo' if 'Wells Fargo' in e.verbatim_quote else bank_key('New Arbor Bank')
            self.assertEqual(lookup[e.initiative_id],expected)
            self.assertEqual(e.product_attribution_status.value,'SUPPORTED')

    def test_issuer_not_transferred_to_unrelated_document(self):
        p=prepare([('one.txt',b'New Arbor Bank launched Atlas Assist.'),('two.txt',b'Other Trust launched Atlas Assist.')]);replies=[]
        for group in p.call_groups:
            replies.append({'initiatives':[{'name':'Atlas Assist','bank':'New Arbor Bank','aliases':[]}],
                'evidence':[{'section_id':s.section_id,'quote':s.text,'initiative':'Atlas Assist','type':'DEPLOYMENT'} for s in group]})
        b,_=build_batch(p,replies,'offline-identity');i={x.initiative_id:x for x in b.initiatives}
        other=next(e for e in b.evidence if 'Other Trust' in e.verbatim_quote)
        self.assertIsNotNone(other.initiative_id)
        self.assertFalse(bank_key(i[other.initiative_id].bank_name))
        self.assertEqual(other.product_attribution_status.value,'SUPPORTED')

    def test_actual_database_and_filter_use_one_key(self):
        if not DEFAULT_DB.exists():self.skipTest('Project database unavailable')
        before=hashlib.sha256(DEFAULT_DB.read_bytes()).hexdigest();ds=read_dataset();rows=ds['rows']
        if not any('Wells Fargo' in str(x['bank']) for x in rows):self.skipTest('Wells Fargo pilot not present')
        self.assertEqual({x['bank'] for x in rows if x['bank_key']=='wellsfargo'},{'Wells Fargo'})
        self.assertTrue(any('600 million' in v for x in rows for v,_,_ in evidence_metrics(x)))
        for lang in ('zh','en'):
            ui=WidgetDouble();results_page(ui,lang,DEFAULT_DB,ROOT)
            w=next((kw for n,a,kw in ui.seen if n=='multiselect' and kw.get('key','').startswith('ref_filter_issuer_keys_v3_')))
            self.assertEqual(w['recorded_options'].count('wellsfargo'),1);self.assertEqual(w['default'],[]);self.assertEqual(w['format_func']('wellsfargo'),'Wells Fargo')
        d=diagnostics();self.assertTrue(any(x['raw_name']=='Wells Fargo & Company' for x in d['issuer_identity']['inventory']))
        self.assertEqual(before,hashlib.sha256(DEFAULT_DB.read_bytes()).hexdigest())


# --- Cross Document ---
import tempfile
import unittest
from pathlib import Path

from jobs import historical_candidates, process_job, result, submit_job
from extraction import publication_date


EARLIER_QUOTE = (
    "Wells Fargo announced that Fargo, a new virtual assistant, "
    "is set to roll out to customers in the coming months."
)
LATER_QUOTE = (
    "Our virtual assistant Fargo, which handled nearly 600 million "
    "autonomous customer interactions in 2025, enhancing personalization and efficiency."
)
EARLIER = ("News Details WELLS FARGO NEW VIRTUAL ASSISTANT "
           "10/24/2022 | Share " + EARLIER_QUOTE).encode('utf-8')
LATER = ("2025 Annual Report. Wells Fargo. Fargo AI Virtual Assistant. "
         + LATER_QUOTE).encode('utf-8')


def fake_extractor(model):
    class Fake:
        def extract(self, payload):
            items = []
            evidence = []
            for source in payload['sources']:
                text = source['text']
                sid = source['section_id']
                if EARLIER_QUOTE in text:
                    items.append({'name': 'Fargo', 'bank': 'Wells Fargo', 'aliases': []})
                    evidence.append({
                        'section_id': sid, 'quote': EARLIER_QUOTE, 'initiative': 'Fargo',
                        'type': 'COMMITMENT', 'commitment': {
                            'specificity': 1, 'success_metric': 0, 'timeframe': 0,
                            'rollout': 'PHASED', 'governance': 0, 'tracking': 0,
                            'rationale': 'The announcement promises a future customer rollout.'}})
                if LATER_QUOTE in text:
                    items.append({'name': 'Fargo', 'bank': 'Wells Fargo', 'aliases': []})
                    evidence.append({'section_id': sid, 'quote': LATER_QUOTE,
                                     'initiative': 'Fargo', 'type': 'ADOPTION',
                                     'metric_name': 'Autonomous customer interactions',
                                     'metric_value': 'nearly 600 million', 'metric_period': '2025'})
            return {'initiatives': items, 'evidence': evidence}
    return Fake()


class CrossDocumentTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / 'test.sqlite3'
        self.upload_root = Path(tmp.name) / 'uploads'

    def run_job(self, files):
        job_id = submit_job(files, db=self.db, upload_root=self.upload_root)
        outcome = process_job(job_id, db=self.db, extractor_factory=fake_extractor)
        self.assertEqual(outcome['status'], 'PRELIMINARY')
        return job_id

    def test_publication_date_article_dateline_not_browser_capture(self):
        self.assertEqual(str(publication_date(b'', '.pdf',
                         '2026/11/1 printed header ' + EARLIER.decode())), '2022-10-24')
        self.assertIsNone(publication_date(b'', '.pdf',
                          '2026/11/1 printed header; 2025 Annual Report'))

    def test_same_upload_discovers_dated_press_release_and_later_usage(self):
        job = self.run_job([('2022_fargo.txt', EARLIER), ('2025_annual.txt', LATER)])
        batch, audit, diag = result(job, self.db)
        self.assertEqual(len(batch.documents), 2)
        self.assertEqual(len(batch.evidence), 2)
        self.assertEqual(str(batch.documents[0].publication_date), '2022-10-24')
        self.assertIsNone(batch.documents[1].publication_date)
        candidates = historical_candidates(job, self.db)
        self.assertEqual(len(candidates), 1)
        candidate = candidates[0]
        self.assertEqual(candidate['earlier_job'], job)
        self.assertEqual(candidate['later_job'], job)
        self.assertEqual(candidate['earlier_type'], 'COMMITMENT')
        self.assertEqual(candidate['later_type'], 'ADOPTION')
        self.assertEqual(candidate['temporal_basis'], 'YEAR_LEVEL')
        self.assertIn('2025', candidate['later_date'])
        self.assertEqual(candidate['status'], 'CANDIDATE_NEEDS_REVIEW')
        self.assertIn('not proof', candidate['limitation'])

    def test_separate_uploads_discover_same_relation(self):
        older = self.run_job([('2022_fargo.txt', EARLIER)])
        later = self.run_job([('2025_annual.txt', LATER)])
        candidates = historical_candidates(later, self.db)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]['earlier_job'], older)
        self.assertEqual(candidates[0]['later_job'], later)

    def test_legacy_batch_without_saved_date_can_recover_article_dateline(self):
        older = self.run_job([('2022_fargo.txt', EARLIER)])
        later = self.run_job([('2025_annual.txt', LATER)])
        # Simulate old analysis metadata missing an official numeric dateline.
        from jobs import connect
        import json
        with connect(self.db) as con:
            row = con.execute('SELECT batch_json FROM app_batches WHERE job_id=?', (older,)).fetchone()
            payload = json.loads(row['batch_json'])
            payload['documents'][0]['publication_date'] = None
            for item in payload['evidence']:
                item['publication_date'] = None
            con.execute('UPDATE app_batches SET batch_json=? WHERE job_id=?',
                        (json.dumps(payload), older))
        candidates = historical_candidates(later, self.db)
        self.assertEqual(len(candidates), 1)
        self.assertIn('2022-10-24', candidates[0]['earlier_date'])

    def test_company_legal_suffix_variant_matches_with_same_product(self):
        import json
        from jobs import connect
        older = self.run_job([('2022_fargo.txt', EARLIER)])
        later = self.run_job([('2025_annual.txt', LATER)])
        with connect(self.db) as con:
            row = con.execute('SELECT batch_json FROM app_batches WHERE job_id=?', (older,)).fetchone()
            payload = json.loads(row['batch_json'])
            payload['initiatives'][0]['bank_name'] = 'Wells Fargo & Company'
            con.execute('UPDATE app_batches SET batch_json=? WHERE job_id=?',
                        (json.dumps(payload), older))
        matches = historical_candidates(later, self.db)
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]['earlier_job'], older)

    def test_do_not_equate_related_but_distinct_bank_brands(self):
        from jobs import _bank_identity
        self.assertEqual(_bank_identity('Wells Fargo & Company'), _bank_identity('Wells Fargo'))
        self.assertNotEqual(_bank_identity('Wells Fargo Advisors'), _bank_identity('Wells Fargo'))
        self.assertNotEqual(_bank_identity('Wells Fargo Bank'), _bank_identity('Wells Fargo'))

    def test_same_bank_does_not_mean_same_initiative(self):
        unrelated = LATER.replace(b'Fargo AI Virtual Assistant', b'Atlas AI Assistant').replace(
            b'Our virtual assistant Fargo,', b'Our virtual assistant Atlas,')
        job = self.run_job([('2022_fargo.txt', EARLIER), ('2025_report.txt', unrelated)])
        self.assertEqual(historical_candidates(job, self.db), [])


# --- FV-A3.3 scoped cross-document matching ---
class ScopedMatchingTests(unittest.TestCase):
    PROMISE='Atlas Assist will roll out across Hong Kong, India, Singapore, and the U.K.'
    FULL='Atlas Assist is live in the U.S., Hong Kong, India, Singapore, the U.K., Canada and Brazil.'
    PART='Atlas Assist is live in Hong Kong, India, and Canada.'
    OTHER='Atlas Assist is live in Canada, Brazil, and Australia.'

    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.db=Path(t.name)/'scope.db';initialize(self.db)

    def insert(self,b,job,status='PRELIMINARY'):
        with connect(self.db) as c:
            c.execute('INSERT INTO app_jobs (job_id,created_at,updated_at,status,files_json,model,max_calls) VALUES (?,?,?,?,?,?,?)',(job,'2025-01-01T00:00:00+00:00','1',status,'[]','fake',1))
            c.execute('INSERT INTO app_batches VALUES (?,?,?,?,?,?)',(job,b.batch_id,b.model_dump_json(),'{}','{}','1'))

    def report(self):return read_report(self.db,CUTOFF)

    def test_full_and_partial_targets_are_not_timeliness(self):
        from identity import assess_scope
        a=assess_scope(self.PROMISE,self.FULL,PRODUCT,'DEPLOYMENT')
        self.assertEqual(a['strength'],'DIRECT_SCOPE');self.assertEqual(len(a['covered_targets']),4);self.assertFalse(a['unconfirmed_targets'])
        b=assess_scope(self.PROMISE,self.PART,PRODUCT,'DEPLOYMENT')
        self.assertEqual(b['strength'],'PARTIAL_SCOPE');self.assertEqual(len(b['unconfirmed_targets']),2)
        self.assertIn('timing',a['basis'])

    def test_market_scope_requires_overlap_not_generic_adoption(self):
        self.insert(make_batch([self.PROMISE]),'a');self.insert(later_batch(self.OTHER,'DEPLOYMENT'),'b')
        self.insert(later_batch(file='usage',suffix='3'),'c');r=self.report()
        self.assertEqual(r['counts']['candidate_links'],0)
        self.assertEqual(r['rows'][0]['outcome_signal'],'SEARCH_INCOMPLETE')

    def test_context_supported_market_followup_is_a_candidate(self):
        from models import CONTEXT_POLICY_VERSION
        a=make_batch(['It will roll out across Hong Kong, India, Singapore, and the U.K.'],source='Nimble Trust announced Atlas Assist.\nIt will roll out across Hong Kong, India, Singapore, and the U.K.')
        a.evidence[0].pipeline_version=CONTEXT_POLICY_VERSION
        b=later_batch(self.FULL.replace('Atlas Assist','It'),'DEPLOYMENT')
        b.source_sections[0].text='Nimble Trust described Atlas Assist.\n'+b.evidence[0].verbatim_quote
        b.evidence[0].pipeline_version=CONTEXT_POLICY_VERSION
        self.insert(a,'a');self.insert(b,'b');r=self.report()
        self.assertEqual(r['counts']['candidate_links'],1)
        link=r['rows'][0]['links'][0];self.assertEqual(link['scope_assessment']['strength'],'DIRECT_SCOPE')
        self.assertEqual(link['review_status'],'PENDING');self.assertFalse(r['rows'][0]['formal_research_approved'])

    def test_ambiguous_legacy_context_stays_discovery(self):
        self.insert(make_batch([self.PROMISE]),'a');b=later_batch(self.FULL,'DEPLOYMENT');b.evidence[0].product_attribution_status=AttributionStatus.AMBIGUOUS
        self.insert(b,'b');r=self.report();self.assertEqual(r['counts']['candidate_links'],0)
        leads=read_discovery(self.db,r['rows'],CUTOFF);self.assertTrue(any(l['scope_assessment']['strength']=='DIRECT_SCOPE' for l in next(iter(leads.values()))))

    def test_parent_and_alias_are_not_equivalent(self):
        from identity import product_relationship
        a=Initiative(initiative_id='p',bank_name='Nimble Trust',canonical_name='Atlas')
        b=Initiative(initiative_id='c',bank_name='Nimble Trust',canonical_name='Atlas Chat',aliases=['Atlas'],parent_initiative_id='p')
        self.assertEqual(product_relationship(a,b,parent_b='Atlas'),'PARENT_CHILD_CANDIDATE')
        c=Initiative(initiative_id='x',bank_name='Nimble Trust',canonical_name='Atlas Search',aliases=['Atlas'])
        self.assertNotEqual(product_relationship(b,c),'SAME_PRODUCT')
        c.bank_name='Another Bank';self.assertEqual(product_relationship(b,c),'DIFFERENT_ISSUER')

    def test_family_leads_do_not_inherit_scope(self):
        self.insert(make_batch(['Atlas Assist will launch in the coming months.']),'a')
        b=later_batch('Atlas Assist Chat handled 600 million customer interactions in 2025.',product='Atlas Assist Chat')
        self.insert(b,'b');r=self.report();self.assertEqual(r['counts']['candidate_links'],0)
        leads=read_discovery(self.db,r['rows'],CUTOFF);xs=next(iter(leads.values()))
        self.assertTrue(any(l['identity_relation']=='NAME_FAMILY_UNVERIFIED' and l['scope_assessment']['strength']=='CONTEXTUAL' for l in xs))

    def test_unknown_original_publication_not_inferred_from_promised_year(self):
        a=make_batch(['Atlas Assist will launch in 2023.'],published=None);self.insert(a,'a');self.insert(later_batch(),'b')
        self.assertEqual(self.report()['counts']['candidate_links'],0)

    def test_later_old_observation_period_and_forecast_do_not_match(self):
        self.insert(make_batch([LAUNCH]),'a')
        b=later_batch();b.evidence[0].metric_period='2023';self.insert(b,'b')
        c=later_batch('Atlas Assist is expected to handle 600 million customer interactions in 2025.',file='forecast',suffix='3');self.insert(c,'c')
        self.assertEqual(self.report()['counts']['candidate_links'],0)
        self.assertEqual(historical_candidates('c',self.db),[])

    def test_explicit_old_launch_is_not_new_observation_date(self):
        from tracking import _observation_after
        b=later_batch('Launched in 2023, Atlas Assist now handles 600 million customer interactions.')
        b.evidence[0].metric_period=None
        self.assertTrue(_observation_after(b.evidence[0],date(2024,1,15)))
        b.evidence[0].metric_period='2023';self.assertFalse(_observation_after(b.evidence[0],date(2024,1,15)))

    def test_duplicate_disclosures_preserve_both_sources(self):
        self.insert(make_batch([LAUNCH]),'a')
        self.insert(later_batch(),'b');self.insert(later_batch(file='second source',suffix='3'),'c');r=self.report()
        self.assertEqual(r['counts']['candidate_links'],1)
        self.assertEqual(len(r['rows'][0]['links'][0]['pairs']),2)
        ls=next(iter(read_discovery(self.db,r['rows'],CUTOFF).values()))
        self.assertEqual(len(ls),1);self.assertEqual(len({o['file_sha256'] for o in ls[0]['source_occurrences']}),2)

    def test_relative_metrics_and_distinct_population_do_not_merge(self):
        from tracking import _disclosure_key
        a=later_batch('Atlas Assist now handles 600 million interactions.');b=copy.deepcopy(a)
        b.documents[0].publication_date=date(2025,12,31)
        self.assertNotEqual(_disclosure_key(a.evidence[0],a.documents[0],''),_disclosure_key(b.evidence[0],b.documents[0],''))
        b=copy.deepcopy(a);b.evidence[0].metric_population='different users'
        self.assertNotEqual(_disclosure_key(a.evidence[0],a.documents[0],''),_disclosure_key(b.evidence[0],b.documents[0],''))

    def test_negated_and_future_rollout_are_not_scope_aligned(self):
        from identity import assess_scope
        for q in [self.FULL.replace('is live','is not live'),self.FULL.replace('is live','will be live')]:
            self.assertNotIn(assess_scope(self.PROMISE,q,PRODUCT,'DEPLOYMENT')['strength'],{'DIRECT_SCOPE','PARTIAL_SCOPE'})

    def test_real_citidirect_scope_and_trace(self):
        from integrity import discovery_traceability
        r=read_report(DEFAULT_DB);leads=read_discovery(DEFAULT_DB,r['rows'],r['as_of'])
        row=next((x for x in r['rows'] if 'CitiDirect' in (x.get('initiative') or '') and 'pilot it' in x['statement']),None)
        # Source-specific regression is valid for the supplied baseline or a
        # subsequent corpus retaining that commitment; no fixed global counts.
        if row is None:
            self.assertTrue(discovery_traceability(ROOT,DEFAULT_DB,leads)['passed']);return
        xs=leads.get(row['commitment_id'],[])
        matching=[l for l in xs if '2.3 million' in l['quote'] and l['scope_assessment']['strength']=='DIRECT_SCOPE']
        # Fresh re-extraction may move it into the stricter matching layer.
        matching.extend(p for l in row['links'] for p in l['pairs'] if '2.3 million' in p['later_anchor']['original_quote'] and p.get('scope_assessment',{}).get('strength')=='DIRECT_SCOPE')
        self.assertTrue(matching)
        self.assertTrue(discovery_traceability(ROOT,DEFAULT_DB,leads)['passed'])

    def test_scope_aligned_raw_passage_blocks_unresolved_no_signal(self):
        self.insert(make_batch([self.PROMISE]),'a')
        b=later_batch('Atlas Assist offers account management.', 'CAPABILITY')
        b.source_sections[0].text+='\n'+self.FULL
        self.insert(b,'b');r=self.report();row=r['rows'][0]
        self.assertEqual(row['candidate_count'],0)
        self.assertTrue(any(c['reason']=='SCOPE_ALIGNED_DISCOVERY_NEEDS_REVIEW' and c['quote']==self.FULL for c in row['screening']['unresolved_source_or_time_cues']))
        self.assertEqual(row['outcome_signal'],'SEARCH_INCOMPLETE')

    def test_geographic_overlap_does_not_prove_feature_or_audience(self):
        from identity import assess_scope
        for a in ('Atlas Assist will roll out Spanish language support across Hong Kong, India, Singapore, and the U.K.',
                  'Atlas Assist will roll out for retail customers across Hong Kong, India, Singapore, and the U.K.'):
            s=assess_scope(a,self.FULL,PRODUCT,'DEPLOYMENT')
            self.assertEqual(s['strength'],'PARTIAL_SCOPE');self.assertFalse(s['strict_scope_eligible'])
        self.insert(make_batch(['Atlas Assist will roll out for retail customers across Hong Kong, India, Singapore, and the U.K.']),'a')
        self.insert(later_batch(self.FULL,'DEPLOYMENT'),'b');self.assertEqual(self.report()['counts']['candidate_links'],0)

class FocusedCoverageTests(unittest.TestCase):
    def test_exploratory_followup_prevents_completed_search_claim(self):
        # Reuse existing fixture setup without inheriting the entire test suite.
        case=TrackerTests('test_incomplete_parser_prevents_coverage');case.setUp();self.addCleanup(case.doCleanups)
        case.early([LANG]);late=later_batch();late.documents[0].analysis_scope='FOCUSED_EXPLORATORY';case.insert(late,'j2')
        cid=case.confirm(LANG);s=case.snapshot()
        with self.assertRaisesRegex(ValueError,'Incomplete/blocked'):
            validate_plan(s,case.plan(s,[case.coverage(s,cid)]))

    def test_focused_origin_research_block_and_full_duplicate_recovery(self):
        from analytics import eligibility
        case=TrackerTests('test_incomplete_parser_prevents_coverage');case.setUp();self.addCleanup(case.doCleanups)
        b=make_batch([LANG],product=PRODUCT);b.documents[0].analysis_scope='FOCUSED_EXPLORATORY';case.insert(b,'j1');case.confirm(LANG)
        r=read_report(case.db,CUTOFF)['rows'][0];self.assertIn('FOCUSED_ANALYSIS_NOT_VALIDATED',eligibility(r,CUTOFF))
        b2=make_batch([LANG],product=PRODUCT,suffix='2');case.insert(b2,'j2');case.confirm(LANG)
        r=read_report(case.db,CUTOFF)['rows'][0];self.assertNotIn('FOCUSED_ANALYSIS_NOT_VALIDATED',eligibility(r,CUTOFF))
        self.assertEqual(len(r['source_anchors']),2)
