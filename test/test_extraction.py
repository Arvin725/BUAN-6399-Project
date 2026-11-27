"""Offline regression tests for extraction contracts."""
from __future__ import annotations


# --- Research Pipeline ---
import io
import json
import tempfile
import unittest
from pathlib import Path

from extraction import PIPELINE_VERSION, ResearchError, _atomic_json, build_batch, entity_key, group_sections, optional_iso_date, prepare, publication_date, run, source_mentions
from models import audit_batch, EvidenceType, Comparable, LinkType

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
        self.assertTrue(all(d.pipeline_version==PIPELINE_VERSION for d in batch.documents))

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
        from models import ResearchBatch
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
        from extraction import publication_date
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
        from extraction import recheck_batch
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
        from models import AttributionStatus
        batch,_=run(objects(),StaticLLM())
        own=[e for e in batch.evidence if 'Atlas Assist reached' in e.verbatim_quote][0]
        self.assertEqual(own.product_attribution_status,AttributionStatus.SUPPORTED)
        self.assertTrue(all(x.identity_status.value=='CANDIDATE' for x in batch.initiatives))

    def test_20_offline_recheck_removes_unsupported_extra_link(self):
        from extraction import recheck_batch
        from models import EvidenceLink, LinkType, Chronology, Comparable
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
        from extraction import recheck_batch
        from models import ResearchBatch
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
        from extraction import main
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
        from extraction import _match_reason
        from models import Initiative, Evidence, EvidenceType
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
        from models import has_phrase
        self.assertTrue(has_phrase('CitiDirect ® Commercial Banking', 'CitiDirect® Commercial Banking'))
        self.assertFalse(has_phrase('CashPro Search', 'CashPro Chat'))
        self.assertFalse(has_phrase('Atlas Transaction Search', 'Atlas Assist'))

    def test_25_same_paragraph_product_anchor_verified_without_changing_quote(self):
        from models import AttributionStatus, paragraph_product_support
        text=('CitiDirect® Commercial Banking unifies the platform. The platform is currently live in the U.S.\n'
              'Some separate paragraph about an unrelated service.')
        quote='The platform is currently live in the U.S.'
        self.assertTrue(paragraph_product_support(text,quote,['CitiDirect® Commercial Banking'], ['Citi Integrator']))
        self.assertFalse(paragraph_product_support(text,quote,['Citi Integrator'], ['CitiDirect® Commercial Banking']))
        self.assertFalse(paragraph_product_support('CitiDirect® Commercial Banking introduced features.\n'+quote,
             quote,['CitiDirect® Commercial Banking'],[]))

    def test_26_mention_of_rival_product_blocks_contextual_support(self):
        from models import paragraph_product_support
        para='CashPro Chat opened. CashPro Search grew. The solution recorded 20% fewer calls.'
        self.assertFalse(paragraph_product_support(para,'The solution recorded 20% fewer calls.',
            ['CashPro Chat'],['CashPro Search']))

    def test_27_recheck_refines_implicit_same_paragraph_and_keeps_ids(self):
        from extraction import recheck_batch
        from models import AttributionStatus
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
        from models import is_quantitative_metric
        self.assertFalse(is_quantitative_metric('higher rates'))
        self.assertFalse(is_quantitative_metric('significantly reduced'))
        self.assertTrue(is_quantitative_metric('over two thirds'))
        self.assertTrue(is_quantitative_metric('about 57%'))

    def test_29_false_supported_product_without_source_is_blocked(self):
        from models import ResearchBatch, AttributionStatus, audit_batch
        batch,_=run(objects(),StaticLLM())
        e=next(x for x in batch.evidence if '57%' in x.verbatim_quote)
        wrong=e.model_copy(update={'verbatim_quote':'59% of all clients use our solution.',
                                   'quote_hash':None,
                                   'product_attribution_status':AttributionStatus.SUPPORTED})
        old=batch.model_copy(update={'evidence':[wrong if x.evidence_id==e.evidence_id else x for x in batch.evidence]})
        report=audit_batch(ResearchBatch.model_validate(old.model_dump(mode='python')))
        self.assertIn(e.evidence_id,report.blocked_ids)

    def test_31_upcoming_without_deadline_capped_at_zero(self):
        from extraction import _timeframe_ceiling
        self.assertEqual(_timeframe_ceiling('Upcoming enhancements include CashPro Chat credit inquiries.'),0)
        self.assertEqual(_timeframe_ceiling('Future insights will focus on transaction activity.'),0)
        self.assertEqual(_timeframe_ceiling('Further enhancements to CashPro Forecasting'),0)
        self.assertEqual(_timeframe_ceiling('Launch of CashPro Insights will analyze information.'),0)

    def test_32_bounded_and_open_ended_year_distinguished(self):
        from extraction import _timeframe_ceiling
        self.assertEqual(_timeframe_ceiling('Pilot Nimbus during the second half of 2023.'),2)
        self.assertEqual(_timeframe_ceiling('Targeting market rollouts throughout 2023 and beyond.'),1)
        self.assertEqual(_timeframe_ceiling('Expand to more markets over the next few years.'),1)

    def test_33_specific_schedule_is_not_incorrectly_downgraded(self):
        from extraction import recheck_batch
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
        from extraction import recheck_batch
        from models import TemporalBasis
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
        from extraction import recheck_batch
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
        from models import ResearchBatch, audit_batch
        batch,_=run(objects(),StaticLLM())
        e=next(x for x in batch.evidence if '57%' in x.verbatim_quote)
        revised=e.model_copy(update={'metric_period':'As of December 31, 2026'})
        bad=ResearchBatch.model_validate(batch.model_copy(update={
             'evidence':[revised if x.evidence_id==e.evidence_id else x for x in batch.evidence]
         }).model_dump(mode='python'))
        report=audit_batch(bad)
        self.assertTrue(any(f.code=='KPI_PERIOD_NOT_LOCATED' and f.target_id==e.evidence_id for f in report.findings))

    def test_36_heading_supports_following_chat_metric(self):
        from models import heading_product_support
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
        from models import heading_product_support
        text=('CashPro Chat enabled by Bank of America’s Erica\n'
              'Since launch, chat volume increased by 41%.\n'
              'Meanwhile, chats with a live agent decreased by 16%.')
        self.assertTrue(heading_product_support(text,'Since launch, chat volume increased by 41%',
                                                ['CashPro Chat'],['Erica']))
        self.assertFalse(heading_product_support(text,'Since launch, chat volume increased by 41%',
                                                 ['Erica'],['CashPro Chat']))

    def test_38_mixed_and_distant_heading_does_not_certify_product(self):
        from models import heading_product_support
        mixed='CashPro Chat and CashPro Search\nThe tools recorded 15 million queries.'
        self.assertFalse(heading_product_support(mixed,'The tools recorded 15 million queries.',
                                                 ['CashPro Chat'],['CashPro Search']))
        distant='CashPro Chat: Usage\n' + '\n'.join('Generic content.' for _ in range(8)) + '\nNow 70% of clients use this tool.'
        self.assertFalse(heading_product_support(distant,'Now 70% of clients use this tool.',
                                                 ['CashPro Chat'],['CashPro Search']))

    def test_39_same_paragraph_ignores_later_other_product_only(self):
        from models import paragraph_product_support
        quote='nearly 70% of corporate clients are using this tool'
        text=('Client use of CashPro Chat grew 21%, with '+quote+'. '
              'Additionally, CashPro Search has recorded millions of searches.')
        self.assertTrue(paragraph_product_support(text,quote,['CashPro Chat'],['CashPro Search']))
        conflicting='CashPro Search had 18 million uses; CashPro Chat had '+quote+'.'
        self.assertFalse(paragraph_product_support(conflicting,quote,['CashPro Chat'],['CashPro Search']))

    def test_40_visible_numeric_html_overrides_spoken_duplicate(self):
        from sources import _html_text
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
        from sources import _html_text
        html=b'''<html><body><article><p>Active support:
        <span class="sr-only">For customers using screen readers</span>
        <strong>24/7</strong> and <span class="sr-only">Important accessibility label</span>
        <span aria-hidden="true">7</span></p></article></body></html>'''
        extracted=_html_text(html, clean_accessibility=True)
        self.assertIn('For customers using screen readers',extracted)
        self.assertIn('Important accessibility label',extracted)

    def test_42_real_cashpro_offline_recheck_not_mutating_evidence(self):
        from models import ResearchBatch
        from extraction import recheck_batch
        pilot=Path(__file__).parents[1] / 'test' / 'fixtures' / 'pilot' / 'cashpro_original_extraction.json'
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
        from sources import _html_text, _to_sections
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


