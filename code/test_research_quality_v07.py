"""Offline recall-screening regression tests. No LLM calls, no file writes."""
import unittest
import tempfile
from pathlib import Path

from research_quality import screen_extraction_gaps
from app_service import submit_job, process_job, result
from research_pipeline import build_batch, prepare
from research_schema import (ResearchBatch, Initiative, Evidence, EvidenceType,
                             AttributionStatus, SupportStatus)


class RecallScreenTests(unittest.TestCase):
    def make_batch(self, content: str, *quotes: str):
        prepared = prepare([("new_bank.txt", content.encode("utf-8"))])
        identity = Initiative(initiative_id="fargo", canonical_name="Fargo", bank_name="Wells Fargo")
        evidences = [Evidence(evidence_id=f"e{i}", document_id=prepared.documents[0].document_id,
                              section_id=prepared.sections[0].section_id,
                              source_locator="section", initiative_id="fargo",
                              verbatim_quote=q, evidence_type=EvidenceType.ADOPTION,
                              source_support_status=SupportStatus.EXACT,
                              product_attribution_status=AttributionStatus.SUPPORTED)
                     for i, q in enumerate(quotes)]
        return ResearchBatch(batch_id="test", documents=prepared.documents,
                             initiatives=[identity], source_sections=prepared.sections,
                             evidence=evidences, links=[], coding=[])

    def test_unknown_bankwide_metric_is_not_fargo_adoption(self):
        batch = self.make_batch("Wells Fargo grew to 38 million mobile users in 2025.")
        self.assertEqual(screen_extraction_gaps(batch)["potential_gaps"], [])

    def test_named_fargo_usage_is_flagged_if_not_extracted(self):
        sentence = "Our virtual assistant Fargo handled nearly 600 million autonomous customer interactions in 2025."
        batch = self.make_batch(sentence)
        cues = screen_extraction_gaps(batch)["potential_gaps"]
        self.assertEqual(len(cues), 1)
        self.assertEqual(cues[0]["initiative"], "Fargo")
        self.assertEqual(cues[0]["signal"], "QUANTIFIED_OUTCOME_CUE")

    def test_identical_extracted_quote_does_not_create_false_gap(self):
        sentence = "Our virtual assistant Fargo handled nearly 600 million autonomous customer interactions in 2025."
        batch = self.make_batch(sentence, sentence)
        self.assertEqual(screen_extraction_gaps(batch)["potential_gaps"], [])

    def test_generic_ai_signal_can_identify_unrecognized_potential_gap(self):
        p = prepare([("new_bank.txt", b"We have deployed AI tools to 190,000 employees to automate internal workflows.")])
        batch = ResearchBatch(batch_id="t", documents=p.documents, source_sections=p.sections)
        hints = screen_extraction_gaps(batch)["potential_gaps"]
        self.assertEqual(hints[0]["initiative"], None)
        self.assertEqual(hints[0]["signal"], "QUANTIFIED_OUTCOME_CUE")

    def test_pipeline_records_recall_screen_but_never_invents_evidence(self):
        text = "Our virtual assistant Fargo handled nearly 600 million autonomous customer interactions in 2025."
        p = prepare([("test.txt", text.encode("utf-8"))])
        batch, diag = build_batch(p, [{"initiatives": [], "evidence": []}], "test-double")
        self.assertEqual(batch.evidence, [])
        self.assertEqual(len(diag["recall_screen"]["potential_gaps"]), 1)
        self.assertEqual(diag["recall_screen"]["status"], "UNVERIFIED_RECALL_SCREEN")

    def test_completed_sqlite_job_keeps_original_evidence_and_persists_screen(self):
        text = "Our virtual assistant Fargo handled nearly 600 million autonomous customer interactions in 2025."
        class Extractor:
            calls = 0
            def extract(self, payload):
                self.calls += 1
                return {"initiatives": [], "evidence": []}
        agent = Extractor()
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            db = folder / "work.sqlite3"
            jid = submit_job([("unknown.txt", text.encode())], db=db, upload_root=folder / "raw")
            status = process_job(jid, db=db, extractor_factory=lambda _: agent)
            self.assertEqual(status["status"], "PRELIMINARY")
            batch, _audit, diagnostic = result(jid, db)
            self.assertEqual(batch.evidence, [])
            self.assertEqual(agent.calls, 1)  # Screening did not add an LLM request.
            self.assertEqual(diagnostic["recall_screen"]["shown"], 1)

    def test_real_wells_fargo_pdf_sources_have_unextracted_signals(self):
        # Use independently provided real PDFs when present. Test has no remote API.
        data_dir = Path(__file__).resolve().parents[1] / "data"
        annual = next(data_dir.rglob("Wells_Fargo_2025_Annual_Report*.pdf"), None) if data_dir.exists() else None
        news = next(data_dir.rglob("Wells Fargo Newsroom*.pdf"), None) if data_dir.exists() else None
        if annual is None or news is None:
            self.skipTest("optional original Wells Fargo PDF files not found in data/")
        p = prepare([(news.name, news.read_bytes()), (annual.name, annual.read_bytes())])
        self.assertEqual(len(p.documents), 2)
        self.assertGreater(len(p.call_groups), 30)
        batch = ResearchBatch(batch_id="real-pdf", documents=p.documents, source_sections=p.sections,
                              initiatives=[Initiative(initiative_id="fargo", canonical_name="Fargo", bank_name="Wells Fargo")])
        hints = screen_extraction_gaps(batch)["potential_gaps"]
        self.assertTrue(any(h["initiative"] == "Fargo" and
                            h["signal"] == "QUANTIFIED_OUTCOME_CUE" and
                            "600 million" in h["excerpt"] and
                            "第 8 頁" in h["source_locator"] for h in hints))
        self.assertTrue(any(h["initiative"] == "Fargo" and
                            h["signal"] == "FUTURE_COMMITMENT_CUE" and
                            "第 1 頁" in h["source_locator"] for h in hints))


if __name__ == "__main__":
    unittest.main()
