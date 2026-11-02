#!/usr/bin/env python3
"""Offline regressions for BUAN 6399 v4.1.

Run `uv run python code/test_regression.py` for synthetic tests, or append `--full`
to scan the local 10-document corpus and check known critical retrieval cases.
No API calls, credentials, database, or modifications to project output.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import fitz
import extract as e
import phase2 as p

RUN_FULL = "--full" in sys.argv
if RUN_FULL:
    sys.argv.remove("--full")


class RegressionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)

    def test_date_metadata_and_invalid_date(self):
        for date_text in ("October 15, 2024", "2024-10-15T08:00:00Z", "2024-10-15"):
            with self.subTest(date=date_text):
                self.assertEqual(e.document_date(Path('source.html'), [], date_text)[0],
                                 "2024-10-15")
        self.assertEqual(e.parse_date("2024-02-30T01:00:00Z"), "")
        script = b'<html><head><script>pageInfo:{publishDate:"2025-08-13"}</script></head><body><article><h1>CitiDirect Commercial Banking</h1><p>Client sessions reached 2.3 million with usage among clients in this platform.</p></article></body></html>'
        units, _, _, date = e.parse_html_bytes(script)
        self.assertEqual(date, "2025-08-13")
        self.assertTrue(any("2.3 million" in x[2] for x in units))

    def test_ambiguous_year_only_document_order(self):
        rows = [dict(bank='Wells_Fargo', initiative_id='WF_FARGO_ASSISTANT',
                     document='annual.pdf', publication_date='', document_year_guess='2025',
                     document_role_guess='unassigned'),
                dict(bank='Wells_Fargo', initiative_id='WF_FARGO_ASSISTANT',
                     document='press.pdf', publication_date='2025-03-10',
                     document_year_guess='2025', document_role_guess='unassigned')]
        e.assign_role_hints(rows)
        self.assertEqual([x['document_role_guess'] for x in rows],
                         ['unassigned', 'unassigned'])
        rows[0]['document_year_guess'] = '2022'
        e.assign_role_hints(rows)
        self.assertEqual([x['document_role_guess'] for x in rows],
                         ['baseline_guess', 'followup_guess'])

    def _one_evidence(self, excerpt="Transaction usage increased 57% last year for the CashPro Chat service."):
        row = {name: "" for name in e.EVIDENCE_COLUMNS}
        row.update(evidence_id='source_1', bank='Bank_of_America',
                   initiative_id='BAC_CASHPRO_CHAT', document='Bank_of_America/doc.html',
                   sha256='abc012345', evidence_excerpt=excerpt,
                   publication_date='2025-10-27', document_year_guess='2025',
                   review_status='PENDING_HUMAN_REVIEW',
                   review_flags='SECTION_ATTRIBUTION_UNVERIFIED',
                   section_heading='CashPro Chat')
        return row

    def _proposal(self, quote=None):
        return p.ExtractedClaims(claims=[p.ProposedClaim(
            evidence_id='source_1', claim_type='adoption',
            verbatim_quote=quote or self._one_evidence()['evidence_excerpt'],
            summary='Transaction usage increased.', goal='', kpi_name='usage growth',
            kpi_value='57%', kpi_status='observed', timeframe='',
            rollout='', governance='')])

    def test_flag_translation_and_backfill(self):
        ev = self._one_evidence()
        k = ev['bank'], ev['initiative_id'], ev['document']
        row = p.validate_claims(self._proposal(), k, [ev], 'mock')[0]
        self.assertIn('SECTION_ATTRIBUTION_UNVERIFIED', row['automatic_checks'])
        row['automatic_checks'] = 'QUOTE_PRESENT'
        row['review_status'] = 'APPROVED'
        row['human_edit_history'] = '[{"field":"summary"}]'
        self.assertEqual(p.backfill_section_checks([row]), 1)
        self.assertEqual(p.backfill_section_checks([row]), 0)
        self.assertEqual(row['review_status'], 'APPROVED')
        self.assertEqual(row['human_edit_history'], '[{"field":"summary"}]')
        ev['review_flags'] = 'SECTION_CONTEXT_UNVERIFIED'
        self.assertIn('SECTION_ATTRIBUTION_UNVERIFIED',
                      p.validate_claims(self._proposal(), k, [ev], 'mock')[0]['automatic_checks'])

    def test_cash_trade_scoping_and_ambiguity(self):
        token = 'CITI_TOKEN_SERVICES'
        row = {'section_heading': '', 'evidence_excerpt':
               'Citi Token Services for Cash enabled payments for these customers.'}
        self.assertEqual(p.evidence_product_scope(token, row, 'Payments improved for Citi customers'), 'cash')
        row['evidence_excerpt'] = 'Citi Token Services for Trade settled transactions for firms.'
        self.assertEqual(p.evidence_product_scope(token, row, 'Transactions settled for firms'), 'trade')
        row['evidence_excerpt'] = ('Citi Token Services for Cash and Citi Token Services for Trade ' 
                                   'are different services.')
        self.assertEqual(p.evidence_product_scope(token, row, 'different services'), '')
        row['section_heading'] = 'Citi Token Services for Cash'
        self.assertEqual(p.evidence_product_scope(token, row, 'Payment processing'), 'cash')

    def test_duplicate_claim_id_refusal(self):
        with self.assertRaises(SystemExit):
            p.require_unique_claim_ids([{'claim_id': 'id'}, {'claim_id': 'id'}])

    def _args(self, ev):
        ip, cp, mp = self.base/'evidence.csv', self.base/'claims.csv', self.base/'matches.csv'
        p.write_csv(ip, e.EVIDENCE_COLUMNS, [ev])
        return argparse.Namespace(input=ip, claims=cp, matches=mp, initiative='BAC_CASHPRO_CHAT',
                                  refresh=True, max_groups=1, max_chars=32000, model='mock')

    def _run_mock(self, args, proposal):
        with patch.object(p, 'client_from_env', return_value=object()), \
             patch.object(p, 'request_extraction', return_value=proposal):
            p.extract(args)

    def test_refresh_same_claim_id_different_quote(self):
        excerpt = 'Transaction usage increased 57% last year for the CashPro Chat service.'
        ev = self._one_evidence(excerpt)
        args = self._args(ev)
        key = ev['bank'], ev['initiative_id'], ev['document']
        item = p.validate_claims(self._proposal(excerpt), key, [ev], 'mock')[0]
        item['review_status'] = 'APPROVED'
        item['human_edit_history'] = '[{"field":"claim_type","old_value":"other"}]'
        p.write_csv(args.claims, p.CLAIM_COLUMNS, [item])
        matches_before = 'match_id,review_status\nexisting,APPROVED\n'
        args.matches.write_text(matches_before)
        # Different quotation but same evidence, claim_type, metric name/value and claim ID.
        self._run_mock(args, self._proposal('Transaction usage increased 57% last year'))
        self._run_mock(args, self._proposal('Transaction usage increased 57% last year'))
        rows = p.read_csv(args.claims)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['review_status'], 'APPROVED')
        self.assertIn('claim_type', rows[0]['human_edit_history'])
        self.assertEqual(args.matches.read_text(), matches_before)

    def test_refresh_replaces_empty_marker_and_is_idempotent(self):
        ev = self._one_evidence()
        args = self._args(ev)
        key = ev['bank'], ev['initiative_id'], ev['document']
        gid = p.group_id(key, [ev])
        p.write_csv(args.claims, p.CLAIM_COLUMNS, [{
            'group_id': gid, 'initiative_id': ev['initiative_id'],
            'extraction_status': 'NO_GROUNDED_CLAIM', 'review_status': 'NOT_APPLICABLE',
            'prompt_version': p.PROMPT_VERSION}])
        self._run_mock(args, self._proposal())
        rows = p.read_csv(args.claims)
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]['claim_id'])
        self._run_mock(args, self._proposal())
        self.assertEqual(len(p.read_csv(args.claims)), 1)
        self._run_mock(args, p.ExtractedClaims(claims=[]))
        self.assertEqual(len(p.read_csv(args.claims)), 1)

    def test_pdf_headings_and_cross_page_continuity(self):
        for switch_product in (False, True):
            with self.subTest(switch_product=switch_product):
                data = self.base/('data_switch' if switch_product else 'data_continuous')
                bank_dir = data/'Bank_of_America'
                bank_dir.mkdir(parents=True)
                pdf = bank_dir/'headings.pdf'
                doc = fitz.open()
                pg = doc.new_page()
                pg.insert_text((70, 90), 'CashPro Chat', fontname='hebo', fontsize=18)
                pg.insert_text((70, 120), 'This service offers support for banking clients.', fontsize=10)
                if switch_product:
                    pg.insert_text((70, 160), 'CashPro Search', fontname='hebo', fontsize=18)
                pg2 = doc.new_page()
                pg2.insert_text((70, 90), 'Client usage reached 120 thousand sessions this year.', fontsize=10)
                doc.save(pdf)
                doc.close()
                units, _, _ = e.read_pdf(pdf)
                self.assertTrue(any('CashPro Chat' in t and getattr(loc, 'is_heading', False)
                                    for _, loc, t in units))
                self.assertTrue(any('Client usage reached' in t for _, _, t in units))
                _, results = e.scan_document(pdf, data)
                later = [r for r in results if 'Client usage reached' in r['evidence_excerpt']
                         and r['initiative_id'] == 'BAC_CASHPRO_CHAT']
                self.assertEqual(bool(later), not switch_product,
                                 'Continuation must persist across pages, but stop at a new product heading')

    def test_full_original_corpus_optional(self):
        if not RUN_FULL:
            self.skipTest('Pass --full to scan all source documents')
        data = Path(__file__).resolve().parent.parent/'data'
        files = sorted(f for bank in data.iterdir() if bank.is_dir()
                       for f in bank.rglob('*') if f.is_file() and
                       f.suffix.lower() in {'.pdf','.html','.htm','.mhtml','.mht'})
        self.assertGreaterEqual(len(files), 10, 'Expected the 10 original documents in data/')
        inventory, candidates = [], []
        for file in files:
            record, evidence = e.scan_document(file, data)
            inventory.append(record)
            candidates.extend(evidence)
        self.assertTrue(all(x['extraction_status'] == 'ok' for x in inventory),
                        'At least one original source failed to parse')
        self.assertEqual(len({r['evidence_id'] for r in candidates}), len(candidates))
        checks = [
            ('BAC_CASHPRO_CHAT','2023',r'41%'),
            ('BAC_CASHPRO_CHAT','2023',r'16%'),
            ('BAC_CASHPRO_CHAT','2025',r'21%'),
            ('BAC_CASHPRO_CHAT','2025',r'70%'),
            ('BAC_CASHPRO_CHAT','2025',r'43%'),
            ('CITI_DIRECT_COMMERCIAL','2023',r'over two thirds'),
            ('CITI_DIRECT_COMMERCIAL','2023',r'Hong Kong.*India.*Singapore'),
            ('CITI_DIRECT_COMMERCIAL','2025',r'57%'),
            ('CITI_DIRECT_COMMERCIAL','2025',r'2.3 million'),
            ('CITI_DIRECT_COMMERCIAL','2025',r'data extraction'),
            ('CITI_DIRECT_COMMERCIAL','2025',r'10,000'),
            ('CITI_TOKEN_SERVICES','2023',r'cash management and trade finance'),
            ('CITI_TOKEN_SERVICES','2024',r'multimillion dollar'),
            ('USB_AVVANCE','2023',r'point of sale lending'),
            ('USB_AVVANCE','2025',r'API'),
            ('WF_FARGO_ASSISTANT','2022',r'Google Cloud'),
            ('WF_FARGO_ASSISTANT','2025',r'600 million'),
        ]
        for iid, year, pattern in checks:
            with self.subTest(initiative=iid, year=year, evidence=pattern):
                self.assertTrue(any(re.search(pattern, r['evidence_excerpt'], re.I)
                                    for r in candidates if r['initiative_id'] == iid
                                    and r['document_year_guess'] == year),
                                f'Missing source evidence {iid}/{year}/{pattern}')
        for iid, forbidden in [
            ('BAC_CASHPRO_CHAT', r'141%|105%|375%|18 million searches|2.4 million searches'),
            ('CITI_DIRECT_COMMERCIAL', r'Citi Integrator.*(?:seven weeks|under a day)'),
        ]:
            self.assertFalse(any(re.search(forbidden, r['evidence_excerpt'], re.I)
                                 for r in candidates if r['initiative_id'] == iid),
                             f'Cross-product contamination in {iid}')
        for key, group in p.group_rows(p.eligible_rows(candidates, '')):
            payload = p.build_input(key, group, 32000)
            self.assertEqual(len(json.loads(payload)['excerpts']),len(group))
        print(f'Full corpus: {len(inventory)} documents, {len(candidates)} evidence rows, '
              f'{len(checks)} critical retrievals verified')

    def test_existing_project_csv_preservation_optional(self):
        # This test is automatically skipped if no earlier CSV exists in output/.
        home = Path(__file__).resolve().parent.parent/'output'
        claims, matches = home/'ai_claims.csv', home/'ai_matches.csv'
        if not claims.is_file():
            self.skipTest('Existing user CSV not present; synthetic tests still cover preservation')
        original = p.read_csv(claims)
        p.require_unique_claim_ids(original)
        old = {r['claim_id']: (r.get('review_status'),r.get('human_edit_history'))
               for r in original if r.get('claim_id')}
        self.assertEqual(len(old), len([r for r in original if r.get('claim_id')]))
        if matches.is_file():
            self.assertTrue(all(m.get('match_id') for m in p.read_csv(matches)))


if __name__ == '__main__':
    unittest.main(verbosity=2)