# --- Research Quality V07 ---
import unittest
import tempfile
from pathlib import Path

from extraction import screen_extraction_gaps
from jobs import submit_job, process_job, result
from extraction import build_batch, prepare
from models import ResearchBatch, Initiative, Evidence, EvidenceType, AttributionStatus, SupportStatus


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


# --- Milestone1 Semantics ---
import ast
import tempfile
import unittest
from pathlib import Path

from jobs import historical_candidates, process_job, submit_job
from identity import classify_scope, evaluate_relation, short_comparison_label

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
        early=('News Details 10/24/2022 | Share Wells Fargo. ' + ' '.join([LAUNCH,SPANISH,AGENT,PERSONALIZATION]))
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
        early=('News Details 10/24/2022 | Share Wells Fargo. '+ ' '.join([LAUNCH,SPANISH]))
        late=('2025 Annual Report. Wells Fargo. '+ADOPTION+' '+SPANISH_LIVE)
        job=self._analyze([('press.txt',early.encode()),('report.txt',late.encode())],
                          include_spanish_followup=True)
        links=historical_candidates(job,self.db)
        self.assertEqual(len(links),2,links)
        self.assertEqual({x['relation_type'] for x in links},
                         {'PRODUCT_LAUNCH_TO_ADOPTION','FEATURE_SPECIFIC_FOLLOWUP'})
        self.assertEqual(len({x['display_label'] for x in links}),2)
        self.assertEqual(len({x['candidate_id'] for x in links}),2)


