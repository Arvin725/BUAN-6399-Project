"""Milestone-1 regression: meaningful AI initiative scope and defensible follow-up links.

Offline synthetic tests, plus the real PDF fixture if present; no API calls.
"""
from __future__ import annotations

import ast
import tempfile
import unittest
from pathlib import Path

from app_service import historical_candidates, process_job, submit_job
from research_semantics import (
    classify_scope, evaluate_relation, short_comparison_label,
)

BANK = 'Wells Fargo'
PRODUCT = 'Fargo'
LAUNCH = ('Fargo, a new virtual assistant set to roll out to customers in the coming months, '
          "will leverage Google Cloud's artificial intelligence to provide a more personalized experience.")
SPANISH = 'Next year, Fargo will offer Spanish language capabilities.'
AGENT = 'If Fargo cannot address an inquiry, it will seamlessly connect customers to a live agent.'
PERSONALIZATION = 'Fargo will provide personalized financial insights to customers.'
ADOPTION = 'Our virtual assistant Fargo, which handled nearly 600 million autonomous customer interactions in 2025.'
SPANISH_LIVE = 'In 2025, Fargo now offers Spanish language capabilities to its customers.'


class CoreSemanticsTests(unittest.TestCase):
    def test_ai_and_digital_scope_do_not_collapse(self):
        self.assertEqual(classify_scope('Fargo', [LAUNCH])[0], 'AI')
        self.assertEqual(classify_scope('Paze', ['Paze provides a digital payment wallet.'])[0], 'DIGITAL')
        self.assertEqual(classify_scope('Zelle', ['Zelle provides payments for consumers.'])[0], 'DIGITAL')
        self.assertEqual(classify_scope('Unknown Initiative', ['A service was mentioned.'])[0], 'UNDETERMINED')
        self.assertEqual(classify_scope('Paze', ['Fargo AI virtual assistant has 3 million users. Paze is a digital payment wallet.'])[0], 'DIGITAL')

    def test_launch_has_later_product_usage_not_delivery_certification(self):
        result = evaluate_relation('COMMITMENT', LAUNCH, 'ADOPTION', ADOPTION,
                                   PRODUCT, later_metric='nearly 600 million')
        self.assertIsNotNone(result)
        self.assertEqual(result.category, 'PRODUCT_LAUNCH_TO_ADOPTION')
        self.assertIn('not proof', result.explanation)

    def test_specific_feature_cannot_be_proved_by_aggregate_usage(self):
        for q in [SPANISH, AGENT, PERSONALIZATION]:
            with self.subTest(quote=q):
                self.assertIsNone(evaluate_relation('COMMITMENT', q, 'ADOPTION', ADOPTION,
                                                    PRODUCT, later_metric='nearly 600 million'))

    def test_same_feature_can_be_followed_by_explicit_capability(self):
        relation = evaluate_relation('COMMITMENT', SPANISH, 'CAPABILITY', SPANISH_LIVE, PRODUCT)
        self.assertIsNotNone(relation)
        self.assertEqual(relation.category, 'FEATURE_SPECIFIC_FOLLOWUP')

    def test_distinct_product_and_related_bank_insufficient_without_specific_quotes(self):
        self.assertIsNone(evaluate_relation('COMMITMENT', LAUNCH, 'CONTEXT',
                                            'Wells Fargo revenue increased in 2025.', PRODUCT))
        self.assertIsNone(evaluate_relation('COMMITMENT', SPANISH, 'FINANCIAL_OUTCOME',
                                            ADOPTION, PRODUCT, later_metric='600 million'))

    def test_disambiguated_comparison_labels(self):
        a = short_comparison_label('Fargo', LAUNCH, ADOPTION,
                                   'PRODUCT_LAUNCH_TO_ADOPTION', 'nearly 600 million')
        b = short_comparison_label('Fargo', SPANISH, SPANISH_LIVE,
                                   'FEATURE_SPECIFIC_FOLLOWUP')
        self.assertNotEqual(a, b)
        self.assertIn('使用量', a)
        self.assertIn('功能', b)


class IntegratedMatchingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        self.db=root/'test.sqlite3'
        self.uploads=root/'uploads'

    def _analyze(self, files, *, include_spanish_followup=False):
        all_quotes = [(LAUNCH, 'COMMITMENT'), (SPANISH, 'COMMITMENT'),
                      (AGENT, 'COMMITMENT'), (PERSONALIZATION, 'COMMITMENT'),
                      (ADOPTION, 'ADOPTION')]
        if include_spanish_followup:
            all_quotes.append((SPANISH_LIVE, 'CAPABILITY'))
        class Extractor:
            def extract(self, payload):
                output=[]
                for source in payload['sources']:
                    for quote, kind in all_quotes:
                        if quote not in source['text']:
                            continue
                        obj={'section_id': source['section_id'], 'quote':quote, 'initiative':PRODUCT,
                             'type': kind}
                        if kind == 'ADOPTION':
                            obj.update({'metric_name':'Autonomous interactions',
                                        'metric_value':'nearly 600 million', 'metric_period':'2025'})
                        if kind == 'COMMITMENT':
                            obj['commitment']={'specificity':1,'success_metric':0,'timeframe':1,
                                               'rollout':'UNCLEAR','governance':0,'tracking':0,
                                               'rationale':'Future action stated explicitly.'}
                        output.append(obj)
                return {'initiatives':[{'name':PRODUCT,'bank':BANK,'aliases':[]}],
                        'evidence':output}
        job=submit_job(files, db=self.db, upload_root=self.uploads)
        status=process_job(job, db=self.db, extractor_factory=lambda m: Extractor())
        self.assertEqual(status['status'],'PRELIMINARY')
        return job

    def test_one_product_launch_match_not_four_false_feature_matches(self):
        early=('News Details 10/24/2022 | Share ' + ' '.join([LAUNCH,SPANISH,AGENT,PERSONALIZATION]))
        late=('2025 Annual Report. Wells Fargo. '+ADOPTION)
        job=self._analyze([('press_2022.txt', early.encode()),('report_2025.txt',late.encode())])
        links=historical_candidates(job,self.db)
        self.assertEqual(len(links),1,links)
        self.assertEqual(links[0]['relation_type'],'PRODUCT_LAUNCH_TO_ADOPTION')
        self.assertIn('使用量', links[0]['display_label'])
        self.assertEqual(links[0]['earlier_quote'], LAUNCH)
        self.assertEqual(links[0]['later_quote'], ADOPTION)
        self.assertEqual(links[0]['status'], 'CANDIDATE_NEEDS_REVIEW')
        self.assertNotIn('success',links[0]['display_label'].lower())

    def test_specific_feature_followup_creates_distinguishable_choice(self):
        early=('News Details 10/24/2022 | Share '+ ' '.join([LAUNCH,SPANISH]))
        late=('2025 Annual Report. Wells Fargo. '+ADOPTION+' '+SPANISH_LIVE)
        job=self._analyze([('press.txt',early.encode()),('report.txt',late.encode())],
                          include_spanish_followup=True)
        links=historical_candidates(job,self.db)
        self.assertEqual(len(links),2,links)
        self.assertEqual({x['relation_type'] for x in links},
                         {'PRODUCT_LAUNCH_TO_ADOPTION','FEATURE_SPECIFIC_FOLLOWUP'})
        self.assertEqual(len({x['display_label'] for x in links}),2)
        self.assertEqual(len({x['candidate_id'] for x in links}),2)

    def test_actual_history_view_allows_selecting_second_candidate(self):
        from test_ui_runtime_v05 import FakeStreamlit
        class SelectSecond(FakeStreamlit):
            def __init__(self):
                super().__init__()
                self.options = []
            def __getattr__(self, name):
                if name == 'selectbox':
                    def select(label, options, **kwargs):
                        self.options = list(options)
                        self.labels = [kwargs['format_func'](i) for i in self.options]
                        return self.options[1]
                    return select
                return super().__getattr__(name)
        candidates = [
            {'candidate_id':'id1','initiative':'Atlas AI Assistant','display_label':'產品推出 → 使用量',
             'earlier_date':'2022','later_date':'2025','earlier_type':'COMMITMENT',
             'later_type':'ADOPTION','earlier_quote':'Promise one','later_quote':'Outcome one',
             'earlier_document':'press.pdf','later_document':'report.pdf',
             'status':'CANDIDATE_NEEDS_REVIEW'},
            {'candidate_id':'id2','initiative':'Atlas AI Assistant','display_label':'西班牙語功能 → 公開功能',
             'earlier_date':'2022','later_date':'2025','earlier_type':'COMMITMENT',
             'later_type':'CAPABILITY','earlier_quote':'Promise two','later_quote':'Outcome two',
             'earlier_document':'press.pdf','later_document':'report.pdf',
             'status':'CANDIDATE_NEEDS_REVIEW'},
        ]
        fake=SelectSecond()
        src=(Path(__file__).parents[1]/'demo'/'research_workbench.py').read_text('utf-8')
        tree=ast.parse(src)
        method=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='history_view')
        ctx={'st':fake,'historical_candidates':lambda job: candidates,
             'TYPE_LABEL':{'COMMITMENT':'承諾','ADOPTION':'採用','CAPABILITY':'功能'}}
        exec(compile(ast.Module(body=[method],type_ignores=[]),'<actual-history-ui>','exec'),ctx)
        ctx['history_view']('test-job')
        self.assertEqual(len(fake.options),2)
        self.assertNotEqual(fake.labels[0],fake.labels[1])
        logged=' '.join(str(args[0]) for _,args,_ in fake.calls if args)
        self.assertIn('Outcome two',logged)
        self.assertNotIn('Outcome one',logged)

    def test_ui_uses_candidate_id_and_meaningful_label(self):
        src=(Path(__file__).parents[1]/'demo'/'research_workbench.py').read_text('utf-8')
        tree=ast.parse(src)
        method=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='history_view')
        text=ast.get_source_segment(src,method)
        self.assertIn("x.get('display_label')",text)
        self.assertIn('history_pair_',text)
        self.assertIn('candidate_id',text)


if __name__=='__main__':
    unittest.main()
