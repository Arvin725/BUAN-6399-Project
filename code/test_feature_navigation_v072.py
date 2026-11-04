"""Regression: source-grounded product descriptions and distinct commitment titles.

Every headline must be supported by the quoted wording; no paid LLM/API calls.
"""
from __future__ import annotations

import ast
import tempfile
import unittest
from pathlib import Path

from app_service import process_job, result, submit_job
from commitment_presenter import (
    build_commitment_cards, group_commitments_by_initiative,
    feature_title, initiative_description,
)
from executive_insights import build_executive_insights
from test_ui_runtime_v05 import FakeStreamlit, ui_functions
from test_commitment_presenter import make_fake

SOURCES = [
    'Fargo, a new virtual assistant set to roll out to customers in the coming months, will leverage Google Cloud’s artificial intelligence (AI) to provide a more personalized banking experience.',
    'At launch, Fargo will provide customers with a simple, intuitive means of servicing their accounts. From turning on/off debit cards and checking credit limits, to searching for specific transactions by date, amount, or type, users will be able to ask Fargo instead of hunting for the answer on their own.',
    'If Fargo cannot address an inquiry, it will seamlessly connect customers to a live agent.',
    'Next year, Fargo will offer Spanish language capabilities.',
    'It will also take a more proactive role in guiding customers toward financial wellness by leveraging predictive analytics to enable meaningful conversations.',
]

class FeatureNavigationTests(unittest.TestCase):
    def test_distinct_feature_labels_for_public_disclosure(self):
        titles = [feature_title(quote) for quote in SOURCES]
        self.assertEqual([t for t, _ in titles], [
            '計畫向客戶推出虛擬助理',
            '規劃提供簽帳金融卡管理、信用額度查詢、交易查詢',
            '無法處理詢問時轉接真人客服',
            '計畫新增西班牙語服務',
            '計畫運用預測分析協助財務健康管理',
        ])
        self.assertTrue(all(origin == 'SOURCE_PATTERN' for _, origin in titles))

    def test_product_type_is_source_grounded(self):
        label, is_explicit = initiative_description('Fargo', SOURCES)
        self.assertTrue(is_explicit)
        self.assertIn('虛擬助理', label)
        label, is_explicit = initiative_description('Fargo', [
            'Wells Fargo customers use digital services.'])
        self.assertFalse(is_explicit)
        self.assertIn('待確認', label)

    def test_no_invented_titles_when_source_is_ambiguous(self):
        title, origin = feature_title('Fargo will add useful features for customers in the future.')
        self.assertEqual(origin, 'SOURCE_EXCERPT')
        self.assertIn('Fargo will add', title)
        self.assertNotIn('西班牙', title)
        self.assertNotIn('客服', title)

    def test_ai_summary_prioritized_only_when_specific(self):
        title, origin = feature_title(SOURCES[3], '計畫擴充西班牙語功能')
        self.assertEqual(title, '計畫擴充西班牙語功能')
        self.assertEqual(origin, 'AI_DISPLAY_SUMMARY')
        title, origin = feature_title(SOURCES[3], '文件提出 Fargo 的未來行動；細節請查核來源')
        self.assertEqual(title, '計畫新增西班牙語服務')
        self.assertEqual(origin, 'SOURCE_PATTERN')

    def test_group_has_product_description_and_feature_title(self):
        with tempfile.TemporaryDirectory() as folder:
            db=Path(folder)/'data.sqlite3'
            files=Path(folder)/'files'
            promise='Wells Fargo announced that Fargo, a new virtual assistant, is set to roll out to customers in the coming months.'
            job=submit_job([('news.txt',('News Details. 10/24/2022 | Share '+promise).encode())],db=db,upload_root=files)
            process_job(job,db=db,extractor_factory=make_fake)
            batch,audit,_=result(job,db)
            cards=build_commitment_cards(batch,audit)
            groups=group_commitments_by_initiative(cards)
            self.assertEqual(len(groups),1)
            self.assertEqual(groups[0]['initiative'],'Fargo')
            self.assertIn('虛擬助理',groups[0]['description'])
            self.assertIn('虛擬助理',groups[0]['commitments'][0]['feature_title'])
            brief=build_executive_insights(batch,audit,[])
            self.assertEqual(brief['initiatives'],1)
            self.assertIn('虛擬助理',brief['items'][0]['description'])

    def test_actual_streamlit_detail_path_with_navigation_titles(self):
        with tempfile.TemporaryDirectory() as folder:
            db=Path(folder)/'data.sqlite3'
            files=Path(folder)/'files'
            promise='Wells Fargo announced that Fargo, a new virtual assistant, is set to roll out to customers in the coming months.'
            job=submit_job([('news.txt',('News Details. 10/24/2022 | Share '+promise).encode())],db=db,upload_root=files)
            process_job(job,db=db,extractor_factory=make_fake)
            batch,audit,_=result(job,db)
            card=build_commitment_cards(batch,audit)[0]
            fake=FakeStreamlit()
            fake.session_state['selected_group_test'] = f"{card['bank']}:{card['initiative_id']}"
            ctx=ui_functions(fake)
            ctx['render_findings'](batch,audit,
                {s.section_id:s for s in batch.source_sections},
                {d.document_id:d for d in batch.documents},
                {i.initiative_id:i for i in batch.initiatives},'test',[])
            messages=' '.join(str(args[0]) for _,args,_ in fake.calls if args)
            self.assertIn('已公開的功能承諾',messages)
            self.assertIn('虛擬助理',messages)
            self.assertIn('承諾詳情',messages)

if __name__ == '__main__':
    unittest.main()
