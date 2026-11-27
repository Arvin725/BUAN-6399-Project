"""Offline regression tests for evaluation contracts."""
from __future__ import annotations


# --- M2C Quality ---
import copy
import tempfile
import unittest
from pathlib import Path
import pymupdf
from jobs import submit_job, process_job
from extraction import prepare
from sources import diagnose_pdf
from evaluation import META, CODE, sha, build_scope, verify_scope, empty_review, draft_adjudication, validate_adjudication, validate_review, score_evidence, prediction_rows, evaluate_gold, compare_reports, metrics, maximum_pairs, score_tracking, prepare_packet
from test_jobs import make_llm
from integrity import source_traceability
from tracking import read_report

Q='Northstar Bank plans to launch Atlas AI Assistant in 2024.'
L='Northstar Bank confirms that Atlas AI Assistant has launched.'


def sample_pdf(kind):
    with pymupdf.open() as d:
        p=d.new_page();p.insert_text((72,72),'Visible original text.')
        p=d.new_page()
        if kind=='drawing':p.draw_rect(pymupdf.Rect(20,20,60,60),color=(0,0,0))
        if kind=='image':
            pix=pymupdf.Pixmap(pymupdf.csRGB,pymupdf.IRect(0,0,20,20),False);pix.clear_with(0)
            p.insert_image(pymupdf.Rect(10,10,30,30),pixmap=pix)
        return d.tobytes()


