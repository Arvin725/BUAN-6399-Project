"""Offline, source-grounded research overview regression tests (no API charges)."""
import ast
import tempfile
import unittest
from pathlib import Path

from app_service import historical_candidates, process_job, result, submit_job
from executive_insights import build_executive_insights, brief_sentence
from test_commitment_presenter import PROMISE, PROGRESS, make_fake


class ExecutiveInsightsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / 'test.sqlite3'
        self.root = Path(tmp.name) / 'files'

    def analyze(self, files):
        j = submit_job(files, db=self.db, upload_root=self.root)
        self.assertEqual(process_job(j, db=self.db, extractor_factory=make_fake)['status'], 'PRELIMINARY')
        batch, audit, _ = result(j, self.db)
        return j, batch, audit

    def test_same_upload_commitment_followup_evidence_is_grouped(self):
        job, batch, audit = self.analyze([
            ('press.txt', ('News Details 10/24/2022 | Share ' + PROMISE).encode()),
            ('report.txt', ('2025 Annual Report ' + PROGRESS).encode()),
        ])
        insight = build_executive_insights(batch, audit, historical_candidates(job, self.db))
        self.assertEqual(insight['initiatives'], 1)
        self.assertEqual(insight['commitments'], 1)
        self.assertEqual(insight['progress'], 1)
        self.assertEqual(insight['links'], 1)
        self.assertEqual(insight['items'][0]['scope'], 'AI')
        self.assertEqual(insight['items'][0]['progress'][0]['metric_value'], 'nearly 600 million')
        self.assertIn('尚未經研究人員核准', brief_sentence(insight))

    def test_later_report_without_original_promise_still_shows_usage(self):
        job, batch, audit = self.analyze([('report.txt', ('2025 Annual Report ' + PROGRESS).encode())])
        insight = build_executive_insights(batch, audit, historical_candidates(job, self.db))
        self.assertEqual(insight['commitments'], 0)
        self.assertEqual(insight['progress'], 1)
        self.assertEqual(insight['links'], 0)
        self.assertFalse(insight['items'][0]['has_commitment'])

    def test_unrelated_bank_metrics_do_not_automatically_become_ai_outcomes(self):
        job, batch, audit = self.analyze([
            ('press.txt', ('News Details 10/24/2022 | Share ' + PROMISE +
                           ' Mobile active customers grew to 32.8 million.').encode()),
        ])
        insight = build_executive_insights(batch, audit, [])
        self.assertEqual(insight['commitments'], 1)
        self.assertEqual(insight['progress'], 0)
        self.assertEqual(insight['links'], 0)

    def test_bank_wide_kpi_cannot_be_attributed_to_fargo_by_paragraph_context(self):
        _, batch, audit = self.analyze([('report.txt', ('2025 Annual Report ' + PROGRESS).encode())])
        evidence = batch.evidence[0]
        # Even when an upstream attribution rule incorrectly reports SUPPORTED,
        # a metric with no explicit named product in the quote is not a headline.
        evidence.verbatim_quote = 'Mobile active customers grew to 32.8 million in 2025.'
        evidence.metric_value = '32.8 million'
        evidence.metric_name = 'Mobile active customers'
        insight = build_executive_insights(batch, {'blocked_ids': []}, [])
        self.assertEqual(insight['progress'], 0)
        self.assertEqual(insight['unverified_evidence'], 1)

    def test_blocked_evidence_cannot_become_a_headline(self):
        _, batch, audit = self.analyze([('news.txt', ('News Details 10/24/2022 | Share ' + PROMISE).encode())])
        self.assertEqual(len(batch.evidence), 1)
        modified = {**audit, 'blocked_ids': [batch.evidence[0].evidence_id]}
        insight = build_executive_insights(batch, modified, [])
        self.assertEqual(insight['initiatives'], 0)
        self.assertEqual(insight['unverified_evidence'], 1)
        self.assertIn('尚未取得來源', brief_sentence(insight))

    def test_actual_show_result_switches_tabs_without_runtime_error(self):
        from test_ui_runtime_v05 import FakeStreamlit, Widget
        import executive_insights
        from commitment_presenter import build_commitment_cards, build_other_progress
        source = (Path(__file__).resolve().parents[1] / 'demo' / 'research_workbench.py').read_text('utf-8')
        tree = ast.parse(source)
        functions = {'show_result', 'render_executive_insights'}
        subset = ast.Module(body=[n for n in tree.body if isinstance(n, ast.FunctionDef)
                                  and n.name in functions], type_ignores=[])
        fake = FakeStreamlit()
        fake.tabs = lambda names: [Widget(fake) for _ in names]
        fake.download_button = lambda *args, **kwargs: False
        fake.bar_chart = lambda *args, **kwargs: None
        job, batch, audit = self.analyze([
            ('press.txt', ('News Details 10/24/2022 | Share ' + PROMISE).encode()),
            ('report.txt', ('2025 Annual Report ' + PROGRESS).encode()),
        ])
        ctx = {
            'st': fake,
            'result': lambda jid: (batch, audit, {'pipeline_version': 'test'}),
            'attach_display_summaries': lambda *args: 0,
            'historical_candidates': lambda jid: historical_candidates(job, self.db),
            'build_commitment_cards': build_commitment_cards,
            'build_other_progress': build_other_progress,
            'build_executive_insights': executive_insights.build_executive_insights,
            'brief_sentence': executive_insights.brief_sentence,
            'short_source': lambda text, limit=160: text[:limit],
            'render_findings': lambda *args: fake.calls.append(('tab', ('commitments',), {})),
            'evidence_view': lambda *args: fake.calls.append(('tab', ('evidence',), {})),
            'coding_view': lambda *args: fake.calls.append(('tab', ('coding',), {})),
            'history_view': lambda *args: fake.calls.append(('tab', ('history',), {})),
            'export_report': lambda *args: '# Preliminary',
            'job_info': lambda jid: {'model': 'fake', 'completed_chunks': 2, 'total_chunks': 2},
            'quality_label': lambda value: value,
            'render_targeted_repair': lambda *args: fake.calls.append(('tab', ('repair-panel',), {})),
            'display_document_date': lambda doc, sections: str(doc.publication_date or '待確認'),
        }
        exec(compile(subset, 'real-ui', 'exec'), ctx)
        ctx['show_result'](job)
        logs = ' '.join(str(args[0]) for _, args, _ in fake.calls if args)
        self.assertIn('研究總覽', ' '.join(Path(__file__).resolve().parents[1].joinpath('demo/research_workbench.py').read_text('utf-8').splitlines()))
        self.assertIn('研究重點', logs)
        self.assertIn('commitments', logs)
        self.assertIn('history', logs)

    def test_actual_ui_function_runs_without_streamlit_server(self):
        from test_ui_runtime_v05 import FakeStreamlit
        import executive_insights
        source = (Path(__file__).resolve().parents[1] / 'demo' / 'research_workbench.py').read_text('utf-8')
        tree = ast.parse(source)
        subset = ast.Module(body=[n for n in tree.body if isinstance(n, ast.FunctionDef)
                                  and n.name == 'render_executive_insights'], type_ignores=[])
        fake = FakeStreamlit()
        fake.calls = []
        # UI only uses the wrapper functions and no network or background actions.
        ctx = {'st': fake, 'build_executive_insights': executive_insights.build_executive_insights,
               'brief_sentence': executive_insights.brief_sentence,
               'short_source': lambda value, limit=160: value[:limit]}
        compile(subset, 'workbench/ui', 'exec')
        exec(compile(subset, 'workbench/ui', 'exec'), ctx)
        job, batch, audit = self.analyze([
            ('press.txt', ('News Details 10/24/2022 | Share ' + PROMISE).encode()),
            ('report.txt', ('2025 Annual Report ' + PROGRESS).encode()),
        ])
        ctx['render_executive_insights'](batch, audit, historical_candidates(job, self.db))
        output = ' '.join(str(args[0]) for _, args, _ in fake.calls if args)
        self.assertIn('研究重點', output)
        self.assertIn('Fargo', output)
        self.assertIn('nearly 600 million', output)


if __name__ == '__main__':
    unittest.main()
