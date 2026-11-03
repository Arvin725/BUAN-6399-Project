"""Offline contract tests for Milestone B. No real OpenAI calls or SQLite writes."""
from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path

from research_pipeline import (
    ResearchError, _atomic_json, build_batch, entity_key, group_sections,
    optional_iso_date, prepare, publication_date, run, source_mentions,
)
from research_schema import audit_batch, EvidenceType, Comparable, LinkType

D1 = b'''<html><head><meta property="article:published_time" content="2023-07-10T09:00:00Z"/></head>
<body><article><h1>Nimble Trust unveils Atlas Assist</h1><p>Nimble Trust launched Atlas Assist using an AI chatbot for business clients.</p>
<p>Atlas Assist provides account lookups for business clients.</p><p>Nimble Trust plans to expand Atlas Assist to four markets during the second half of 2023.</p></article></body></html>'''
D2 = b'''<html><head><meta property="article:published_time" content="2025-08-13T09:00:00Z"/></head>
<body><article><h1>Nimble Trust Atlas Assist expands</h1><p>Atlas Assist is now available in eight markets.</p>
<p>Atlas Assist reached 57% of corporate customers globally.</p><p>Atlas Transaction Search surpassed 18 million searches.</p></article></body></html>'''


def objects():
    return [('new_bank_2023.html',D1),('new_bank_2025.html',D2)]


class StaticLLM:
    model='offline-fake'
    def __init__(self, wrong_quote=False, wrong_product=False, empty=False):
        self.calls=0
        self.wrong_quote=wrong_quote
        self.wrong_product=wrong_product
        self.empty=empty
    def extract(self, payload):
        self.calls+=1
        if self.empty:
            return {'initiatives':[],'evidence':[]}
        names=['Atlas Assist', 'Atlas Transaction Search']
        out={'initiatives':[], 'evidence':[]}
        for part in payload['sources']:
            text=part['text']
            for name in names:
                if name in text and not any(x['name']==name for x in out['initiatives']):
                    out['initiatives'].append({'name':name,'bank':'Nimble Trust','aliases':[]})
            for quote, kind, product, metric in [
                ('Nimble Trust launched Atlas Assist using an AI chatbot for business clients.', 'DEPLOYMENT', 'Atlas Assist', None),
                ('Nimble Trust plans to expand Atlas Assist to four markets during the second half of 2023.', 'COMMITMENT', 'Atlas Assist', None),
                ('Atlas Assist is now available in eight markets.', 'DEPLOYMENT', 'Atlas Assist', None),
                ('Atlas Assist reached 57% of corporate customers globally.','ADOPTION','Atlas Assist',('Adoption rate','57%','%','Corporate customers globally','2025')),
                ('Atlas Transaction Search surpassed 18 million searches.','ADOPTION','Atlas Transaction Search',('Cumulative searches','18 million','searches','Search users','2025')),
            ]:
                if quote not in text:
                    continue
                if self.wrong_quote and quote.startswith('Atlas Assist reached'):
                    quote='Atlas Assist reached 90% of all users.'
                if self.wrong_product and 'Transaction Search' in quote:
                    product='Atlas Assist'
                obj={'section_id':part['section_id'],'quote':quote,'initiative':product,'type':kind,
                     'event_date':None,'observation_start':None,'observation_end':None,
                     'metric_name':metric[0] if metric else None,'metric_value':metric[1] if metric else None,
                     'metric_unit':metric[2] if metric else None,'metric_population':metric[3] if metric else None,
                     'metric_period':metric[4] if metric else None,
                     'commitment':{'specificity':1,'success_metric':0,'timeframe':1,'rollout':'PILOT',
                                  'governance':0,'tracking':0,'rationale':'Future market rollout, without outcome target.'}
                                  if kind=='COMMITMENT' else None}
                out['evidence'].append(obj)
        return out