class FVA32ContextIntentTests(unittest.TestCase):
    """Offline examples and actual-corpus assertions; no LLM calls."""
    def test_adjacent_reference_requires_unique_named_predecessor(self):
        from models import product_attribution
        q = 'Launched in 2023 , the platform now supports more than 57% of clients.'
        text = 'The bank introduced Atlas Assist to business customers.\n' + q
        self.assertEqual(product_attribution(text,q,['Atlas Assist'],['Atlas Search']), 'ADJACENT_REFERENCE')
        self.assertEqual(product_attribution(text.replace('business customers','Atlas Search customers'),q,['Atlas Assist'],['Atlas Search']), 'UNRESOLVED')
        self.assertEqual(product_attribution(text.replace('\n','\nOther product:\n'),q,['Atlas Assist'],['Atlas Search']), 'UNRESOLVED')
        self.assertEqual(product_attribution(text+'\n'+q,q,['Atlas Assist'],['Atlas Search']), 'UNRESOLVED')
        unrelated='Revenue grew by 57% in the quarter.'
        self.assertEqual(product_attribution('Atlas Assist launched last year.\n'+unrelated,unrelated,['Atlas Assist'],[]),'UNRESOLVED')

    def test_nested_parent_names_not_independent_mentions(self):
        from models import product_attribution
        q='Client use of CashPro Chat increased 21% year-over-year.'
        self.assertEqual(product_attribution(q,q,['CashPro Chat'],['CashPro','CashPro Search']), 'EXPLICIT')
        self.assertEqual(product_attribution(q,q,['CashPro'],['CashPro Chat']), 'COMPETING')
        q='CashPro Chat and CashPro Search each reported usage.'
        self.assertEqual(product_attribution(q,q,['CashPro Chat'],['CashPro','CashPro Search']), 'MULTIPLE')
        q='CashPro Chat complements the CashPro platform.'
        self.assertEqual(product_attribution(q,q,['CashPro Chat'],['CashPro']), 'MULTIPLE')

    def test_child_canonical_name_cannot_be_parent_alias(self):
        from models import Initiative, attribution_names, product_attribution
        parent=Initiative(initiative_id='parent',canonical_name='Nimbus',aliases=['Nimbus Cash','the platform'])
        child=Initiative(initiative_id='child',canonical_name='Nimbus Cash')
        own,others=attribution_names(parent,[child]);q='Nimbus Cash processed 200 payments.'
        self.assertEqual(own,['Nimbus'])
        self.assertEqual(product_attribution(q,q,own,others),'COMPETING')
        own,others=attribution_names(child,[parent]);self.assertEqual(product_attribution(q,q,own,others),'EXPLICIT')

    def test_future_action_and_conditional_guards(self):
        from identity import prospective_actions
        for text in ('Nimbus will integrate tokenized deposits.', 'The bank plans to pilot it.', 'Nimbus will provide access.', 'Upcoming enhancements include credit inquiries.'):
            self.assertTrue(prospective_actions(text),text)
        for text in ('Nimbus launched yesterday.', 'Nimbus will not launch.', 'Nimbus may provide access.', 'Nimbus will deploy if approval is granted.', 'Customers will not be required to host a node.'):
            self.assertFalse(prospective_actions(text),text)

    def test_future_action_not_covered_by_prior_capability(self):
        text='North Bank introduced Nimbus, a digital asset solution. Nimbus will integrate tokenized deposits and smart contracts. Nimbus will provide cross-border payments to institutional clients.'
        p=prepare([('north.txt',text.encode())]);sec=p.sections[0];q='Nimbus will provide cross-border payments to institutional clients.'
        reply={'initiatives':[{'name':'Nimbus','bank':'North Bank'}], 'evidence':[
            {'section_id':sec.section_id,'quote':'North Bank introduced Nimbus, a digital asset solution.','initiative':'Nimbus','type':'DEPLOYMENT'},
            {'section_id':sec.section_id,'quote':q,'initiative':'Nimbus','type':'CAPABILITY'}]}
        b,diag=build_batch(p,[reply],'offline')
        hints=diag['recall_screen']['potential_gaps']
        self.assertTrue(any(x['signal']=='FUTURE_COMMITMENT_CUE' and 'will integrate' in x['excerpt'] for x in hints))
        self.assertTrue(any(x['signal']=='FUTURE_CLASSIFICATION_CUE' and 'will provide' in x['excerpt'] for x in hints))
        self.assertTrue(any(f.code=='PROSPECTIVE_NOT_OBSERVED' for f in audit_batch(b).findings))
        self.assertEqual(len(b.evidence),2);self.assertEqual(len(b.coding),0)
        self.assertEqual(b.evidence[1].evidence_type,EvidenceType.CAPABILITY)
        self.assertEqual(b.evidence[1].verbatim_quote,q)

    def test_prospective_metric_not_observed_link(self):
        from extraction import _propose_links
        from models import Evidence, Initiative, AttributionStatus
        from datetime import date
        i=Initiative(initiative_id='a',canonical_name='Nimbus',bank_name='North Bank')
        a=Evidence(evidence_id='a',document_id='d1',section_id='s1',source_locator='1',initiative_id='a',verbatim_quote='Nimbus launched in 2023.',evidence_type='DEPLOYMENT',publication_date=date(2023,1,1),pipeline_version=PIPELINE_VERSION,product_attribution_status=AttributionStatus.SUPPORTED)
        b=Evidence(evidence_id='b',document_id='d2',section_id='s2',source_locator='1',initiative_id='a',verbatim_quote='Nimbus will support 200 customers.',evidence_type='ADOPTION',publication_date=date(2025,1,1),metric_name='customers',metric_value='200',pipeline_version=PIPELINE_VERSION,product_attribution_status=AttributionStatus.SUPPORTED)
        self.assertEqual(_propose_links([a,b],[i]),[])

    def test_wire_release_iso_date_not_capture_or_report_year(self):
        title='North Bank launches new embedded financing platform for partners'
        self.assertEqual(str(publication_date(b'', '.pdf', title+' 2025-10-21 Partner financing options MINNEAPOLIS--(BUSINESS WIRE)-- details')),'2025-10-21')
        self.assertIsNone(publication_date(b'', '.pdf','2025 Annual Report'))
        self.assertIsNone(publication_date(b'', '.pdf','Downloaded on 2026-11-01 '+title+' (BUSINESS WIRE)'))

    def test_real_corpus_context_and_missed_future_read_only(self):
        import sqlite3,hashlib
        from models import ResearchBatch,evidence_attribution
        from tracking import future_classification_cues
        root=Path(__file__).resolve().parents[1]
        db=root/'output'/'research.sqlite3'
        if not db.exists(): self.skipTest('Original project database not available')
        digest=hashlib.sha256(db.read_bytes()).hexdigest()
        with sqlite3.connect(db.as_uri()+'?mode=ro',uri=True) as con:
            batches=[ResearchBatch.model_validate_json(r[0]) for r in con.execute('SELECT batch_json FROM app_batches')]
        multi=next((b for b in batches if len(b.documents)>=8 and any('2.3 million client sessions' in e.verbatim_quote for e in b.evidence)),None)
        if multi is None: self.skipTest('Historical eight-document validation batch not available')
        ins={i.initiative_id:i for i in multi.initiatives};secs={s.section_id:s for s in multi.source_sections}
        for marker,method in [('more than 57%','ADJACENT_REFERENCE'),('2.3 million client sessions','ADJACENT_REFERENCE'),('Client use of CashPro Chat','EXPLICIT')]:
            e=next(e for e in multi.evidence if marker in e.verbatim_quote)
            self.assertEqual(evidence_attribution(multi,e,ins[e.initiative_id],secs[e.section_id]),method)
        e=next(e for e in multi.evidence if e.evidence_type.value=='DEPLOYMENT' and 'CashPro Chat now includes' in e.verbatim_quote)
        self.assertEqual(evidence_attribution(multi,e,ins[e.initiative_id],secs[e.section_id]),'MULTIPLE')
        cues=screen_extraction_gaps(multi)['potential_gaps']
        self.assertTrue(any('will integrate tokenized deposits' in x['excerpt'] and x['signal']=='FUTURE_COMMITMENT_CUE' for x in cues))
        self.assertTrue(any('will provide cross-border payments' in x['quote'] for x in future_classification_cues(multi)))
        # The expected date belongs to this Avvance release, not any USB PDF.
        pdf=root/'data'/'US_Bancorp'/'U-S--Bank-Avvance-Launches-Customized-Embedded-Financing-Offering-2025.pdf'
        self.assertTrue(pdf.is_file(),'Original 2025 Avvance release missing')
        raw=pdf.read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(),'4e69e137bbad2ab913f0157400317315697e88576f0c1a2e015703fe0b4b5a4c')
        self.assertEqual(str(prepare([(pdf.name,raw)]).documents[0].publication_date),'2025-10-21')
        self.assertEqual(digest,hashlib.sha256(db.read_bytes()).hexdigest())

    def test_issuer_name_is_not_product_and_forecast_is_not_outcome(self):
        from models import product_attribution
        from identity import prospective_not_observed, prospective_actions
        q='Wells Fargo reported 38 million mobile banking users.'
        self.assertEqual(product_attribution(q,q,['Fargo'],[],issuer_names=('Wells Fargo',)), 'UNRESOLVED')
        q='Wells Fargo said Fargo handled 600 million interactions.'
        self.assertEqual(product_attribution(q,q,['Fargo'],[],issuer_names=('Wells Fargo',)), 'EXPLICIT')
        q='Citi Token Services processed transactions.'
        self.assertEqual(product_attribution(q,q,['Citi Token Services'],[],issuer_names=('Citi',)), 'EXPLICIT')
        for q in ('The platform is expected to reduce processing time.', 'Nimbus could save $5 million if approved.'):
            self.assertTrue(prospective_not_observed(q))
            self.assertFalse(prospective_actions(q))
        self.assertFalse(prospective_not_observed('The platform reduced processing time by 30%.'))

    def test_conflicting_child_alias_removed_only_in_new_policy(self):
        from extraction import LEGACY_PIPELINE_VERSION
        text='North Bank introduced Nimbus. Nimbus Cash processed 200 payments.'
        p=prepare([('north.txt',text.encode())]);sec=p.sections[0]
        raw={'initiatives':[{'name':'Nimbus','bank':'North Bank','aliases':['Nimbus Cash']},
                            {'name':'Nimbus Cash','bank':'North Bank'}], 'evidence':[
            {'section_id':sec.section_id,'quote':'Nimbus Cash processed 200 payments.','initiative':'Nimbus Cash','type':'ADOPTION'}]}
        b,diag=build_batch(p,[raw],'offline')
        self.assertEqual(next(i for i in b.initiatives if i.canonical_name=='Nimbus').aliases,[])
        self.assertTrue(any(x['code']=='ALIAS_SCOPE_NEEDS_REVIEW' for x in diag['issues']))
        self.assertEqual(raw['initiatives'][0]['aliases'],['Nimbus Cash'])
        old,_=build_batch(p,[raw],'offline',policy_version=LEGACY_PIPELINE_VERSION)
        self.assertEqual(next(i for i in old.initiatives if i.canonical_name=='Nimbus').aliases,['Nimbus Cash'])