class PDFCoverageTests(unittest.TestCase):
    def test_blank_page_not_partial(self):
        raw=sample_pdf('blank');d=diagnose_pdf(raw);self.assertEqual(d['blank_visible_pages'],[2]);self.assertEqual(d['text_coverage_status'],'COMPLETE')
        p=prepare([('a.pdf',raw)]);self.assertEqual(p.documents[0].parser_status.value,'COMPLETE');self.assertEqual(len(p.sections),1)
    def test_drawn_page_not_blank(self):
        d=diagnose_pdf(sample_pdf('drawing'));self.assertEqual(d['unresolved_pages'],[2]);self.assertEqual(d['text_coverage_status'],'PARTIAL')
    def test_image_page_not_blank(self):
        d=diagnose_pdf(sample_pdf('image'));self.assertEqual(d['pages'][1]['status'],'IMAGE_WITHOUT_TEXT');self.assertEqual(d['text_coverage_status'],'PARTIAL')
    def test_all_blank_not_complete(self):
        with pymupdf.open() as pdf:pdf.new_page();raw=pdf.tobytes()
        self.assertEqual(diagnose_pdf(raw)['text_coverage_status'],'FAILED')
    def test_suspect_encoding_is_unresolved_even_with_nonempty_text(self):
        from sources import classify_page, summarize
        normal=classify_page(None,'Ordinary English and 中文\n\t2025')
        for bad in ('CBG8AG<4?\x01 47I8EF8','Text \ufffd remaining','Text \x7f remaining'):
            with self.subTest(bad=repr(bad)):
                flagged=classify_page(None,bad)
                self.assertEqual(flagged['status'],'TEXT_ENCODING_SUSPECT')
                result=summarize([{'page':1,**normal},{'page':2,**flagged}])
                self.assertEqual(result['unresolved_pages'],[2])
                self.assertEqual(result['text_coverage_status'],'PARTIAL')

    def test_real_encoded_source_pages_are_flagged_without_discarding_native_text(self):
        from sources import _r2_pdf_blocks, classify_page
        root=Path(__file__).resolve().parents[1]
        for year,numbers in ((2022,(98,137,193)),(2023,(158,))):
            report=root/'data'/'Bank_of_America'/f'Bank_of_America_{year}_Annual_Report.pdf'
            if not report.is_file():self.skipTest('Original annual report unavailable')
            h=sha(report.read_bytes())
            with pymupdf.open(report) as pdf:
                for n in numbers:
                    with self.subTest(year=year,page=n):
                        blocks,native,_=_r2_pdf_blocks(pdf[n-1],h,n)
                        self.assertTrue(native.strip() and blocks)
                        self.assertEqual(classify_page(pdf[n-1],native)['status'],'TEXT_ENCODING_SUSPECT')

    def test_registered_font_recovery_uses_original_identity_and_distinct_anchors(self):
        from sources import r2_parse, _r2_pdf_blocks, _SUSPECT_PDF_TEXT
        from extraction import r2_anchor
        from hashlib import sha256
        root=Path(__file__).resolve().parents[1]
        for year,number,expected in ((2022,98,20),(2023,158,17)):
            report=root/'data'/'Bank_of_America'/f'Bank_of_America_{year}_Annual_Report.pdf'
            if not report.is_file():self.skipTest('Original annual report unavailable')
            raw=report.read_bytes(); h=sha256(raw).hexdigest(); parsed=r2_parse(report.name,raw)
            self.assertEqual(parsed.file_sha256,h)
            self.assertEqual(len([p for p in parsed.pages if p['status']=='TEXT_ENCODING_SUSPECT']),expected)
            page=parsed.pages[number-1];self.assertEqual(page['text_recovery'],'FONT_MAP_DERIVED')
            self.assertNotEqual(page['original_native_sha256'],page['recovered_native_sha256'])
            self.assertTrue(all(p['native_nonspace_chars']==p['block_nonspace_chars'] for p in parsed.pages))
            with pymupdf.open(stream=raw,filetype='pdf') as pdf:
                before,_,_=_r2_pdf_blocks(pdf[number-1],h,number)
                clean,_,_=_r2_pdf_blocks(pdf[0],h,1)
            after=[b for b in parsed.blocks if b.page==number]
            self.assertTrue(after and not any(_SUSPECT_PDF_TEXT.search(b.text) for b in after))
            self.assertTrue(all('recovered text' in b.locator for b in after))
            self.assertFalse({b.block_id for b in before}&{b.block_id for b in after})
            self.assertEqual(clean,[b for b in parsed.blocks if b.page==1])
            anchor=r2_anchor(parsed,after[0],0,len(after[0].text))
            self.assertTrue(anchor.verify(raw,after[0].text,after[0].block_id,after[0].locator))
            self.assertEqual(report.read_bytes(),raw)

    def test_recovery_never_applies_to_unregistered_pdf_or_mismatched_font(self):
        from sources import _pdf_recovered_text, pdf_recovery_registry, DocumentAIError
        from hashlib import sha256
        from unittest.mock import patch
        raw=sample_pdf('blank');h=sha256(raw).hexdigest()
        self.assertEqual(_pdf_recovered_text(raw,h),(raw,{},None))
        root=Path(__file__).resolve().parents[1]
        report=root/'data/Bank_of_America/Bank_of_America_2022_Annual_Report.pdf'
        if not report.is_file():self.skipTest('Original annual report unavailable')
        raw=report.read_bytes();h=sha256(raw).hexdigest();policy=copy.deepcopy(pdf_recovery_registry())
        policy['sources'][h]['fonts'][0]['font_sha256']='0'*64
        with patch('sources.pdf_recovery_registry',return_value=policy):
            with self.assertRaisesRegex(DocumentAIError,'font identity'):_pdf_recovered_text(raw,h)

    def test_real_annual_report_when_available(self):
        data=Path(__file__).resolve().parents[1]/'data'/'Wells_Fargo'
        # Page expectations are specific to this original, not any annual report.
        report=data/'Wells_Fargo_2025_Annual_Report.pdf'
        if not report.is_file():self.skipTest('Wells Fargo 2025 annual report unavailable')
        diag=diagnose_pdf(report.read_bytes())
        self.assertEqual(diag['file_sha256'],'e6d20cbcb280b77f4628ee400b3c9e8c9eb818fb0ed8ce5ddefe3f5bf659aad6')
        self.assertEqual(diag['total_pages'],200)
        self.assertEqual(diag['blank_visible_pages'],[2,199])
        self.assertEqual(diag['text_coverage_status'],'COMPLETE')


class GoldTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory();cls.addClassCleanup(cls.temp.cleanup);cls.root=Path(cls.temp.name);cls.db=cls.root/'research.sqlite3'
        data=cls.root/'data'/'Northstar';data.mkdir(parents=True)
        for name,txt in [('2023.txt','November 5, 2023\n'+Q),('2025.txt','November 6, 2025\n'+L)]:
            raw=txt.encode();(data/name).write_bytes(raw);j=submit_job([(name,raw)],db=cls.db,upload_root=cls.root/'uploads');process_job(j,db=cls.db,extractor_factory=make_llm)
        cls.scope,cls.text=build_scope(cls.root,cls.db,as_of='2025-12-31');cls.pred,_=prediction_rows(cls.db,cls.scope,cls.text)
    def review(self,who):
        r=empty_review(self.scope);r['reviewer_id']=who;r['independent_source_review']=True
        for d in r['documents']:
            d['all_text_reviewed']=True;d['notes']='Synthetic test complete text review.'
            p=self.pred[d['document_sha256']]['predictions'][0]
            # Expected facts are explicitly authored, not taken from production outputs.
            early=Q in self.text[p['section_id']];d['labels']=[{'section_id':p['section_id'],'quote':Q if early else L,'bank':'Northstar Bank','initiative':'Atlas AI Assistant','bank_aliases':[],'initiative_aliases':[],'evidence_type':'COMMITMENT' if early else 'DEPLOYMENT','metadata':{k:None for k in META},'coding':{'specificity':1,'success_metric':0,'timeframe':2,'rollout':'UNCLEAR','governance':0,'tracking':0} if early else None,'notes':'Synthetic source-backed fact.'}]
        return r
    def signed(self,a,b):
        g=draft_adjudication(self.scope,self.text,a,b);g['adjudicated']=True;g['final']['reviewer_id']='synthetic adjudicator';g['final']['independent_source_review']=True
        for d in g['final']['documents']:d['all_text_reviewed']=True;d['notes']='Synthetic adjudication.'
        return g
    def test_blank_template_cannot_be_gold(self):
        with self.assertRaises(ValueError):validate_review(empty_review(self.scope),self.scope,self.text)
    def test_same_reviewer_rejected(self):
        a=self.review('A');b=self.review('a')
        with self.assertRaisesRegex(ValueError,'distinct'):draft_adjudication(self.scope,self.text,a,b)
    def test_unadjudicated_draft_rejected(self):
        a,b=self.review('A'),self.review('B');g=draft_adjudication(self.scope,self.text,a,b)
        with self.assertRaisesRegex(ValueError,'not confirmed'):validate_adjudication(self.scope,self.text,a,b,g)
    def test_fake_anchor_rejected(self):
        a=self.review('A');a['documents'][0]['labels'][0]['quote']='Fabricated sentence about the bank.'
        with self.assertRaisesRegex(ValueError,'not found'):validate_review(a,self.scope,self.text)
    def test_tampered_review_rejected(self):
        a,b=self.review('A'),self.review('B');g=self.signed(a,b);b['documents'][0]['notes']='Changed after adjudication'
        with self.assertRaisesRegex(ValueError,'review_hashes'):validate_adjudication(self.scope,self.text,a,b,g)
    def test_disagreement_needs_resolution(self):
        a,b=self.review('A'),self.review('B');b['documents'][0]['labels']=[];g=self.signed(a,b)
        with self.assertRaisesRegex(ValueError,'rationale'):validate_adjudication(self.scope,self.text,a,b,g)
        g['resolution_notes'][g['disagreement_keys'][0]]='Third reviewer resolved this synthetic dispute.';validate_adjudication(self.scope,self.text,a,b,g)
    def test_gold_end_to_end_read_only(self):
        a,b=self.review('A'),self.review('B');g=self.signed(a,b);before=self.db.read_bytes()
        r=evaluate_gold(self.root,self.db,self.scope,a,b,g);self.assertEqual(r['evidence_metrics'],metrics(2,0,0));self.assertEqual(before,self.db.read_bytes());self.assertEqual(r['tracking']['status'],'NOT_REVIEWED')
    def test_one_to_one_duplicates_not_free_credit(self):
        a=self.review('A');d=a['documents'][0];p=self.pred[d['document_sha256']]['predictions'][0];r=score_evidence(d['labels'],[p,p]);self.assertEqual(r['metrics'],metrics(1,1,0))
    def test_wrong_type_or_bank_or_source_not_tp(self):
        d=self.review('A')['documents'][0];p=self.pred[d['document_sha256']]['predictions'][0]
        for change in [{'evidence_type':'CONTEXT'},{'bank':'Wrong Bank'},{'eligible':False},{'section_id':'wrong'}]:
            r=score_evidence(d['labels'],[{**p,**change}]);self.assertEqual(r['metrics'],metrics(0,1,1))
    def test_missing_outputs_not_false_negative(self):
        j=list(self.pred.values())[0]['job_id']
        with self.assertRaisesRegex(ValueError,'no completed'):prediction_rows(self.db,self.scope,self.text,[j])
    def test_non_null_metric_and_coding_wrong_count(self):
        d=next(d for d in self.review('A')['documents'] if d['labels'][0]['evidence_type']=='COMMITMENT');p=copy.deepcopy(self.pred[d['document_sha256']]['predictions'][0]);g=d['labels'][0];p['coding']['specificity']=0;g['metadata']['metric_value']='100';r=score_evidence([g],[p]);self.assertEqual(r['metrics']['tp'],1);self.assertEqual(r['coding_conditional_on_matched_evidence']['specificity']['accuracy'],0);self.assertEqual(r['metadata_conditional_on_matched_evidence']['metric_value']['non_null_accuracy'],0)
    def test_tracking_metrics_conditioned_on_fixed_registry(self):
        r=read_report(self.db,'2025-12-31');self.assertEqual(len(r['rows']),1);row=r['rows'][0];link=row['links'][0];a=link['pairs'][0]['later_anchor'];final={'tracking_reviewed':True,'tracking':[{'commitment_id':row['commitment_id'],'outcome_signal':'FOUND','links':[{'document_sha256':a['document']['file_sha256'],'section_id':a['section_id'],'quote':a['original_quote'],'relation_type':link['relation_type']}]}]};s=score_tracking(final,self.scope,r);self.assertEqual(s['link_metrics'],metrics(1,0,0));self.assertEqual(s['outcome_status_accuracy'],1)
        changed=copy.deepcopy(r);changed['as_of']='2025-12-30'
        with self.assertRaisesRegex(ValueError,'changed'):score_tracking(final,self.scope,changed)
    def test_traceability_detects_altered_quote(self):
        r=read_report(self.db,'2025-12-31');self.assertTrue(source_traceability(self.root,self.db,r)['passed']);r['rows'][0]['source_anchors'][0]['selected_quote']='not in source';self.assertFalse(source_traceability(self.root,self.db,r)['passed'])
    def test_compare_different_gold_rejected(self):
        a,b=self.review('A'),self.review('B');g=self.signed(a,b);r=evaluate_gold(self.root,self.db,self.scope,a,b,g);self.assertEqual(compare_reports(r,r)['evidence_metric_deltas']['f1'],0)
        with self.assertRaisesRegex(ValueError,'gold_sha256'):compare_reports(r,{**r,'gold_sha256':'different'})
    def test_no_fuzzy_credit_and_empty_denominators(self):
        self.assertIsNone(metrics(0,0,0)['f1']);self.assertEqual(maximum_pairs([1,2],[3,4],lambda a,b: (a,b) in {(1,3),(1,4),(2,3)}),[(0,1),(1,0)])


