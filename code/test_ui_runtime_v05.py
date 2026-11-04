"""Exercise the *actual* Streamlit rendering functions without paid API calls.

This extracts the functions from the real UI file and supplies fake widget
objects. It deliberately executes the expanded details path that v0.4 missed.
"""
from __future__ import annotations

import ast
import html
import tempfile
import unittest
from pathlib import Path

from app_service import process_job, result, submit_job
from commitment_presenter import (
    audit_level, build_commitment_cards, build_other_progress, coding_labels,
    executive_promise, related_historical_links, render_summary,
    scope_classification, short_source, group_commitments_by_initiative,
)
from test_commitment_presenter import make_fake, PROMISE, PROGRESS


class Widget:
    def __init__(self, st=None):
        self.st = st

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def __getattr__(self, name):
        return getattr(self.st, name)


class FakeStreamlit:
    def __init__(self):
        self.session_state = {}
        self.calls = []

    def __getattr__(self, name):
        if name in ('columns',):
            return lambda specs, **_: [Widget(self) for _ in range(
                len(specs) if isinstance(specs, (tuple, list)) else specs)]
        if name in ('container', 'expander'):
            return lambda *args, **kwargs: Widget(self)
        if name == 'selectbox':
            return lambda label, options, **kwargs: list(options)[0]
        if name == 'button':
            return lambda *args, **kwargs: False
        if name == 'rerun':
            return lambda: (_ for _ in ()).throw(AssertionError('Unexpected rerun'))
        if name in ('write', 'markdown', 'caption', 'subheader', 'divider', 'info',
                    'warning', 'success', 'error', 'metric', 'link_button'):
            def log(*args, **kwargs):
                self.calls.append((name, args, kwargs))
            return log
        raise AttributeError(name)


def ui_functions(fake):
    source = (Path(__file__).resolve().parents[1] / 'demo' / 'research_workbench.py').read_text('utf-8')
    parsed = ast.parse(source)
    needed = {'show_commitment_details', 'render_findings', 'quality_label'}
    subset = ast.Module(body=[node for node in parsed.body
                               if isinstance(node, ast.FunctionDef) and node.name in needed],
                        type_ignores=[])
    ctx = {
        'st': fake, 'esc': html.escape,
        'coding_labels': coding_labels,
        'related_historical_links': related_historical_links,
        'build_commitment_cards': build_commitment_cards,
        'build_other_progress': build_other_progress,
        'group_commitments_by_initiative': group_commitments_by_initiative,
        'TYPE_LABEL': {'ADOPTION': '採用與使用'},
        'render_summary': render_summary,
        'short_source': short_source,
        'source_excerpt': lambda *args: None,
    }
    exec(compile(subset, '<real Streamlit UI functions>', 'exec'), ctx)
    return ctx


class ExecutiveRuntimeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / 'test.sqlite3'
        self.root = Path(tmp.name) / 'uploads'

    def make_batch(self):
        job = submit_job([
            ('Fargo_2022.txt', ('News Details. 10/24/2022 | Share ' + PROMISE).encode()),
            ('Report_2025.txt', ('2025 Annual Report. ' + PROGRESS).encode()),
        ], db=self.db, upload_root=self.root)
        self.assertEqual(process_job(job, db=self.db, extractor_factory=make_fake)['status'], 'PRELIMINARY')
        batch, audit, _ = result(job, self.db)
        return batch, audit

    def test_open_real_commitment_details_with_six_coding_fields(self):
        batch, audit = self.make_batch()
        cards = build_commitment_cards(batch, audit)
        self.assertEqual(len(cards), 1)
        fake = FakeStreamlit()
        ctx = ui_functions(fake)
        docs = {x.document_id: x for x in batch.documents}
        sections = {x.section_id: x for x in batch.source_sections}
        ctx['show_commitment_details'](cards[0], sections, docs, [])
        output = '\n'.join(str(args[0]) for _, args, _ in fake.calls if args)
        self.assertIn('目標具體性', output)
        self.assertIn('績效追蹤', output)
        self.assertIn('後續進度', output)

    def test_actual_render_findings_expanded_card_no_crash(self):
        batch, audit = self.make_batch()
        card = build_commitment_cards(batch, audit)[0]
        fake = FakeStreamlit()
        fake.session_state['selected_group_sample'] = f"{card['bank']}:{card['initiative_id']}"
        ctx = ui_functions(fake)
        docs = {x.document_id: x for x in batch.documents}
        sections = {x.section_id: x for x in batch.source_sections}
        initi = {x.initiative_id: x for x in batch.initiatives}
        ctx['render_findings'](batch, audit, sections, docs, initi, 'sample', [])
        output = '\n'.join(str(args[0]) for _, args, _ in fake.calls if args)
        self.assertIn('承諾詳情', output)
        self.assertIn('Fargo', output)

    def test_same_initiative_presents_one_group_but_keeps_distinct_promises(self):
        from copy import deepcopy
        batch, audit = self.make_batch()
        original = build_commitment_cards(batch, audit)[0]
        other = deepcopy(original)
        other['id'] = 'different_evidence'
        other['evidence'].evidence_id = 'different_evidence'
        other['evidence'].verbatim_quote = 'Fargo will introduce personalized financial insights at launch.'
        same = deepcopy(original)
        same['id'] = 'same_quote_evidence'
        same['evidence'].evidence_id = 'same_quote_evidence'
        groups = group_commitments_by_initiative([original, other, same])
        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0]['commitments']), 2)
        self.assertEqual(groups[0]['duplicates_hidden'], 1)

    def test_digital_scope_is_not_auto_labeled_ai(self):
        self.assertEqual(scope_classification('Blockchain payments', 'We will pilot blockchain payments.')[1],
                         'DIGITAL')
        self.assertEqual(scope_classification('Fargo', 'New virtual assistant, Fargo, powered by AI.')[1], 'AI')
        self.assertEqual(scope_classification('Custom banking solution', 'A future business product.')[1],
                         'UNDETERMINED')

    def test_old_unsummarized_records_do_not_claim_ai_summary(self):
        batch, audit = self.make_batch()
        card = build_commitment_cards(batch, audit)[0]
        card['ai_summary'] = False
        card['summary'] = card['evidence'].verbatim_quote
        displayed, is_ai = executive_promise(card)
        self.assertFalse(is_ai)
        self.assertIn('Fargo', displayed)
        self.assertNotEqual(displayed, card['evidence'].verbatim_quote)


if __name__ == '__main__':
    unittest.main()