# --- FV-A5.2: analysis scope and display-only bilingual metadata ---
class AnalysisModeNavigationTests(unittest.TestCase):
    def test_focus_keeps_all_source_sections_and_exact_ids(self):
        from extraction import select_analysis_scope
        raw=(('Public financial disclosure. '*13000)+'\nAtlas Assist uses generative AI.\n'+('Public financial disclosure. '*13000)).encode()
        full=prepare([('report.txt',raw)])
        focus=prepare([('report.txt',raw)],analysis_mode='focused')
        self.assertEqual(full.sections,focus.sections)
        self.assertEqual(full.documents[0].content_sha256,focus.documents[0].content_sha256)
        self.assertEqual(focus.documents[0].analysis_scope,'FOCUSED_EXPLORATORY')
        self.assertLess(len(focus.call_groups),len(full.call_groups))
        selected={s.section_id for g in focus.call_groups for s in g}
        omitted=set(focus.selection['omitted_section_ids'])
        self.assertFalse(selected&omitted)
        self.assertEqual(selected|omitted,{s.section_id for s in full.sections})
        self.assertTrue(any('generative AI' in s.text for g in focus.call_groups for s in g))
        self.assertEqual(focus.selection['selected_characters'],sum(len(s.text) for g in focus.call_groups for s in g))
        self.assertEqual(prepare([('report.txt',raw)],analysis_mode='focused').selection,focus.selection)
        with self.assertRaises(ResearchError):select_analysis_scope(focus,'focused')
        with self.assertRaises(ResearchError):prepare([('report.txt',raw)],analysis_mode='unknown')

    def test_omitted_source_is_not_a_valid_model_evidence_reference(self):
        raw=('Ordinary balance sheet note. '*18000).encode()
        p=prepare([('source.txt',raw)],analysis_mode='focused')
        missing=next(s for s in p.sections if s.section_id in p.selection['omitted_section_ids'])
        replies=[{'initiatives':[],'evidence':[]} for _ in p.call_groups]
        replies[0]['evidence']=[{'section_id':missing.section_id,'quote':'Ordinary balance sheet note.','type':'COMMITMENT'}]
        b,d=build_batch(p,replies,'offline')
        self.assertFalse(b.evidence);self.assertTrue(any(i['code']=='WRONG_SOURCE' for i in d['issues']))
        self.assertEqual(b.source_sections,p.sections)

    @staticmethod
    def nav():
        return {'title_zh':'計畫擴展 Atlas Assist 至四個市場','title_en':'Plans to expand Atlas Assist to four markets',
                'summary_zh':'Nimble Trust 計畫將 Atlas Assist 擴展至四個市場。',
                'summary_en':'Nimble Trust plans to expand Atlas Assist to four markets.'}

    def test_valid_bilingual_metadata_does_not_change_coding_or_quotes(self):
        p=prepare(objects());replies=[StaticLLM().extract({'sources':[{'section_id':s.section_id,'text':s.text} for s in g]}) for g in p.call_groups]
        base,_=build_batch(p,replies,'offline')
        for r in replies:
            for e in r['evidence']:
                if e['type']=='COMMITMENT':e['navigation']=self.nav()
        new,_=build_batch(p,replies,'offline')
        target=next(e for e in new.evidence if e.evidence_type==EvidenceType.COMMITMENT)
        self.assertEqual(target.navigation,self.nav());self.assertEqual(new.coding,base.coding);self.assertEqual(new.links,base.links)
        self.assertEqual([e.model_dump(exclude={'navigation'}) for e in new.evidence],[e.model_dump(exclude={'navigation'}) for e in base.evidence])
        self.assertEqual(audit_batch(new),audit_batch(base))
        self.assertEqual(type(new).model_validate_json(new.model_dump_json()).evidence,new.evidence)

    def test_invalid_bilingual_metadata_falls_back_without_dropping_evidence(self):
        from extraction import validate_navigation
        quote='Nimble Trust plans to expand Atlas Assist to four markets during the second half of 2023.'
        for key,value in [('title_zh','已推出 Atlas Assist'),('title_en','Successfully delivered Atlas Assist'),('summary_en','Plans to expand to six markets'),('summary_zh','計畫拓展到九個市場'),('summary_en','Plans to expand to 95% of markets'),('title_zh','English only'),('title_en','計畫擴展'),('summary_zh','計畫證明投資報酬率')]:
            invalid={**self.nav(),key:value}
            self.assertIsNone(validate_navigation(invalid,quote,EvidenceType.COMMITMENT),(key,value))
        p=prepare(objects());replies=[StaticLLM().extract({'sources':[{'section_id':s.section_id,'text':s.text} for s in g]}) for g in p.call_groups]
        for r in replies:
            for e in r['evidence']:
                if e['type']=='COMMITMENT':e['navigation']={**self.nav(),'title_en':'Completed the rollout'}
        b,d=build_batch(p,replies,'offline')
        self.assertIsNone(next(e for e in b.evidence if e.evidence_type==EvidenceType.COMMITMENT).navigation)
        self.assertTrue(any(i['code']=='NAVIGATION_REVIEW_REQUIRED' for i in d['issues']))

    def test_projected_or_qualified_outcomes_cannot_lose_qualifier(self):
        from extraction import validate_navigation
        actual={'title_zh':'平台客戶採用情形','title_en':'Platform customer adoption','summary_zh':'平台已被客戶使用。','summary_en':'Customers have used the platform.'}
        self.assertIsNotNone(validate_navigation(actual,'The platform now supports 57% of corporate clients.',EvidenceType.ADOPTION))
        self.assertIsNone(validate_navigation(actual,'The platform is expected to support 57% of corporate clients.',EvidenceType.ADOPTION))
        self.assertIsNone(validate_navigation({**actual,'summary_en':'The platform supports 57% of customers.'},'The platform supports more than 57% of customers.',EvidenceType.ADOPTION))
        self.assertIsNone(validate_navigation(actual,'The platform was not adopted.',EvidenceType.ADOPTION))

    def test_legacy_serialization_does_not_materialize_new_fields(self):
        batch,_=run(objects(),StaticLLM())
        raw=json.loads(batch.model_dump_json())
        self.assertTrue(all('navigation' not in e for e in raw['evidence']))
        self.assertTrue(all('analysis_scope' not in d for d in raw['documents']))
        self.assertEqual(type(batch).model_validate(raw).model_dump_json(),batch.model_dump_json())

    def test_real_annual_report_focus_comparison(self):
        from models import sha256
        from extraction import select_analysis_scope
        path=Path(__file__).resolve().parents[1]/'data/Wells_Fargo/Wells_Fargo_2025_Annual_Report.pdf'
        self.assertTrue(path.is_file(),'Original Wells Fargo report fixture missing')
        p=prepare([(path.name,path.read_bytes())]);full_ids=[s.section_id for s in p.sections];full=len(p.call_groups)
        self.assertEqual(full,83)
        select_analysis_scope(p,'focused')
        self.assertEqual([s.section_id for s in p.sections],full_ids)
        self.assertEqual(len(p.call_groups),35)
        self.assertEqual(len(p.selection['omitted_section_ids']),110)
        self.assertEqual(p.documents[0].file_sha256,sha256(path.read_bytes()))

    def test_prompt_response_bilingual_in_same_request(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from extraction import OpenAIExtractor,PROMPT_VERSION
        extractor=OpenAIExtractor.__new__(OpenAIExtractor);extractor.model='offline'
        response={'initiatives':[],'evidence':[{'navigation':self.nav()}]}
        create=Mock(return_value=SimpleNamespace(status='completed',output_text=json.dumps(response)))
        extractor.client=SimpleNamespace(responses=SimpleNamespace(create=create))
        result=extractor.extract({'sources':[]})
        create.assert_called_once();self.assertIn('"navigation"',create.call_args.kwargs['instructions'])
        self.assertEqual(result['_bankai_prompt_version'],PROMPT_VERSION)
        self.assertEqual(result['evidence'][0]['_bankai_prompt_version'],PROMPT_VERSION)


class CompactRequestTests(unittest.TestCase):
    def test_compact_wire_preserves_all_source_text_metadata_and_order(self):
        from extraction import extraction_wire_input, extraction_request_fingerprint
        payload={'instruction':'Read all text.', 'sources':[{'section_id':'doc_a_1','locator':'第 1 頁','text':'A  B\n中文\t"quoted"','publication_date':None},{'section_id':'doc_a_2','text':'Unknown initiative with no known keywords.'}]}
        compact=extraction_wire_input(payload)
        self.assertEqual(json.loads(compact),payload)
        self.assertLess(len(compact.encode()),len(json.dumps(payload,ensure_ascii=False).encode()))
        self.assertNotEqual(extraction_request_fingerprint('m1',payload),extraction_request_fingerprint('m2',payload))
        self.assertNotEqual(extraction_request_fingerprint('m1',payload),extraction_request_fingerprint('m1',{**payload,'sources':list(reversed(payload['sources']))}))

    def test_wire_fingerprint_covers_prompt_and_output_limit(self):
        import extraction
        from unittest.mock import patch
        payload={'sources':[]};before=extraction.extraction_request_fingerprint('m',payload)
        with patch.object(extraction,'INSTRUCTIONS','different prompt'):
            self.assertNotEqual(before,extraction.extraction_request_fingerprint('m',payload))
        with patch.object(extraction,'MAX_OUTPUT_TOKENS',1):
            self.assertNotEqual(before,extraction.extraction_request_fingerprint('m',payload))

# --- Staged extraction and source provenance ---
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import pymupdf
from sources import r2_parse, DocumentAIError
from extraction import (r2_groups,r2_segments,r2_source_record,r2_validate_discovery,
    r2_validate_classification,r2_validate_coding,r2_apply_official_publication,
    r2_registry,r2_preflight,ResearchError,R2IncompleteOutput,sha256,R2_CODING_BATCH,R2_CLASSIFY_BATCH)
from models import R1ResearchSnapshot,R1_CODING_VALUES
from jobs import r2_create_job,r2_run_job,r2_job_status,AppError

PROMISE='We will introduce an automated review tool in the second half of 2027.'
VALUE='The service reduced processing time by 20%.'
PROJECTED='The service is expected to reduce processing time by 20%.'


def row(raw,path='data/a.txt',**overrides):
    return {'path':path,'file_sha256':sha256(raw),'issuer_id':'Citi','source_type':'PRESS_RELEASE',
        'source_url':None,'fiscal_year':None,'decorative_reviews':{},'publication_dateline':None,**overrides}


def local(raw=PROMISE.encode(),name='a.txt',**overrides):
    parsed=r2_parse(name,raw);source,metadata=r2_source_record(parsed,row(raw,**overrides));return parsed,source,metadata


def span(segment,quote=None,start=None):return {'segment_id':segment['segment_id'],'quote':segment['text'] if quote is None else quote,'start':start}


def discovery(group,spans=None):
    return {'reviewed_segment_ids':[s['segment_id'] for s in group['targets']],
        'candidates':[] if spans is None else [{'spans':ss} for ss in spans]}


def classify_reply(candidates,kind='COMMITMENT',modality='PROSPECTIVE',**kwargs):
    return {'decisions':[{'candidate_id':c['candidate_id'],'decision':'FACT','rationale':'Candidate source wording.',
        'fact':{'kind':kind,'modality':modality,'issuer_attribution':'ISSUER',**kwargs}} for c in candidates]}


def coding_reply(facts,**overrides):
    rows=[]
    for f in facts:
        aid=f.anchor_ids[0]
        data={'fact_id':f.fact_id,'scope_type':'DIGITAL','investment_type':None,'stated_goal':None,
            'delivery_timeframe':None,'field_anchor_ids':{'scope_type':[aid]},
            'coding':{k:{'value':None,'status':'UNASSESSABLE','rationale':'Excerpt insufficient.','anchor_ids':[aid]} for k in R1_CODING_VALUES}}
        data.update(overrides);rows.append(data)
    return {'commitments':rows}


def parsed_pdf():
    with pymupdf.open() as doc:
        p=doc.new_page();p.insert_text((50,50),'Research investments',fontname='hebo',fontsize=14)
        p.insert_text((50,100),'Processing time');p.insert_text((250,100),'20%')
        p.insert_text((50,150),'We will introduce a new workflow.')
        doc.new_page()
        p=doc.new_page();p.draw_rect(pymupdf.Rect(20,20,100,100),color=(0,0,0),fill=(0,0,0))
        return doc.tobytes()


class StagedSourceTests(unittest.TestCase):
    def test_pdf_preserves_text_and_layout(self):
        parsed=r2_parse('report.pdf',parsed_pdf())
        self.assertEqual(len(parsed.pages),3)
        self.assertTrue(all(p['native_nonspace_chars']==p['block_nonspace_chars'] for p in parsed.pages))
        self.assertTrue(any(b.kind=='heading_candidate' for b in parsed.blocks))
        self.assertTrue(any('Processing time' in b.text and b.bbox and b.lines for b in parsed.blocks))
        self.assertTrue(any('20%' in b.text for b in parsed.blocks))
        self.assertEqual(parsed.pages[1]['status'],'BLANK_VISIBLE_PAGE')
        self.assertEqual(parsed.pages[2]['status'],'NO_TEXT_UNCERTAIN')

    def test_reviewed_interior_nontext_allowed_but_text_not_hidden(self):
        raw=parsed_pdf();p=r2_parse('report.pdf',raw,decorative_reviews={3:'Reviewed graphic.'})
        self.assertEqual(p.pages[2]['status'],'DECORATIVE_PAGE_CONFIRMED')
        with self.assertRaises(DocumentAIError):r2_parse('report.pdf',raw,decorative_reviews={1:'Not actually decorative'})
        with self.assertRaises(DocumentAIError):r2_parse('report.pdf',raw,decorative_reviews={2:'Already blank'})

    def test_html_preserves_div_table_and_alt_text(self):
        raw=b'<html><body><h1>Report</h1><div>Unnamed workflow <span>will launch</span></div><table><tr><th>Time</th><td>20%</td></tr></table><img alt="Chart description"><script>not source prose</script></body></html>'
        p=r2_parse('a.html',raw);all_text=' '.join(b.text for b in p.blocks)
        for text in ('Report','Unnamed workflow','will launch','Time','20%','Chart description'):self.assertIn(text,all_text)
        self.assertNotIn('not source prose',all_text)
        self.assertTrue(any(b.kind=='table_cell' and 'cell 2' in b.locator for b in p.blocks))

    def test_all_text_targeted_without_keywords_and_exact_reconstruction(self):
        raw=('Completely unrelated wording. '+('Unknown unbranded workflow will begin. '*1400)).encode()
        parsed,_,_=local(raw);segs=r2_segments(parsed);groups=r2_groups(parsed)
        self.assertEqual(''.join(s['text'] for s in segs),raw.decode())
        self.assertEqual([s['segment_id'] for s in segs],[s['segment_id'] for g in groups for s in g['targets']])
        self.assertGreater(len(groups),1);self.assertTrue(groups[1]['context_before'])

    def test_invalid_utf8_not_replaced_silently(self):
        with self.assertRaises(UnicodeDecodeError):r2_parse('a.txt',b'abc\xff')

    def test_publication_not_fiscal_year(self):
        raw=b'2025 Annual Report\n\nFinancial year 2025.';p=r2_parse('a.txt',raw)
        # Report title verification is specifically PDF. Here verify date guard separately.
        r=row(raw,source_type='ANNUAL_REPORT',fiscal_year=2025,publication_dateline={'block_id':p.blocks[0].block_id,'quote':'2025'})
        with self.assertRaisesRegex(ResearchError,'independently matched'):r2_source_record(p,r)

    def test_dateline_exact_date_and_no_provenance_auto_approval(self):
        raw=b'October 24, 2023\n\n' + PROMISE.encode();p=r2_parse('a.txt',raw)
        src,aa=r2_source_record(p,row(raw,publication_dateline={'block_id':p.blocks[0].block_id,'quote':'October 24, 2023'}))
        self.assertEqual(src.publication.earliest.isoformat(),'2023-10-24');self.assertEqual(src.provenance,'UNVERIFIED')
        self.assertTrue(aa[0].verify(raw,p.blocks[0].text,p.blocks[0].block_id,p.blocks[0].locator))

    def test_reviewed_official_publication_requires_matching_report(self):
        with pymupdf.open() as d:
            p=d.new_page();p.insert_text((50,50),'2025 Annual Report');p.insert_text((50,100),'New investment plans.');raw=d.tobytes()
        parsed,src,_=local(raw,'a.pdf',source_type='ANNUAL_REPORT',fiscal_year=2025)
        self.assertIsNone(src.publication)
        snap=R1ResearchSnapshot(sources=[src],anchors=[],initiatives=[],facts=[],commitments=[],relations=[],searches=[])
        record=b'2025 Annual Report\n\nPublished March 5, 2026';rp=r2_parse('record.txt',record)
        spec=lambda b:{'block_id':b.block_id,'quote':b.text,'start':None}
        args=dict(target_raw=raw,target_filename='a.pdf',target_match=spec(parsed.blocks[0]),record_raw=record,
                  record_filename='record.txt',record_url='https://www.citigroup.com/reports',record_match=spec(rp.blocks[0]),
                  date_span=spec(rp.blocks[1]),date_text='March 5, 2026',reviewer='synthetic reviewer',match_rationale='Test fixture same report title and year.')
        updated,audit=r2_apply_official_publication(snap,**args)
        self.assertEqual(updated.sources[0].publication.earliest.isoformat(),'2026-03-05');self.assertEqual(updated.sources[0].publication_basis,'OFFICIAL_RECORD')
        self.assertIsNone(snap.sources[0].publication);self.assertEqual(audit['record_sha256'],sha256(record))
        with self.assertRaises(ResearchError):r2_apply_official_publication(snap,**{**args,'record_url':'https://example.com/report'})
        with self.assertRaises(ResearchError):r2_apply_official_publication(snap,**{**args,'date_text':'March 6, 2026'})


class StagedExtractionTests(unittest.TestCase):
    def test_discovery_exact_quotes_and_unknown_initiative(self):
        p,s,_=local();g=r2_groups(p)[0];seg=g['targets'][0];cc,aa=r2_validate_discovery(p,g,discovery(g,[[span(seg)]]))
        f,i,r=r2_validate_classification(p,s,g,cc,aa,classify_reply(cc))
        self.assertEqual(f[0].kind,'COMMITMENT');self.assertEqual(i[0].identity_status,'CANDIDATE');self.assertEqual(i[0].label,PROMISE)
        self.assertEqual(r,[]);a=next(iter(aa.values()));self.assertTrue(a.verify(PROMISE.encode(),p.blocks[0].text,p.blocks[0].block_id,p.blocks[0].locator))

    def test_discovery_missing_coverage_rejected(self):
        p,_,_=local();g=r2_groups(p)[0];d=discovery(g);d['reviewed_segment_ids']=[]
        with self.assertRaisesRegex(ResearchError,'coverage'):r2_validate_discovery(p,g,d)

    def test_discovery_invented_quote_and_unknown_segment_rejected(self):
        p,_,_=local();g=r2_groups(p)[0]
        with self.assertRaises(ResearchError):r2_validate_discovery(p,g,discovery(g,[[span(g['targets'][0],'fabricated')]]))
        with self.assertRaises(ResearchError):r2_validate_discovery(p,g,discovery(g,[[{'segment_id':'other','quote':PROMISE,'start':None}]]))

    def test_duplicate_quote_requires_valid_offset(self):
        p,_,_=local(b'The service. The service.');g=r2_groups(p)[0];s=g['targets'][0]
        with self.assertRaises(ResearchError):r2_validate_discovery(p,g,discovery(g,[[span(s,'The service.')]]))
        _,a=r2_validate_discovery(p,g,discovery(g,[[span(s,'The service.',13)]]));self.assertEqual(next(iter(a.values())).start,13)

    def test_unique_exact_quote_corrects_offset_but_not_wrong_segment(self):
        p,_,_=local(b'Prefix exact phrase.');g=r2_groups(p)[0];seg=g['targets'][0]
        _,a=r2_validate_discovery(p,g,discovery(g,[[span(seg,'exact phrase',30)]]))
        self.assertEqual(next(iter(a.values())).start,7)
        for q,off in [('fabricated',7),('exact phrase',True)]:
            with self.assertRaises(ResearchError):r2_validate_discovery(p,g,discovery(g,[[span(seg,q,off)]]))

    def test_overlapping_repeated_quote_needs_disambiguation(self):
        p,_,_=local(b'ababa');g=r2_groups(p)[0];seg=g['targets'][0]
        for off in (None,1):
            with self.assertRaises(ResearchError):r2_validate_discovery(p,g,discovery(g,[[span(seg,'aba',off)]]))
        _,a=r2_validate_discovery(p,g,discovery(g,[[span(seg,'aba',2)]]))
        self.assertEqual(next(iter(a.values())).start,2)

    def test_classification_payload_binds_own_evidence_and_rejects_neighbor_metric(self):
        from extraction import r2_payload
        p,s,_=local(b'Atlas reached 70% of clients.\n\nSearch surpassed 18 million searches.')
        g=r2_groups(p)[0];cc,aa=r2_validate_discovery(p,g,discovery(g,[[span(seg)] for seg in g['targets']]))
        self.assertEqual(len(cc),2)
        payload=r2_payload('classify',s,g,candidates=cc,anchors=aa)
        for c in payload['candidates']:
            self.assertEqual([a['anchor_id'] for a in c['evidence']],c['anchor_ids'])
        reply=classify_reply(cc,'ADOPTION','OBSERVED')
        reply['decisions'][0]['fact']['metric_value']='18 million searches'
        with self.assertRaisesRegex(ResearchError,'metric_value'):r2_validate_classification(p,s,g,cc,aa,reply)

    def test_non_value_neutral_is_inapplicable_not_an_outcome(self):
        p,s,_=local(b'Atlas reached 70% of clients.');g=r2_groups(p)[0];cc,aa=r2_validate_discovery(p,g,discovery(g,[[span(g['targets'][0])]]))
        reply=classify_reply(cc,'ADOPTION','OBSERVED',value_direction='NEUTRAL')
        f,_,_=r2_validate_classification(p,s,g,cc,aa,reply)
        self.assertEqual(f[0].value_direction,'UNKNOWN');self.assertEqual(f[0].direction_anchor_ids,[])
        self.assertEqual(reply['decisions'][0]['fact']['value_direction'],'NEUTRAL')
        with self.assertRaises(ValueError):r2_validate_classification(p,s,g,cc,aa,classify_reply(cc,'ADOPTION','OBSERVED',value_direction='POSITIVE'))

    def test_context_cannot_be_independent_target(self):
        p,_,_=local(('x '*14000).encode());g=r2_groups(p)[1];ctx=g['context_before'][-1]
        with self.assertRaisesRegex(ResearchError,'target partition'):r2_validate_discovery(p,g,discovery(g,[[span(ctx)]]))

    def test_classification_requires_every_candidate(self):
        p,s,_=local();g=r2_groups(p)[0];cc,aa=r2_validate_discovery(p,g,discovery(g,[[span(g['targets'][0])]]))
        with self.assertRaisesRegex(ResearchError,'every discovery candidate'):r2_validate_classification(p,s,g,cc,aa,{'decisions':[]})
        rejected={'decisions':[{'candidate_id':cc[0]['candidate_id'],'decision':'REJECTED','rationale':'Not an investment disclosure.','fact':None}]}
        f,i,r=r2_validate_classification(p,s,g,cc,aa,rejected);self.assertEqual(f,[]);self.assertEqual(len(r),1)

    def test_unresolved_or_third_party_not_bank_commitment(self):
        p,s,_=local();g=r2_groups(p)[0];cc,aa=r2_validate_discovery(p,g,discovery(g,[[span(g['targets'][0])]]))
        for actor in ('THIRD_PARTY','UNRESOLVED'):
            with self.assertRaisesRegex(ResearchError,'issuer fact'):r2_validate_classification(p,s,g,cc,aa,classify_reply(cc,issuer_attribution=actor))

    def test_projected_value_cannot_be_observed(self):
        p,s,_=local(PROJECTED.encode());g=r2_groups(p)[0];cc,aa=r2_validate_discovery(p,g,discovery(g,[[span(g['targets'][0])]]))
        with self.assertRaises(ResearchError):r2_validate_classification(p,s,g,cc,aa,classify_reply(cc,'OPERATIONAL_VALUE','OBSERVED',value_direction='POSITIVE'))

    def test_metric_grounding_and_positive_observed_fact(self):
        p,s,_=local(VALUE.encode());g=r2_groups(p)[0];cc,aa=r2_validate_discovery(p,g,discovery(g,[[span(g['targets'][0])]]))
        with self.assertRaisesRegex(ResearchError,'metric_value'):r2_validate_classification(p,s,g,cc,aa,classify_reply(cc,'OPERATIONAL_VALUE','OBSERVED',metric_name='processing time',metric_value='90%',value_direction='POSITIVE'))
        f,_,_=r2_validate_classification(p,s,g,cc,aa,classify_reply(cc,'OPERATIONAL_VALUE','OBSERVED',metric_name='processing time',metric_value='20%',value_direction='POSITIVE'))
        self.assertEqual(f[0].value_direction,'POSITIVE');self.assertEqual(f[0].metric_value,'20%')

    def test_coding_uses_only_baseline_and_date_range(self):
        p,s,_=local();g=r2_groups(p)[0];cc,aa=r2_validate_discovery(p,g,discovery(g,[[span(g['targets'][0])]]));facts,_,_=r2_validate_classification(p,s,g,cc,aa,classify_reply(cc))
        f=facts[0];aid=f.anchor_ids[0];rep=coding_reply(facts,delivery_timeframe='second half of 2027',field_anchor_ids={'scope_type':[aid],'delivery_timeframe':[aid]})
        commitments=r2_validate_coding(facts,aa,rep);self.assertEqual(commitments[0].delivery_period.earliest.isoformat(),'2027-07-01');self.assertEqual(commitments[0].review_status,'CANDIDATE')
        rep['commitments'][0]['coding']['governance']['anchor_ids']=['later-doc-anchor']
        with self.assertRaises(ValueError):r2_validate_coding(facts,aa,rep)

    def test_coding_cannot_declare_absence_from_short_excerpt(self):
        p,s,_=local();g=r2_groups(p)[0];cc,aa=r2_validate_discovery(p,g,discovery(g,[[span(g['targets'][0])]]));facts,_,_=r2_validate_classification(p,s,g,cc,aa,classify_reply(cc))
        rep=coding_reply(facts);rep['commitments'][0]['coding']['governance'].update(value=0,status='NOT_STATED')
        with self.assertRaisesRegex(ResearchError,'complete baseline review'):r2_validate_coding(facts,aa,rep)


class StagedWorkerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        (self.root/'data').mkdir();(self.root/'docs').mkdir();self.calls=[]
    def prepare(self,text=PROMISE,extra=None):
        rows=[]
        for i,t in enumerate([text]+([extra] if extra else [])):
            p=self.root/'data'/f'{i}.txt';raw=t.encode();p.write_bytes(raw);rows.append(row(raw,p.relative_to(self.root).as_posix(),issuer_id='Citi' if i==0 else 'Wells_Fargo'))
        (self.root/'docs/source_registry.json').write_text(json.dumps({'version':'r2-source-registry-1','sources':rows}),encoding='utf8')
        return r2_create_job(root=self.root)['job_id']
    def factory(self,model):
        outer=self
        class Fake:
            def extract_stage(self,stage,payload):
                outer.calls.append((stage,payload))
                if stage=='discover':return discovery(payload,[[span(s)] for s in payload['targets'] if 'will introduce' in s['text']])
                if stage=='classify':return classify_reply(payload['candidates'])
                facts=[__import__('models').R1Fact.model_validate(f) for f in payload['commitment_facts']]
                return coding_reply(facts)
        return Fake()
    def folder(self,j):return self.root/'output/jobs'/j
    def test_prepare_no_paid_and_resume_between_stages(self):
        j=self.prepare();self.assertEqual(r2_job_status(j,root=self.root)['api_attempts'],0)
        x=r2_run_job(j,root=self.root,authorize_calls=0,extractor_factory=self.factory);self.assertEqual(x['status'],'PAUSED');self.assertEqual(self.calls,[])
        x=r2_run_job(j,root=self.root,authorize_calls=1,extractor_factory=self.factory);self.assertEqual(x['status'],'PAUSED');self.assertEqual([a[0] for a in self.calls],['discover'])
        x=r2_run_job(j,root=self.root,authorize_calls=2,extractor_factory=self.factory);self.assertEqual(x['status'],'PRELIMINARY');self.assertEqual(x['api_attempts'],3)
        self.assertEqual([a[0] for a in self.calls],['discover','classify','code'])
        snap=R1ResearchSnapshot.model_validate_json((self.folder(j)/'research_snapshot.json').read_text());self.assertEqual(len(snap.commitments),1);self.assertEqual(snap.commitments[0].review_status,'CANDIDATE');self.assertEqual(snap.relations,[])
        self.assertEqual(r2_run_job(j,root=self.root,authorize_calls=100,extractor_factory=self.factory)['api_attempts'],3)

    def test_empty_discovery_does_not_pay_for_empty_downstream(self):
        j=self.prepare('Unrelated disclosure.');x=r2_run_job(j,root=self.root,authorize_calls=1,extractor_factory=self.factory)
        self.assertEqual(x['status'],'PRELIMINARY');self.assertEqual(x['facts'],0);self.assertEqual(len(self.calls),1)

    def test_original_hash_change_stops_before_api(self):
        j=self.prepare();(self.root/'data/0.txt').write_text('altered',encoding='utf8')
        with self.assertRaises(AppError):r2_run_job(j,root=self.root,authorize_calls=1,extractor_factory=self.factory)
        self.assertEqual(self.calls,[])

    def test_corrupted_source_cache_stops_before_api(self):
        j=self.prepare();p=next((self.folder(j)/'sources').glob('*.gz'));p.write_bytes(b'altered')
        with self.assertRaises(AppError):r2_run_job(j,root=self.root,authorize_calls=1,extractor_factory=self.factory)
        self.assertEqual(self.calls,[])

    def test_invalid_response_debits_attempt_and_not_checkpointed(self):
        j=self.prepare()
        class Bad:
            def extract_stage(self,stage,payload):return {'reviewed_segment_ids':[],'candidates':[]}
        with self.assertRaises(ResearchError):r2_run_job(j,root=self.root,authorize_calls=1,extractor_factory=lambda _:Bad())
        self.assertEqual(r2_job_status(j,root=self.root)['api_attempts'],1);self.assertEqual(list((self.folder(j)/'checkpoints').glob('*')),[])
        self.assertEqual(r2_run_job(j,root=self.root,authorize_calls=3,extractor_factory=self.factory)['api_attempts'],4)

    def test_explicit_output_limit_subdivides_and_resumes_without_dropping_text(self):
        j=self.prepare(PROMISE+'\n\n'+PROMISE+' Secondly.');outer=self
        class Limited:
            def extract_stage(self,stage,payload):
                if stage=='discover' and len(payload['targets'])>1:
                    outer.calls.append((stage,payload));raise R2IncompleteOutput('output limit')
                return outer.factory('fake').extract_stage(stage,payload)
        x=r2_run_job(j,root=self.root,authorize_calls=2,extractor_factory=lambda _:Limited());self.assertEqual(x['status'],'PAUSED')
        x=r2_run_job(j,root=self.root,authorize_calls=10,extractor_factory=lambda _:Limited());self.assertEqual(x['status'],'PRELIMINARY');self.assertEqual(x['commitments'],2)
        audit=json.loads((self.folder(j)/'stage_audit.json').read_text());self.assertEqual(audit['groups'][0]['target_segment_ids'],audit['groups'][0]['scanned_segment_ids'])
        self.assertEqual(sum(c['result']=='SPLIT' for c in audit['stage_checkpoints']),1)
        self.assertEqual(sum(1 for stage,p in self.calls if stage=='discover' and len(p['targets'])>1),1)

    def test_invalid_multi_candidate_response_splits_and_resumes(self):
        j=self.prepare(PROMISE+' First.\n\n'+PROMISE+' Second.');outer=self
        class Crossed:
            def extract_stage(self,stage,payload):
                if stage=='classify' and len(payload['candidates'])>1:
                    outer.calls.append((stage,payload));reply=classify_reply(payload['candidates'])
                    reply['decisions'][0]['fact']['metric_value']='unsupported 70%';return reply
                return outer.factory('fake').extract_stage(stage,payload)
        x=r2_run_job(j,root=self.root,authorize_calls=2,extractor_factory=lambda _:Crossed())
        self.assertEqual(x['status'],'PAUSED');self.assertEqual(x['api_attempts'],2)
        p=next((self.folder(j)/'checkpoints').glob('*.classify.json'));original=p.read_bytes()
        x=r2_run_job(j,root=self.root,authorize_calls=8,extractor_factory=lambda _:Crossed())
        self.assertEqual(x['status'],'PRELIMINARY');self.assertEqual(x['commitments'],2)
        self.assertEqual(sum(1 for stage,p in self.calls if stage=='classify' and len(p['candidates'])>1),1)
        self.assertEqual(p.read_bytes(),original)
        audit=json.loads((self.folder(j)/'stage_audit.json').read_text())
        self.assertTrue(any(c.get('result')=='PARTIAL_VALIDATED' for c in audit['stage_checkpoints']));self.assertEqual([len(p['candidates']) for stage,p in self.calls if stage=='classify'],[2,1])

    def test_invalid_single_candidate_does_not_silently_drop_fact(self):
        j=self.prepare(PROMISE+' First.',PROMISE+' Second.');outer=self
        class Bad:
            def extract_stage(self,stage,payload):
                if stage=='classify' and payload['issuer_id']=='Citi':return classify_reply(payload['candidates'],metric_value='unsupported')
                return outer.factory('fake').extract_stage(stage,payload)
        x=r2_run_job(j,root=self.root,authorize_calls=10,extractor_factory=lambda _:Bad())
        self.assertEqual(x['status'],'PRELIMINARY');self.assertEqual(x['commitments'],1);self.assertEqual(x['validation_failure_count'],1)
        audit=json.loads((self.folder(j)/'stage_audit.json').read_text());self.assertEqual(len(audit['validation_failures']),1)
        self.assertIn('VALIDATION_FAILED',audit['groups'][0]['rejected_candidates'][0]['rationale'])
        from analytics import r4_load_evidence
        snap=R1ResearchSnapshot.model_validate_json((self.folder(j)/'research_snapshot.json').read_text())
        e=r4_load_evidence(snap,[(self.root,j)],[],registry_root=self.root)
        self.assertEqual(sum(bool(x['validation_failures']) for x in e['scans'].values()),1)
        self.assertEqual(len(list((self.folder(j)/'rejected_responses').glob('*.json'))),1)

    def test_coding_failure_preserves_fact_and_other_document(self):
        j=self.prepare(PROMISE+' First.',PROMISE+' Second.');outer=self
        class Bad:
            def extract_stage(self,stage,payload):
                if stage=='code' and payload['commitment_facts'][0]['issuer_id']=='Citi':return {'commitments':[]}
                return outer.factory('fake').extract_stage(stage,payload)
        x=r2_run_job(j,root=self.root,authorize_calls=3,extractor_factory=lambda _:Bad())
        self.assertEqual(x['status'],'PAUSED');self.assertTrue((self.folder(j)/'partial_snapshot.json').exists())
        x=r2_run_job(j,root=self.root,authorize_calls=3,extractor_factory=lambda _:Bad())
        self.assertEqual(x['status'],'PRELIMINARY');self.assertEqual(x['facts'],2);self.assertEqual(x['commitments'],1);self.assertEqual(x['validation_failure_count'],1)
        self.assertEqual(x['api_attempts'],6);self.assertFalse((self.folder(j)/'partial_snapshot.json').exists())

    def test_dense_candidates_are_batched_not_truncated(self):
        j=self.prepare('\n\n'.join(PROMISE+' Item '+str(i) for i in range(13)))
        x=r2_run_job(j,root=self.root,authorize_calls=20,extractor_factory=self.factory);self.assertEqual(x['commitments'],13)
        self.assertTrue(all(len(p['candidates'])<=R2_CLASSIFY_BATCH for stage,p in self.calls if stage=='classify'))
        self.assertTrue(all(len(p['commitment_facts'])<=R2_CODING_BATCH for stage,p in self.calls if stage=='code'))

    def test_document_boundaries_and_no_cross_document_coding(self):
        j=self.prepare(PROMISE,PROMISE+' Separate issuer.');x=r2_run_job(j,root=self.root,authorize_calls=6,extractor_factory=self.factory)
        self.assertEqual(x['commitments'],2);snap=R1ResearchSnapshot.model_validate_json((self.folder(j)/'research_snapshot.json').read_text())
        self.assertEqual({f.issuer_id for f in snap.facts},{'Citi','Wells_Fargo'})
        for stage,p in self.calls:
            if stage=='code':self.assertEqual(len({a['file_sha256'] for a in p['anchors']}),1)

    def test_registry_missing_original_not_a_pass(self):
        j=self.prepare();(self.root/'data/extra.txt').write_text('different content',encoding='utf8')
        with self.assertRaisesRegex(ResearchError,'does not cover'):r2_registry(self.root)

    def test_changed_checkpoint_rejected_before_new_calls(self):
        j=self.prepare();r2_run_job(j,root=self.root,authorize_calls=1,extractor_factory=self.factory)
        p=next((self.folder(j)/'checkpoints').glob('*.json'));d=json.loads(p.read_text());d['response']['candidates']=[];p.write_text(json.dumps(d),encoding='utf8')
        before=len(self.calls)
        with self.assertRaises(AppError):r2_run_job(j,root=self.root,authorize_calls=2,extractor_factory=self.factory)
        self.assertEqual(len(self.calls),before)