# --- Research Eval V02 ---
import json
import sqlite3
import sys
import tempfile
from contextlib import closing
import unittest
from pathlib import Path

from evaluation import reference_path, read_cases, verify_source_anchors, evaluate, load_batches_from_db, _matched_source, _check_cases
from models import ResearchBatch, Document, Initiative, SourceSection, Evidence, EvidenceType, ParserStatus

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "data" / "annotations" / "research_evaluation_cases.json"
SOURCE_ROOT = ROOT / "data"


class EvaluationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = read_cases(CASES)
        cls.by_id = {c["case_id"]: c for c in cls.catalog["cases"]}

    def make_batch(self, case_id="WF22_SPANISH", kind="COMMITMENT", product="Fargo", metric=None):
        c = self.by_id[case_id]
        quote = c["quote_anchor"]
        document = Document(document_id="doc1",file_sha256=c["document_sha256"],
                            filename="fixture.pdf",file_type=".pdf",parser_status=ParserStatus.COMPLETE)
        section = SourceSection(document_id="doc1", section_id="sec1",
                                source_locator=f"page {c['page']}",text="Context. " + quote + " Context.")
        initiative = Initiative(initiative_id="i1",canonical_name=product,bank_name="Wells Fargo")
        evidence = Evidence(evidence_id="e1",document_id="doc1",section_id="sec1",source_locator=section.source_locator,
                            initiative_id="i1",verbatim_quote=quote,evidence_type=EvidenceType(kind),
                            metric_name="usage" if metric else None,metric_value=metric)
        return ResearchBatch(batch_id="test",documents=[document],initiatives=[initiative],
                             source_sections=[section],evidence=[evidence])

    def test_seed_is_checked_but_not_approved_gold(self):
        self.assertFalse(self.catalog["exhaustive_annotation"])
        self.assertTrue(all(c["annotation_status"]=="SOURCE_CHECKED_PILOT" for c in self.catalog["cases"]))

    def test_reference_documents_and_pages_verify_when_present(self):
        if reference_path(SOURCE_ROOT, self.catalog["documents"][0]["relative_path"]) is None:
            self.skipTest("Bundled real PDFs absent in patch-only installation")
        self.assertTrue(verify_source_anchors(self.catalog,SOURCE_ROOT)["passed"])

    def test_missing_source_file_is_not_silent_success(self):
        with tempfile.TemporaryDirectory() as temp:
            report = verify_source_anchors(self.catalog,Path(temp))
            self.assertFalse(report["passed"])
            self.assertGreater(len(report["failures"]),0)

    def test_detects_verified_source_anchor_and_type(self):
        outcome = evaluate(self.catalog,[self.make_batch()])
        entry=next(x for x in outcome["case_results"] if x["case_id"]=="WF22_SPANISH")
        self.assertEqual(entry["result"],"MATCHED")
        self.assertIsNone(outcome["precision"])
        self.assertIsNone(outcome["recall"])

    def test_mismatched_evidence_type(self):
        outcome=evaluate(self.catalog,[self.make_batch(kind="CAPABILITY")])
        entry=next(x for x in outcome["case_results"] if x["case_id"]=="WF22_SPANISH")
        self.assertEqual(entry["result"],"WRONG_EVIDENCE_TYPE")

    def test_wrong_initiative_is_explicit(self):
        outcome=evaluate(self.catalog,[self.make_batch(product="Fargo Banking")])
        entry=next(x for x in outcome["case_results"] if x["case_id"]=="WF22_SPANISH")
        self.assertEqual(entry["result"],"WRONG_OR_MISSING_INITIATIVE")

    def test_nonattempted_documents_not_counted_as_missed(self):
        outcome=evaluate(self.catalog,[self.make_batch()])
        entry=next(x for x in outcome["case_results"] if x["case_id"]=="WF25_USAGE")
        self.assertEqual(entry["result"],"NOT_ATTEMPTED")

    def test_negative_attribution_checks(self):
        outcome=evaluate(self.catalog,[self.make_batch("WF25_ZELLE_NOT_FARGO",kind="ADOPTION",product="Fargo")])
        entry=next(x for x in outcome["case_results"] if x["case_id"]=="WF25_ZELLE_NOT_FARGO")
        self.assertEqual(entry["result"],"FORBIDDEN_ATTRIBUTION")
        self.assertEqual(outcome["forbidden_attribution_violations"],1)

    def test_rejects_invalid_reference_without_mutating_it(self):
        cases=json.loads(json.dumps(self.catalog))
        cases["cases"][0]["annotation_status"]="APPROVED_BY_MODEL"
        with self.assertRaises(ValueError):_check_cases(cases)
        self.assertEqual(self.catalog["cases"][0]["annotation_status"],"SOURCE_CHECKED_PILOT")

    def test_source_variant_is_not_called_verbatim(self):
        old = "Client use of CashPro Chat has increased announcement twenty one percent 21% year-over-year,"
        new = "Client use of CashPro Chat has increased 21% year-over-year"
        self.assertEqual(_matched_source(new,old),"SOURCE_VARIANT_OR_PARTIAL_QUOTE")
        self.assertIsNone(_matched_source("Client use of CashPro Chat has increased 22% year-over-year",old))
        self.assertIsNone(_matched_source("Fargo launched new banking product",old))

    def test_negative_count_not_diluted_by_absent_documents(self):
        outcome=evaluate(self.catalog,[self.make_batch("WF25_ZELLE_NOT_FARGO",kind="ADOPTION",product="Zelle")])
        self.assertEqual(outcome["forbidden_attribution_cases_checked"],1)
        self.assertEqual(outcome["forbidden_attribution_violations"],0)

    def test_duplicate_records_from_multiple_snapshots_do_not_inflate(self):
        b=self.make_batch()
        r=evaluate(self.catalog,[b,b])
        self.assertEqual(r["unique_model_records"],1)
        self.assertEqual(r["targeted_required_cases"],4)

    def test_sqlite_snapshot_read_only_and_revisions(self):
        base=self.make_batch()
        newer=self.make_batch(kind="CAPABILITY")
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"check.sqlite3"
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TABLE app_batches (job_id TEXT PRIMARY KEY, batch_json TEXT NOT NULL)")
                db.execute("CREATE TABLE app_batch_revisions (job_id TEXT,revision INTEGER,batch_json TEXT)")
                db.execute("INSERT INTO app_batches VALUES (?,?)",("job1",base.model_dump_json()))
                db.execute("INSERT INTO app_batch_revisions VALUES (?,?,?)",("job1",2,newer.model_dump_json()))
            before=path.read_bytes()
            batches=load_batches_from_db(path)
            self.assertEqual(len(batches),1)
            self.assertEqual(batches[0].evidence[0].evidence_type,EvidenceType.CAPABILITY)
            self.assertEqual(before,path.read_bytes())

    def test_no_completed_app_batches_in_legacy_sqlite(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"old.sqlite3"
            with closing(sqlite3.connect(path)) as db, db:db.execute("CREATE TABLE claims (id INTEGER)")
            self.assertEqual(load_batches_from_db(path),[])

    def test_metric_token_is_not_substring_of_another_number(self):
        from evaluation import _metric_token_present
        self.assertFalse(_metric_token_present("600", {"metric_value":"1600", "metric_unit":"interactions"}))
        self.assertTrue(_metric_token_present("600", {"metric_value":"nearly 600", "metric_unit":"million interactions"}))

    def test_gold_approval_needs_two_independent_reviewers(self):
        cases=json.loads(json.dumps(self.catalog))
        cases["cases"][0]["annotation_status"]="ADJUDICATED"
        with self.assertRaisesRegex(ValueError,"second review"):_check_cases(cases)

    def test_exhaustive_cannot_be_declared_from_selected_pilot(self):
        cases=json.loads(json.dumps(self.catalog))
        cases["exhaustive_annotation"]=True
        with self.assertRaisesRegex(ValueError,"FULL_IN_SCOPE"):_check_cases(cases)

    def test_compare_does_not_mislabel_absent_documents_as_regression(self):
        from evaluation import compare_evaluations
        base=evaluate(self.catalog,[self.make_batch()])
        changed=evaluate(self.catalog,[self.make_batch(kind="CAPABILITY")])
        result=compare_evaluations(self.catalog,base,changed)
        verdict={r["case_id"]:r for r in result["case_changes"]}
        self.assertEqual(verdict["WF22_SPANISH"]["change"],"REGRESSED")
        self.assertEqual(verdict["WF25_USAGE"]["change"],"NOT_COMPARABLE")


# --- FV-A5.1: distinguish benign blank/cover pages from missing information ---
class PageCoverageUpgradeTests(unittest.TestCase):
    def pdf_with_cover(self, kind):
        with pymupdf.open() as doc:
            p=doc.new_page(width=100,height=100)
            if kind=='solid':p.draw_rect(p.rect, color=None, fill=(.2,.4,.7))
            if kind=='drawing':p.draw_rect(pymupdf.Rect(10,10,40,40), color=(0,0,0))
            if kind=='image':
                pix=pymupdf.Pixmap(pymupdf.csRGB,pymupdf.IRect(0,0,20,20),False);pix.clear_with(0)
                p.insert_image(pymupdf.Rect(10,10,60,60),pixmap=pix)
            p=doc.new_page();p.insert_text((50,50),'Public report text.')
            return doc.tobytes()

    def test_solid_decorative_cover_normal_skip_and_text_locator_unchanged(self):
        raw=self.pdf_with_cover('solid')
        p=prepare([('cover.pdf',raw)]);d=p.pdf_diagnostics[p.documents[0].document_id]
        self.assertEqual(d['decorative_pages'],[1]);self.assertEqual(d['unresolved_pages'],[])
        self.assertEqual(p.documents[0].parser_status.value,'COMPLETE')
        self.assertEqual(p.documents[0].coverage_pages,[2]);self.assertEqual(p.sections[0].source_locator,'第 2 頁')

    def test_nonuniform_image_cover_needs_explicit_inspection_and_confirmation(self):
        from extraction import confirm_decorative_pages, ResearchError
        raw=self.pdf_with_cover('image');p=prepare([('cover.pdf',raw)])
        h=p.documents[0].file_sha256;d=p.pdf_diagnostics[p.documents[0].document_id]
        self.assertEqual(d['unresolved_pages'],[1]);self.assertEqual(p.documents[0].parser_status.value,'PARTIAL')
        before=[s.model_dump() for s in p.sections]
        confirm_decorative_pages(p,{h:[1]})
        self.assertEqual(d['decorative_pages'],[1]);self.assertEqual(d['unresolved_pages'],[])
        self.assertEqual(p.documents[0].parser_status.value,'COMPLETE')
        self.assertEqual(before,[s.model_dump() for s in p.sections])
        with self.assertRaises(ResearchError):confirm_decorative_pages(p,{h:[2]})
        with self.assertRaises(ResearchError):confirm_decorative_pages(p,{'0'*64:[1]})
        self.assertEqual(prepare([('cover.pdf',raw)],decorative_pages={h:[1]}).documents[0].parser_status.value,'COMPLETE')

    def test_interior_chart_cannot_be_marked_decorative_cover(self):
        from extraction import confirm_decorative_pages, ResearchError
        with pymupdf.open() as doc:
            p=doc.new_page();p.insert_text((50,50),'First text.')
            p=doc.new_page();p.draw_rect(pymupdf.Rect(10,10,50,50),color=(0,0,0))
            p=doc.new_page();p.insert_text((50,50),'Last text.')
            raw=doc.tobytes()
        p=prepare([('chart.pdf',raw)]);h=p.documents[0].file_sha256
        self.assertEqual(p.pdf_diagnostics[p.documents[0].document_id]['unresolved_pages'],[2])
        with self.assertRaisesRegex(ResearchError,'Only first/last'):
            confirm_decorative_pages(p,{h:[2]})

    def test_failed_diagnostic_cannot_be_suppressed(self):
        from unittest.mock import patch
        from extraction import confirm_decorative_pages, ResearchError
        raw=self.pdf_with_cover('drawing')
        with patch('sources.classify_page',side_effect=[{'status':'DIAGNOSTIC_FAILED','reason':'RuntimeError'},{'status':'TEXT_EXTRACTED','reason':'Text'}]):
            p=prepare([('cover.pdf',raw)])
        with self.assertRaisesRegex(ResearchError,'diagnostic failures'):
            confirm_decorative_pages(p,{p.documents[0].file_sha256:[1]})

    def test_real_page_parse_error_names_filename_and_page(self):
        from unittest.mock import patch
        from extraction import ResearchError
        raw=self.pdf_with_cover('solid')
        with patch.object(pymupdf.Page,'get_text',side_effect=RuntimeError('simulated broken page')):
            with self.assertRaisesRegex(ResearchError,'broken.pdf.*第 1 頁.*RuntimeError'):
                prepare([('broken.pdf',raw)])

    def test_confirmation_persisted_and_repair_inputs_preserve_metadata(self):
        from jobs import submit_job, process_job, make_session_plan, result, _load_original_inputs
        raw=self.pdf_with_cover('image');p=prepare([('cover.pdf',raw)])
        h=p.documents[0].file_sha256;covers={h:[1]}
        prepared=prepare([('cover.pdf',raw)],decorative_pages=covers)
        plan=make_session_plan(prepared,covers)
        class Fake:
            def extract(self,payload):return {'initiatives':[],'evidence':[]}
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);db=root/'test.db';jid=submit_job([('cover.pdf',raw)],session=True,max_calls=1,expected_plan_hash=plan['plan_sha256'],decorative_pages=covers,db=db,upload_root=root/'uploads')
            process_job(jid,db=db,extractor_factory=lambda _:Fake())
            b,audit,diag=result(jid,db);self.assertEqual(b.documents[0].parser_status.value,'COMPLETE')
            self.assertFalse(diag['coverage_warning']);self.assertEqual(diag['analysis_plan']['decorative_pages'],covers)
            self.assertFalse(any(f['code']=='INCOMPLETE_PARSING' for f in audit['findings']))
            _,reloaded,_=_load_original_inputs(jid,db)
            self.assertEqual(reloaded.documents[0].parser_status.value,'COMPLETE')

    def test_oversized_pdf_using_original_annual_report_pages(self):
        from extraction import MAX_INPUT_CHARS, partition_work_units
        source=Path(__file__).resolve().parents[1]/'data'/'Wells_Fargo'/'Wells_Fargo_2025_Annual_Report.pdf'
        original=source.read_bytes()
        original_prepared=prepare([(source.name,original)])
        with pymupdf.open(stream=original,filetype='pdf') as src, pymupdf.open() as dst:
            dst.insert_pdf(src);dst.insert_pdf(src);raw=dst.tobytes()
        doubled=prepare([('synthetic_double_report.pdf',raw)])
        self.assertGreater(sum(len(s.text) for s in doubled.sections),MAX_INPUT_CHARS)
        self.assertEqual(len(doubled.sections),2*len(original_prepared.sections))
        self.assertEqual([s.text for s in doubled.sections],[s.text for s in original_prepared.sections]*2)
        self.assertEqual(doubled.pdf_diagnostics[doubled.documents[0].document_id]['blank_visible_pages'],[2,199,202,399])
        self.assertEqual(doubled.documents[0].parser_status.value,'COMPLETE')
        self.assertGreater(len(partition_work_units(doubled.call_groups)),1)
        self.assertEqual(source.read_bytes(),original)