class MilestoneBTests(unittest.TestCase):
    def test_01_parse_unknown_bank_without_allowlist(self):
        prepared=prepare(objects())
        self.assertEqual(len(prepared.documents),2)
        self.assertEqual([d.publication_date.isoformat() for d in prepared.documents],['2023-07-10','2025-08-13'])
        self.assertEqual(sum(len(g) for g in prepared.call_groups),len(prepared.sections))

    def test_02_preserve_document_source_and_page(self):
        p=prepare([('unknown.txt',b'Alpha will launch beta in 2025.')])
        self.assertEqual(len(p.documents),1)
        self.assertEqual(p.sections[0].document_id,p.documents[0].document_id)
        self.assertTrue(p.sections[0].source_locator)

    def test_03_end_to_end_offline_model_and_audit(self):
        batch,diag=run(objects(),StaticLLM(), max_calls=15)
        self.assertEqual(diag['status'],'PRELIMINARY_WITH_WARNINGS')
        self.assertTrue(audit_batch(batch).passes)
        self.assertTrue(any(i.canonical_name=='Atlas Assist' for i in batch.initiatives))
        self.assertTrue(any(e.evidence_type==EvidenceType.COMMITMENT for e in batch.evidence))
        self.assertTrue(any(l.link_type==LinkType.COMMITMENT_TO_FOLLOWUP for l in batch.links))
        self.assertTrue(all(d.pipeline_version=='milestone-b-0.5' for d in batch.documents))

    def test_04_product_attribution_not_merged(self):
        batch,diag=run(objects(),StaticLLM())
        search={i.initiative_id for i in batch.initiatives if i.canonical_name=='Atlas Transaction Search'}
        own={i.initiative_id for i in batch.initiatives if i.canonical_name=='Atlas Assist'}
        self.assertEqual(len(search),1)
        self.assertEqual(len(own),1)
        e=[e for e in batch.evidence if '18 million' in e.verbatim_quote]
        self.assertEqual(len(e),1)
        self.assertEqual(e[0].initiative_id,next(iter(search)))

    def test_05_forged_quote_rejected(self):
        batch,diag=run(objects(),StaticLLM(wrong_quote=True))
        self.assertTrue(any(i['code']=='UNSUPPORTED_QUOTE' for i in diag['issues']))
        self.assertFalse(any('90%' in e.verbatim_quote for e in batch.evidence))

    def test_06_wrong_product_blocked(self):
        batch,diag=run(objects(),StaticLLM(wrong_product=True))
        self.assertEqual(diag['status'],'BLOCKED')
        self.assertTrue(any(f['code']=='OTHER_PRODUCT_NAMED' for f in diag['audit']['findings']))

    def test_07_missing_period_not_imputed(self):
        p=prepare([('note.txt',b'Unnamed bank launched new AI service.')])
        self.assertIsNone(p.documents[0].publication_date)
        batch,diag=run([('note.txt',b'Unnamed bank launched new AI service.')],StaticLLM(empty=True))
        self.assertEqual(batch.links,[])

    def test_08_api_call_cap_prevents_partial_processing(self):
        llm=StaticLLM()
        with self.assertRaises(ResearchError):
            run(objects(),llm,max_calls=0)
        self.assertEqual(llm.calls,0)

    def test_09_deduplicate_exact_upload(self):
        with self.assertRaises(ResearchError):
            prepare([('a.html',D1),('duplicate.html',D1)])

    def test_10_no_output_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'result.json'
            _atomic_json(p,{'batch_id':'abc'})
            with self.assertRaises(ResearchError):
                _atomic_json(p,{'batch_id':'overwrite'})
            self.assertEqual(json.loads(p.read_text())['batch_id'],'abc')

    def test_11_date_handling_does_not_use_capture_header(self):
        self.assertIsNone(publication_date(b'', '.pdf','2026/11/1 12:37 a page capture'))
        self.assertEqual(optional_iso_date('2025-08-13').isoformat(),'2025-08-13')
        self.assertIsNone(optional_iso_date('2025-02-30'))

    def test_12_invalid_pdf_fails_explicitly(self):
        with self.assertRaises(ResearchError):
            prepare([('bad.pdf',b'This is not a PDF')])

    def test_13_research_batch_json_schema(self):
        from research_schema import ResearchBatch
        batch,_=run(objects(),StaticLLM())
        self.assertEqual(ResearchBatch.model_validate_json(batch.model_dump_json()),batch)

    def test_14_product_alias_key(self):
        self.assertEqual(entity_key('CitiDirect® Commercial Banking'),entity_key('CitiDirect Commercial Banking'))
        self.assertTrue(source_mentions('CitiDirect® Commercial Banking','CitiDirect Commercial Banking'))

    def test_15_any_unrecognized_bank_can_be_extracted(self):
        new=b'<html><body><p>New Arbor Bank launched Aurora Pilot, an AI-powered credit workflow.</p></body></html>'
        class L:
            model='offline'
            def extract(self,p):
                return {'initiatives':[{'name':'Aurora Pilot','bank':'New Arbor Bank','aliases':[]}],
                        'evidence':[{'section_id':p['sources'][0]['section_id'],
                                     'quote':'New Arbor Bank launched Aurora Pilot, an AI-powered credit workflow.',
                                     'initiative':'Aurora Pilot','type':'DEPLOYMENT'}]}
        batch,_=run([('novel.html',new)],L())
        self.assertEqual(batch.initiatives[0].canonical_name,'Aurora Pilot')
        self.assertEqual(len(batch.evidence),1)

    def test_16b_real_source_dates_from_citi_html(self):
        from research_pipeline import publication_date
        raw=b'<script>citigroupDigitalData={page:{pageInfo:{publishDate:"2025-08-13"}}}</script>'
        self.assertEqual(publication_date(raw,'.html','').isoformat(),'2025-08-13')

    def test_16c_very_large_corpus_fails_before_api(self):
        llm=StaticLLM()
        huge=('A bank has an AI service. '*61000).encode()
        with self.assertRaises(ResearchError):
            run([('huge.txt', huge)],llm,max_calls=3)
        self.assertEqual(llm.calls,0)

    def test_16d_no_evidence_not_claimed_as_complete(self):
        batch,diag=run(objects(),StaticLLM(empty=True))
        self.assertEqual(len(batch.evidence),0)
        self.assertTrue(any(i['code']=='NO_EXTRACTED_EVIDENCE' for i in diag['issues']))

    def test_16_no_mutation_of_existing_sqlite(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=Path(tmp)/'research.sqlite3'
            db.write_bytes(b'DO NOT WRITE')
            before=db.read_bytes()
            run(objects(),StaticLLM())
            self.assertEqual(db.read_bytes(),before)

    def test_17_matching_no_all_to_all_cartesian_explosion(self):
        from research_pipeline import recheck_batch
        batch,diag=run(objects(),StaticLLM())
        self.assertEqual(len(batch.links),2)
        kinds=sorted(x.link_type.value for x in batch.links)
        self.assertEqual(kinds,['COMMITMENT_TO_FOLLOWUP','DEPLOYMENT_TO_LATER_OBSERVATION'])
        for link in batch.links:
            self.assertIn('causation',link.limitations)

    def test_18_market_promise_does_not_link_to_coverage_kpi(self):
        batch,_=run(objects(),StaticLLM())
        items={e.evidence_id:e for e in batch.evidence}
        pairs=[(items[l.from_evidence_id],items[l.to_evidence_id]) for l in batch.links]
        self.assertTrue(any('four markets' in x.verbatim_quote and 'eight markets' in y.verbatim_quote
                            for x,y in pairs))
        self.assertFalse(any('four markets' in x.verbatim_quote and '57%' in y.verbatim_quote
                             for x,y in pairs))

    def test_19_explicit_product_quote_supported_implicit_stays_preliminary(self):
        from research_schema import AttributionStatus
        batch,_=run(objects(),StaticLLM())
        own=[e for e in batch.evidence if 'Atlas Assist reached' in e.verbatim_quote][0]
        self.assertEqual(own.product_attribution_status,AttributionStatus.SUPPORTED)
        self.assertTrue(all(x.identity_status.value=='CANDIDATE' for x in batch.initiatives))

    def test_20_offline_recheck_removes_unsupported_extra_link(self):
        from research_pipeline import recheck_batch
        from research_schema import EvidenceLink,LinkType,Chronology,Comparable
        batch,_=run(objects(),StaticLLM())
        a=next(e for e in batch.evidence if 'four markets' in e.verbatim_quote)
        b=next(e for e in batch.evidence if '57%' in e.verbatim_quote)
        wrong=EvidenceLink(link_id='unrelated-broad-match',from_evidence_id=a.evidence_id,
            to_evidence_id=b.evidence_id,link_type=LinkType.COMMITMENT_TO_FOLLOWUP,
            chronology_status=Chronology.AFTER,metric_comparability=Comparable.NOT_APPLICABLE,
            relationship_support='Old same-name and later date rule',
            limitations='Unverified correlation is not causation.')
        old=batch.model_copy(update={'links':batch.links+[wrong]})
        old_count=len(old.links)
        corrected,diag=recheck_batch(old)
        self.assertEqual(len(corrected.links),2)
        self.assertEqual(diag['original_link_count'],3)
        self.assertEqual(diag['llm_calls'],0)
        self.assertEqual(len(old.links),old_count)
        self.assertNotEqual(corrected.batch_id,old.batch_id)
        self.assertEqual(len(corrected.evidence),len(old.evidence))

    def test_21_recheck_downgrades_unbounded_timeframe(self):
        from research_pipeline import recheck_batch
        from research_schema import ResearchBatch
        doc=b'<html><head><meta property="article:published_time" content="2023-01-01"/></head><body>\nAcme launched Nimbus. Acme plans to roll out Nimbus throughout 2023 and beyond.</body></html>'
        class L:
            model='offline'
            def extract(self,p):
                return {'initiatives':[{'name':'Nimbus','bank':'Acme'}],
                    'evidence':[{'section_id':p['sources'][0]['section_id'],
                       'quote':'Acme plans to roll out Nimbus throughout 2023 and beyond.',
                       'initiative':'Nimbus','type':'COMMITMENT',
                       'commitment':{'specificity':1,'success_metric':0,'timeframe':2,
                                     'rollout':'PHASED','governance':0,'tracking':0,
                                     'rationale':'An open-ended general roadmap is provided.'}}]}
        batch,diag=run([('c.html',doc)],L())
        self.assertEqual(len(batch.coding),1)
        self.assertEqual(batch.coding[0].timeframe,1)
        self.assertTrue(any(x['code']=='TIMEFRAME_DOWNGRADED' for x in diag['issues']))
        post, audit=recheck_batch(batch)
        self.assertEqual(post.coding[0].timeframe,1)

    def test_22_recheck_cli_no_api_and_preserves_original_file(self):
        from research_pipeline import main
        batch,_=run(objects(),StaticLLM())
        with tempfile.TemporaryDirectory() as tmp:
            inp=Path(tmp)/'input.json'; out=Path(tmp)/'checked.json'
            inp.write_text(batch.model_dump_json(indent=2),encoding='utf-8')
            original=inp.read_bytes()
            self.assertEqual(main(['recheck',str(inp),'--output',str(out)]),0)
            self.assertEqual(inp.read_bytes(),original)
            self.assertTrue(out.exists())
            self.assertTrue(out.with_name('checked.audit.json').exists())
            self.assertEqual(main(['recheck',str(inp),'--output',str(out)]),2)

    def test_23_named_market_cross_followup_without_bank_allowlist(self):
        from research_pipeline import _match_reason
        from research_schema import Initiative, Evidence, EvidenceType
        initiative=Initiative(initiative_id='arbitrary',bank_name='Acme',canonical_name='Nimbus')
        old=Evidence(evidence_id='one',document_id='d1',section_id='s1',source_locator='s1',
                     verbatim_quote='Acme plans to pilot Nimbus in Hong Kong, India and Singapore.',
                     evidence_type=EvidenceType.COMMITMENT)
        new=Evidence(evidence_id='two',document_id='d2',section_id='s2',source_locator='s2',
                     verbatim_quote='Nimbus is now live in Hong Kong, India, Canada and Brazil.',
                     evidence_type=EvidenceType.DEPLOYMENT)
        match=_match_reason(old,new,initiative)
        self.assertIsNotNone(match)
        wrong=new.model_copy(update={'verbatim_quote':'Nimbus is now live only in Canada and Brazil.'})
        self.assertIsNone(_match_reason(old,wrong,initiative))



    def test_24_trademark_spacing_and_partial_product_are_not_equal(self):
        from research_schema import has_phrase
        self.assertTrue(has_phrase('CitiDirect ® Commercial Banking', 'CitiDirect® Commercial Banking'))
        self.assertFalse(has_phrase('CashPro Search', 'CashPro Chat'))
        self.assertFalse(has_phrase('Atlas Transaction Search', 'Atlas Assist'))

    def test_25_same_paragraph_product_anchor_verified_without_changing_quote(self):
        from research_schema import AttributionStatus, paragraph_product_support
        text=('CitiDirect® Commercial Banking unifies the platform. The platform is currently live in the U.S.\n'
              'Some separate paragraph about an unrelated service.')
        quote='The platform is currently live in the U.S.'
        self.assertTrue(paragraph_product_support(text,quote,['CitiDirect® Commercial Banking'], ['Citi Integrator']))
        self.assertFalse(paragraph_product_support(text,quote,['Citi Integrator'], ['CitiDirect® Commercial Banking']))
        self.assertFalse(paragraph_product_support('CitiDirect® Commercial Banking introduced features.\n'+quote,
             quote,['CitiDirect® Commercial Banking'],[]))

    def test_26_mention_of_rival_product_blocks_contextual_support(self):
        from research_schema import paragraph_product_support
        para='CashPro Chat opened. CashPro Search grew. The solution recorded 20% fewer calls.'
        self.assertFalse(paragraph_product_support(para,'The solution recorded 20% fewer calls.',
            ['CashPro Chat'],['CashPro Search']))

    def test_27_recheck_refines_implicit_same_paragraph_and_keeps_ids(self):
        from research_pipeline import recheck_batch
        from research_schema import AttributionStatus
        sample=b'<html><body><p>Nimble Trust launched Atlas Assist. Atlas Assist supports business users. The platform is currently live in the U.S.</p></body></html>'
        class LocalLLM:
            model='offline'
            def extract(self,payload):
                return {'initiatives':[{'name':'Atlas Assist','bank':'Nimble Trust'}],
                        'evidence':[{'section_id':payload['sources'][0]['section_id'],
                                     'quote':'The platform is currently live in the U.S.',
                                     'initiative':'Atlas Assist','type':'DEPLOYMENT'}]}
        existing,_=run([('sample.html',sample)],LocalLLM())
        before=existing.evidence[0].model_copy(update={'product_attribution_status':AttributionStatus.AMBIGUOUS})
        old=existing.model_copy(update={'evidence':[before]})
        updated,diag=recheck_batch(old)
        self.assertEqual(updated.evidence[0].product_attribution_status,AttributionStatus.SUPPORTED)
        self.assertEqual(updated.evidence[0].evidence_id,before.evidence_id)
        self.assertEqual(updated.evidence[0].verbatim_quote,before.verbatim_quote)
        self.assertEqual(diag['llm_calls'],0)
        self.assertTrue(diag['audit']['findings']==[])

    def test_28_qualitative_outcomes_do_not_claim_quantified_kpi(self):
        from research_schema import is_quantitative_metric
        self.assertFalse(is_quantitative_metric('higher rates'))
        self.assertFalse(is_quantitative_metric('significantly reduced'))
        self.assertTrue(is_quantitative_metric('over two thirds'))
        self.assertTrue(is_quantitative_metric('about 57%'))

    def test_29_false_supported_product_without_source_is_blocked(self):
        from research_schema import ResearchBatch, AttributionStatus, audit_batch
        batch,_=run(objects(),StaticLLM())
        e=next(x for x in batch.evidence if '57%' in x.verbatim_quote)
        wrong=e.model_copy(update={'verbatim_quote':'59% of all clients use our solution.',
                                   'quote_hash':None,
                                   'product_attribution_status':AttributionStatus.SUPPORTED})
        old=batch.model_copy(update={'evidence':[wrong if x.evidence_id==e.evidence_id else x for x in batch.evidence]})
        report=audit_batch(ResearchBatch.model_validate(old.model_dump(mode='python')))
        self.assertIn(e.evidence_id,report.blocked_ids)

    def test_31_upcoming_without_deadline_capped_at_zero(self):
        from research_pipeline import _timeframe_ceiling
        self.assertEqual(_timeframe_ceiling('Upcoming enhancements include CashPro Chat credit inquiries.'),0)
        self.assertEqual(_timeframe_ceiling('Future insights will focus on transaction activity.'),0)
        self.assertEqual(_timeframe_ceiling('Further enhancements to CashPro Forecasting'),0)
        self.assertEqual(_timeframe_ceiling('Launch of CashPro Insights will analyze information.'),0)

    def test_32_bounded_and_open_ended_year_distinguished(self):
        from research_pipeline import _timeframe_ceiling
        self.assertEqual(_timeframe_ceiling('Pilot Nimbus during the second half of 2023.'),2)
        self.assertEqual(_timeframe_ceiling('Targeting market rollouts throughout 2023 and beyond.'),1)
        self.assertEqual(_timeframe_ceiling('Expand to more markets over the next few years.'),1)

    def test_33_specific_schedule_is_not_incorrectly_downgraded(self):
        from research_pipeline import recheck_batch
        batch,_=run(objects(),StaticLLM())
        e=next(x for x in batch.evidence if x.evidence_type==EvidenceType.COMMITMENT)
        c=next(x for x in batch.coding if x.evidence_id==e.evidence_id)
        self.assertEqual(c.timeframe,1)
        higher=c.model_copy(update={'timeframe':2})
        old=batch.model_copy(update={'coding':[higher if x.evidence_id==e.evidence_id else x for x in batch.coding]})
        result,diag=recheck_batch(old)
        # The supplied quote explicitly says "second half of 2023".
        self.assertEqual(result.coding[0].timeframe,2)
        self.assertEqual(batch.coding[0].timeframe,1)
        self.assertTrue(diag['recheck_without_api'])

    def test_34_recheck_clears_inferred_publication_day_as_event(self):
        from research_pipeline import recheck_batch
        from research_schema import TemporalBasis
        batch,_=run(objects(),StaticLLM())
        event=next(e for e in batch.evidence if e.evidence_type==EvidenceType.DEPLOYMENT)
        date=next(d.publication_date for d in batch.documents if d.document_id==event.document_id)
        bad=event.model_copy(update={'event_date':date,'temporal_basis':TemporalBasis.EVENT_DATE})
        old=batch.model_copy(update={'evidence':[bad if x.evidence_id==event.evidence_id else x for x in batch.evidence]})
        corrected,diag=recheck_batch(old)
        fixed=next(e for e in corrected.evidence if e.evidence_id==event.evidence_id)
        self.assertIsNone(fixed.event_date)
        self.assertEqual(fixed.temporal_basis,TemporalBasis.PUBLICATION_DATE)
        self.assertEqual(bad.event_date,date)
        self.assertIn('UNSUPPORTED_EVENT_DATE_CLEARED',[x['code'] for x in diag['changes']])

    def test_35_recheck_clears_unsourced_kpi_period(self):
        from research_pipeline import recheck_batch
        batch,_=run(objects(),StaticLLM())
        metric=next(e for e in batch.evidence if e.metric_value=='18 million')
        altered=metric.model_copy(update={'metric_period':'since launch'})
        old=batch.model_copy(update={'evidence':[altered if x.evidence_id==metric.evidence_id else x for x in batch.evidence]})
        corrected,diag=recheck_batch(old)
        fixed=next(e for e in corrected.evidence if e.evidence_id==metric.evidence_id)
        self.assertIsNone(fixed.metric_period)
        self.assertEqual(altered.metric_period,'since launch')
        self.assertIn('UNSUPPORTED_KPI_PERIOD_CLEARED',[x['code'] for x in diag['changes']])

    def test_30_metric_period_not_in_document_flagged_not_imputed(self):
        from research_schema import ResearchBatch, audit_batch
        batch,_=run(objects(),StaticLLM())
        e=next(x for x in batch.evidence if '57%' in x.verbatim_quote)
        revised=e.model_copy(update={'metric_period':'As of December 31, 2026'})
        bad=ResearchBatch.model_validate(batch.model_copy(update={
             'evidence':[revised if x.evidence_id==e.evidence_id else x for x in batch.evidence]
         }).model_dump(mode='python'))
        report=audit_batch(bad)
        self.assertTrue(any(f.code=='KPI_PERIOD_NOT_LOCATED' and f.target_id==e.evidence_id for f in report.findings))

    def test_36_heading_supports_following_chat_metric(self):
        from research_schema import heading_product_support
        text = ('CashPro Chat: Real-Time Support, Intelligent Decisions\n'
                'Average response time under 30 seconds.\n'
                'Q3 2025 containment rate: 43%.\n'
                'CashPro Search: Visibility Across Transactions\n'
                'Reduced phone/email inquiries by 20% among early adopters.')
        own=['CashPro Chat']; other=['CashPro Search']
        self.assertTrue(heading_product_support(text,'Q3 2025 containment rate: 43%.',own,other))
        self.assertFalse(heading_product_support(text,'Reduced phone/email inquiries by 20% among early adopters.',own,other))
        self.assertTrue(heading_product_support(text,'Reduced phone/email inquiries by 20% among early adopters.',other,own))

    def test_37_heading_enabled_by_technology_is_primary_product(self):
        from research_schema import heading_product_support
        text=('CashPro Chat enabled by Bank of America’s Erica\n'
              'Since launch, chat volume increased by 41%.\n'
              'Meanwhile, chats with a live agent decreased by 16%.')
        self.assertTrue(heading_product_support(text,'Since launch, chat volume increased by 41%',
                                                ['CashPro Chat'],['Erica']))
        self.assertFalse(heading_product_support(text,'Since launch, chat volume increased by 41%',
                                                 ['Erica'],['CashPro Chat']))

    def test_38_mixed_and_distant_heading_does_not_certify_product(self):
        from research_schema import heading_product_support
        mixed='CashPro Chat and CashPro Search\nThe tools recorded 15 million queries.'
        self.assertFalse(heading_product_support(mixed,'The tools recorded 15 million queries.',
                                                 ['CashPro Chat'],['CashPro Search']))
        distant='CashPro Chat: Usage\n' + '\n'.join('Generic content.' for _ in range(8)) + '\nNow 70% of clients use this tool.'
        self.assertFalse(heading_product_support(distant,'Now 70% of clients use this tool.',
                                                 ['CashPro Chat'],['CashPro Search']))

    def test_39_same_paragraph_ignores_later_other_product_only(self):
        from research_schema import paragraph_product_support
        quote='nearly 70% of corporate clients are using this tool'
        text=('Client use of CashPro Chat grew 21%, with '+quote+'. '
              'Additionally, CashPro Search has recorded millions of searches.')
        self.assertTrue(paragraph_product_support(text,quote,['CashPro Chat'],['CashPro Search']))
        conflicting='CashPro Search had 18 million uses; CashPro Chat had '+quote+'.'
        self.assertFalse(paragraph_product_support(conflicting,quote,['CashPro Chat'],['CashPro Search']))

    def test_40_visible_numeric_html_overrides_spoken_duplicate(self):
        from document_ai import _html_text
        html=b'''<html><body><article><p>Nearly
        <span class="sr-only">announcement seventy percent</span>
        <span aria-hidden="true">70%</span> of corporate clients use the tool.
        Q3 <span class="sr-only">announcement forty three percent</span>
        <span aria-hidden="true">43%</span> containment.</p></article></body></html>'''
        cleaned=_html_text(html, clean_accessibility=True)
        self.assertIn('70%',cleaned)
        self.assertIn('43%',cleaned)
        self.assertNotIn('announcement',cleaned)
        self.assertEqual(cleaned.count('70%'),1)
        self.assertEqual(cleaned.count('43%'),1)

    def test_41_do_not_remove_unpaired_accessibility_text(self):
        from document_ai import _html_text
        html=b'''<html><body><article><p>Active support:
        <span class="sr-only">For customers using screen readers</span>
        <strong>24/7</strong> and <span class="sr-only">Important accessibility label</span>
        <span aria-hidden="true">7</span></p></article></body></html>'''
        extracted=_html_text(html, clean_accessibility=True)
        self.assertIn('For customers using screen readers',extracted)
        self.assertIn('Important accessibility label',extracted)

    def test_42_real_cashpro_offline_recheck_not_mutating_evidence(self):
        from research_schema import ResearchBatch
        from research_pipeline import recheck_batch
        pilot=Path(__file__).parents[1] / 'output' / 'cashpro_milestone_b_v0_4_rechecked.json'
        if not pilot.exists():
            self.skipTest('Prior CashPro result not installed; synthetic tests cover the same contract')
        original=ResearchBatch.model_validate_json(pilot.read_text(encoding='utf-8'))
        fixed,diagnostics=recheck_batch(original)
        self.assertEqual(len(original.evidence),len(fixed.evidence))
        self.assertEqual([e.evidence_id for e in original.evidence],[e.evidence_id for e in fixed.evidence])
        self.assertEqual(len(original.links),len(fixed.links))
        self.assertEqual([],diagnostics['audit']['blocked_ids'])
        self.assertLess(len(diagnostics['audit']['review_ids']), 18)


    def test_43_legacy_html_parsing_retains_existing_quote_hashes(self):
        from document_ai import _html_text, _to_sections
        html=b'<html><body><article><p>Usage <span class="sr-only">announcement twenty one percent</span><span aria-hidden="true">21%</span>.</p></article></body></html>'
        legacy=_html_text(html)
        cleaned=_html_text(html, clean_accessibility=True)
        self.assertIn('announcement twenty one percent 21%', legacy)
        self.assertIn('Usage 21%', cleaned)
        self.assertNotIn('announcement', cleaned)
        old_sections,_=_to_sections('sample.html',html,1)
        new_sections,_=_to_sections('sample.html',html,1,clean_accessibility=True)
        self.assertIn('announcement', old_sections[0].text)
        self.assertNotIn('announcement', new_sections[0].text)


if __name__=='__main__':
    unittest.main(verbosity=2)