class R1GoldGateTests(unittest.TestCase):
    def results(self):
        from evaluation import R1_GOLD_POLICY
        p=R1_GOLD_POLICY
        return dict(count_results={k:{'tp':30,'fp':0,'fn':0} for k in p['count_metrics']},accuracy_results={k:{'correct':30,'total':30} for k in p['accuracy_metrics']},critical_errors={k:0 for k in p['critical_errors']},held_out=True,independent_adjudication=True,complete_source_review=True,frozen_comparison=True)
    def gate(self,d):
        from evaluation import r1_gold_gate
        return r1_gold_gate(**d)
    def test_r1_gold_pass_synthetic(self):self.assertEqual(self.gate(self.results())['status'],'PASS')
    def test_r1_gold_insufficient_rare_stratum(self):
        d=self.results();d['count_results']['negative_value']={'tp':1,'fp':0,'fn':0};self.assertEqual(self.gate(d)['status'],'INSUFFICIENT')
    def test_r1_gold_recall_failure(self):
        d=self.results();d['count_results']['commitment_extraction']={'tp':15,'fp':0,'fn':15};self.assertEqual(self.gate(d)['status'],'FAIL')
    def test_r1_gold_critical_error(self):
        d=self.results();d['critical_errors']['fabricated_source']=1;self.assertEqual(self.gate(d)['status'],'FAIL')
    def test_r1_gold_missing_review(self):
        d=self.results();d['held_out']=False;self.assertEqual(self.gate(d)['status'],'INSUFFICIENT')
    def test_r1_gold_missing_metric(self):
        d=self.results();del d['accuracy_results']['summary_zh'];self.assertEqual(self.gate(d)['status'],'INSUFFICIENT')
    def test_r1_gold_no_predictions_fails(self):
        d=self.results();d['count_results']['commitment_extraction']={'tp':0,'fp':0,'fn':30};self.assertEqual(self.gate(d)['status'],'FAIL')
