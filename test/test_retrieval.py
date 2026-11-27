"""Offline R3 tests; no network, real model weights, or paid API required."""
import json
from datetime import date
from pathlib import Path
import tempfile
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from models import R1ResearchSnapshot, sha256, R1_CODING_VALUES
from retrieval import (bm25, cosine, match_candidates, merge_snapshots, validate_assessment, assess_pair,
    resolve_reviewed_identity, official_url, OfficialClient, filing_rows, sec_inventory, filing_exhibits,
    site_links, acquire, prepare_supplements, incomplete_search, model_assess, apply_reviewed_date, collect_annual_date_candidates, fetch_publication_record)
from extraction import r2_apply_official_publication
from sources import r2_parse

ISSUER='Citi';CIK='0000831001';ACC='0000831001-25-000001';FOLDER='https://www.sec.gov/Archives/edgar/data/831001/000083100125000001/'
SUB='https://data.sec.gov/submissions/CIK0000831001.json'

def snapshot():
    texts=['We will launch a digital workflow for commercial customers.', 'A new electronic service cut processing time for business clients.', 'Citi expanded a separate consumer card service.', 'Another bank reported automation.']
    aa=[];ss=[];ii=[];ff=[]
    for i,t in enumerate(texts):
        issuer=ISSUER if i<3 else 'Wells_Fargo';aid=f'a{i}';h=sha256(t);d=f'202{3+i%3}-01-01';aa.append(dict(anchor_id=aid,file_sha256=h,block_id=aid,locator='P1',block_sha256=h,start=0,end=len(t),quote=t));ss.append(dict(file_sha256=h,issuer_id=issuer,source_type='PRESS_RELEASE',publication=dict(earliest=d,latest=d,anchor_ids=[aid]),publication_basis='SOURCE_DATELINE'));ii.append(dict(initiative_id=f'i{i}',issuer_id=issuer,label=t,anchor_ids=[aid]));ff.append(dict(fact_id=f'f{i}',issuer_id=issuer,initiative_id=f'i{i}',kind='COMMITMENT' if not i else 'DEPLOYMENT',modality='PROSPECTIVE' if not i else 'OBSERVED',anchor_ids=[aid]))
    coding={k:dict(value=None,status='UNASSESSABLE',rationale='Not enough context',anchor_ids=['a0']) for k in R1_CODING_VALUES}
    return R1ResearchSnapshot(sources=ss,anchors=aa,initiatives=ii,facts=ff,commitments=[dict(commitment_id='c0',issuer_id=ISSUER,initiative_id='i0',origin_fact_ids=['f0'],baseline_anchor_ids=['a0'],scope_type='DIGITAL',field_anchor_ids={'scope_type':['a0']},coding=coding)],relations=[],searches=[])

class FakeEncoder:
    fingerprint='test-only'
    def encode(self,texts):return [[1.,0.],[1.,0.],[0.,1.]]

class FakeHTTP:
    def __init__(self,raw,root,budget=100):self.raw=raw;self.store=Path(root);self.store.mkdir(exist_ok=True);self.events=[];self.attempts=0;self.budget=budget;self.cached={}
    def get(self,url):
        if url in self.cached:return self.cached[url]
        if self.attempts>=self.budget:raise RuntimeError('HTTP_BUDGET_EXHAUSTED')
        self.attempts+=1
        if url not in self.raw:self.events.append({'url':url,'status':'HTTP_404'});raise RuntimeError('missing fixture')
        raw=self.raw[url];h=sha256(raw);(self.store/h).write_bytes(raw);info={'url':url,'status':'OK','sha256':h};self.events.append(info);self.cached[url]=(raw,info);return self.cached[url]

def filing_fixture():
    recent={'accessionNumber':[ACC],'filingDate':['2025-03-01'],'form':['ARS'],'primaryDocument':['annual.pdf'],'reportDate':['2024-12-31']}
    raw={SUB:json.dumps({'cik':831001,'filings':{'recent':recent,'files':[]}}).encode(),FOLDER+ACC+'-index.htm':b'<html><table class="tableFile"><tr><td>1</td><td>Exhibit</td><td><a href="ex99.htm">ex99</a></td><td>EX-99.1</td></tr></table></html>',FOLDER+'annual.pdf':b'%PDF-1.7\n synthetic only',FOLDER+'ex99.htm':b'<html><body><p>Our new electronic service launched.</p></body></html>'}
    return raw

class RetrievalTests(unittest.TestCase):
    def test_bm25(self):self.assertGreater(bm25('workflow',['digital workflow','separate card'])[0],0)
    def test_cosine(self):
        self.assertAlmostEqual(cosine([1.,0.],[1.,0.]),1)
        with self.assertRaises(ValueError):cosine([float('nan')],[1.])
    def test_hybrid_all_candidates_and_no_approvals(self):
        r=match_candidates(snapshot(),'c0',FakeEncoder());self.assertEqual(r['method'],'BM25+COSINE_RRF');self.assertEqual(r['candidate_count'],2);self.assertEqual(r['candidates'][0]['fact_id'],'f1');self.assertTrue(all(x['relation']['review']=='PENDING' for x in r['candidates']))
    def test_bm25_fallback_explicit(self):self.assertEqual(match_candidates(snapshot(),'c0')['method'],'BM25_ONLY_EXPLICIT')
    def test_snapshot_exact_merge(self):
        s=snapshot();self.assertEqual(merge_snapshots([s,s]),s)
        d=s.model_dump(mode='json');d['initiatives'][0]['label']='different';
        with self.assertRaises(ValueError):merge_snapshots([s,R1ResearchSnapshot.model_validate(d)])
    def test_assess_exact_both_sides(self):
        d=dict(identity='SAME',scope='DIRECT',attribution='EXPLICIT',rationale='Candidate only',anchor_ids=['a0','a1']);s=snapshot();r=assess_pair(s,'c0','f1',lambda p:d);self.assertEqual(r.review,'PENDING')
        with self.assertRaises(ValueError):validate_assessment(s,'c0','f1',{**d,'anchor_ids':['a1']})
        with self.assertRaises(ValueError):validate_assessment(s,'c0','f3',d)
    def test_assess_parent_not_direct(self):
        with self.assertRaises(ValueError):validate_assessment(snapshot(),'c0','f1',dict(identity='RELATED',scope='DIRECT',attribution='EXPLICIT',rationale='Wrong',anchor_ids=['a0','a1']))
    def test_identity_explicit_merge_preserves_facts(self):
        s=snapshot();r,a=resolve_reviewed_identity(s,'i0','i1',decision='SAME',anchor_ids=['a0','a1'],reviewer='test',rationale='synthetic');self.assertEqual(r.facts[1].initiative_id,'i0');self.assertEqual(len(r.facts),len(s.facts));self.assertEqual(len(r.commitments),len(s.commitments));self.assertEqual(a['formal_approvals'],0)
    def test_identity_parent_remains_distinct(self):
        r,_=resolve_reviewed_identity(snapshot(),'i0','i1',decision='PARENT_CHILD',anchor_ids=['a0','a1'],reviewer='test',rationale='synthetic');self.assertEqual(r.initiatives[1].parent_initiative_id,'i0');self.assertEqual(r.facts[1].initiative_id,'i1')
    def test_identity_cross_bank_rejected(self):
        with self.assertRaises(ValueError):resolve_reviewed_identity(snapshot(),'i0','i3',decision='SAME',anchor_ids=['a0','a3'],reviewer='test',rationale='synthetic')
    def test_url_allowlist(self):
        self.assertEqual(official_url(FOLDER+'annual.pdf',ISSUER),FOLDER+'annual.pdf')
        for u in ['https://citi.com.evil.example/a','http://citi.com/','https://citi.com:444/','https://citi.com@evil.example/','https://www.sec.gov/Archives/edgar/data/72971/a','https://data.sec.gov/submissions/CIK0000072971.json']:
            with self.subTest(u=u),self.assertRaises(ValueError):official_url(u,ISSUER)
    def test_invalid_contact_budget(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):OfficialClient(ISSUER,'no email',10,d)
            with self.assertRaises(ValueError):OfficialClient(ISSUER,'test@example.com',0,d)
    def test_sec_column_length(self):
        with self.assertRaises(ValueError):filing_rows({'form':[]})
    def test_sec_inventory_and_exhibits(self):
        with tempfile.TemporaryDirectory() as d:
            f=FakeHTTP(filing_fixture(),d);rows,_,errors=sec_inventory(f,ISSUER,date(2025,1,1),date(2025,12,31));self.assertEqual(len(rows),1);self.assertFalse(errors);self.assertEqual(filing_exhibits(f.raw[rows[0]['index_url']],rows[0],ISSUER),[FOLDER+'ex99.htm'])
    def test_sec_history_includes_overlapping_archive(self):
        with tempfile.TemporaryDirectory() as d:
            raw=filing_fixture();obj=json.loads(raw[SUB]);past=obj['filings']['recent'];name='CIK0000831001-submissions-001.json';obj['filings']['recent']={k:[] for k in past};obj['filings']['files']=[{'name':name,'filingFrom':'2024-01-01','filingTo':'2025-05-01'}];raw[SUB]=json.dumps(obj).encode();raw['https://data.sec.gov/submissions/'+name]=json.dumps(past).encode();rows,_,err=sec_inventory(FakeHTTP(raw,d),ISSUER,date(2025,1,1),date(2025,12,31));self.assertEqual(len(rows),1);self.assertFalse(err)
    def test_site_links_never_off_domain(self):
        x=site_links(b'<a href="https://evil.example/file.pdf">bad</a><a href="/global/news/press-release/2025/x">good</a>','https://www.citigroup.com/global/investors',ISSUER);self.assertEqual(len(x),1)
    def test_acquisition_exact_hash_date_and_incomplete(self):
        with tempfile.TemporaryDirectory() as d:
            raw=filing_fixture();r=acquire(FakeHTTP(raw,d),ISSUER,date(2025,1,1),date(2025,12,31),'electronic service',[sha256(raw[FOLDER+'annual.pdf'])]);self.assertEqual(r['search_status'],'SEARCH_INCOMPLETE');self.assertFalse(r['inventory_complete']);self.assertTrue(r['date_candidates'][0]['exact_local_hash_match']);self.assertEqual(r['date_candidates'][0]['date_kind'],'SEC_FILING_DATE_NOT_ISSUER_PUBLICATION');self.assertEqual(len(r['downloaded']),1);self.assertEqual(r['api_calls'],0)
    def test_annual_date_probe_without_snapshot(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'docs').mkdir();(root/'data').mkdir();raw=filing_fixture();pdf=raw[FOLDER+'annual.pdf'];(root/'data/annual.pdf').write_bytes(pdf)
            (root/'docs/source_registry.json').write_text(json.dumps({'version':'r2-source-registry-1','sources':[{'path':'data/annual.pdf','issuer_id':ISSUER,'source_type':'ANNUAL_REPORT','file_sha256':sha256(pdf),'source_url':None,'fiscal_year':2024,'decorative_reviews':{},'publication_dateline':None}]}))
            r=collect_annual_date_candidates(FakeHTTP(raw,root/'raw'),root,ISSUER,date(2025,1,1),date(2025,12,31))
            self.assertTrue(r['date_candidates'][0]['exact_local_hash_match']);self.assertEqual(r['publication_dates_resolved'],0);self.assertEqual(r['publication_dates_unresolved'],1)
    def test_publication_record_acquisition_exposes_anchors(self):
        with tempfile.TemporaryDirectory() as d:
            url='https://www.citigroup.com/global/investors/release';raw=b'<html><body><p>2024 Annual Report published March 1, 2025.</p></body></html>'
            r=fetch_publication_record(FakeHTTP({url:raw},d),ISSUER,url)
            self.assertEqual(r['record_sha256'],sha256(raw));self.assertTrue(r['anchor_candidates']);self.assertEqual(r['publication_dates_resolved'],0)
    def test_budget_preserves_deferred(self):
        with tempfile.TemporaryDirectory() as d:
            r=acquire(FakeHTTP(filing_fixture(),d,budget=1),ISSUER,date(2025,1,1),date(2025,12,31),'anything');self.assertEqual(r['http_attempts'],1);self.assertTrue(r['deferred_urls']);self.assertTrue(r['deferred_filing_indexes']);self.assertFalse(r['inventory_complete'])
    def test_prepare_supplement_real_r2_no_paid(self):
        with tempfile.TemporaryDirectory() as d:
            case=Path(d);raw=filing_fixture();r=acquire(FakeHTTP(raw,case/'raw'),ISSUER,date(2025,1,1),date(2025,12,31),'electronic service',[sha256(raw[FOLDER+'annual.pdf'])]);(case/'search.json').write_text(json.dumps(r));res=prepare_supplements(case);self.assertEqual(res['documents'],1);self.assertEqual(res['api_attempts'],0);self.assertTrue((case/'workspace/registry.json').exists());self.assertFalse((case/'workspace/output/research.sqlite3').exists())
    def test_tampered_supplement_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            case=Path(d);raw=filing_fixture();r=acquire(FakeHTTP(raw,case/'raw'),ISSUER,date(2025,1,1),date(2025,12,31),'electronic service',[sha256(raw[FOLDER+'annual.pdf'])]);(case/'search.json').write_text(json.dumps(r));(case/'raw'/r['downloaded'][0]['sha256']).write_bytes(b'changed')
            with self.assertRaises(ValueError):prepare_supplements(case)
    def test_incomplete_search_contract_never_zero(self):
        from analytics import r1_outcome
        s=snapshot();search=incomplete_search(s,'c0',{'issuer_id':ISSUER},date(2023,1,1),date(2024,1,1),date(2025,1,1));d=s.model_dump(mode='json');d['searches']=[search.model_dump(mode='json')];r=r1_outcome(R1ResearchSnapshot.model_validate(d),'c0');self.assertIsNone(r['positive_value_signal']);self.assertFalse(r['coverage_complete'])
    def test_paid_assessment_requires_authorization(self):
        with tempfile.TemporaryDirectory() as d,patch.dict(sys.modules, {'openai':SimpleNamespace(OpenAI=lambda *a, **k: (_ for _ in ()).throw(AssertionError('paid client forbidden')))}):
            with self.assertRaises(ValueError):model_assess(snapshot(),'c0','f1',model='test',authorize_calls=0,out=d)
    def test_date_record_must_have_acquisition_log(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);(p/'search.json').write_text(json.dumps({'issuer_id':ISSUER,'http_events':[]}));
            with self.assertRaises(ValueError):apply_reviewed_date(snapshot(),p,{'record_sha256':'a'*64,'record_url':'https://www.citigroup.com/global/investors'})



class DynamicRetrievalTests(unittest.TestCase):
    SHELL=b'<html><body><div id="root"></div><noscript>You need to enable JavaScript to run this app.</noscript><script src="/main.js"></script></body></html>'
    INDEX='https://newsroom.bankofamerica.com/content/newsroom/press-releases'
    ARTICLE=INDEX+'/2025/03/example'
    ARTICLE_HTML=b'<html><body><main><h1>Example public release</h1><p>This illustrative public release contains substantive body text about the company and its digital systems, for a synthetic regression test only.</p></main></body></html>'

    def test_shell_not_an_ordinary_document(self):
        from retrieval import javascript_shell,get_public_document
        self.assertTrue(javascript_shell(self.SHELL));self.assertFalse(javascript_shell(self.ARTICLE_HTML))
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(RuntimeError,'JavaScript shell'):get_public_document(FakeHTTP({self.INDEX:self.SHELL},d),self.INDEX)

    def test_static_first_and_rendered_cache(self):
        from retrieval import OfficialClient,get_public_document
        with tempfile.TemporaryDirectory() as d:
            c=OfficialClient('Bank_of_America','test@example.com',50,d)
            receipts={self.INDEX:(self.SHELL,{'url':self.INDEX,'sha256':sha256(self.SHELL)}),self.ARTICLE:(self.ARTICLE_HTML,{'url':self.ARTICLE,'sha256':sha256(self.ARTICLE_HTML)})}
            rendered=(b'<html><body><a href="'+self.ARTICLE.encode()+b'">Example public release</a></body></html>',{'url':self.INDEX,'transport':'browser_rendered_derived'})
            with patch.object(c,'get',side_effect=lambda u:receipts[u]),patch('retrieval.render_public_page',return_value=rendered) as render:
                self.assertEqual(get_public_document(c,self.ARTICLE),receipts[self.ARTICLE]);render.assert_not_called()
                self.assertEqual(get_public_document(c,self.INDEX),rendered);self.assertEqual(get_public_document(c,self.INDEX),rendered);render.assert_called_once()

    def test_browser_scope_only_observed_initialization_post(self):
        from retrieval import browser_request_allowed
        host='newsroom.bankofamerica.com';issuer='Bank_of_America';init='https://'+host+'/api/newsroomx-api-dlvy/newsroom/api/auth/token?published=true'
        self.assertTrue(browser_request_allowed('POST',init,'xhr',issuer,host))
        for method,url,kind in [('POST',init.replace('true','false'),'xhr'),('POST',self.INDEX,'xhr'),('GET','https://evil.example/x','script'),('GET','https://investor.bankofamerica.com/x','document'),('GET',self.INDEX,'image'),('PUT',self.INDEX,'xhr')]:
            self.assertFalse(browser_request_allowed(method,url,kind,issuer,host))
        self.assertTrue(browser_request_allowed('GET',self.ARTICLE,'document',issuer,host))
        self.assertTrue(browser_request_allowed('GET','https://www.citigroup.com/main.js','script','Citi','www.citigroup.com'))

    def test_sanitized_capture_and_article_guard(self):
        from retrieval import sanitized_render,check_rendered_article,article_candidates
        raw=self.ARTICLE_HTML.replace(b'</body>',b'<script>privateToken</script><form><input value="privateValue"/></form><a href="/content/newsroom/press-releases/2025/03/example?token=privateKey" onclick="privateHandler()">Example public release</a></body>')
        cleaned=sanitized_render(raw)
        for secret in (b'privateToken',b'privateValue',b'privateKey',b'privateHandler'):self.assertNotIn(secret,cleaned)
        self.assertEqual(check_rendered_article(cleaned,'Example public release')['substantive_paragraphs'],1)
        self.assertEqual(len(article_candidates(site_links(cleaned,self.INDEX,'Bank_of_America'))),1)
        with self.assertRaisesRegex(RuntimeError,'not verified'):check_rendered_article(cleaned,'Unrelated event')
        with self.assertRaisesRegex(RuntimeError,'not verified'):check_rendered_article(b'<html><h1>Example public release</h1><nav><p>'+b'word '*50+b'</p></nav></html>','Example public release')

    def test_contact_setting_priority(self):
        from retrieval import configured_sec_contact
        import os
        with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,{},clear=True):
            root=Path(d);(root/'.env').write_text('SEC_CONTACT_EMAIL=local@example.com\n',encoding='utf8')
            self.assertEqual(configured_sec_contact(root=root),'local@example.com')
            os.environ['SEC_CONTACT_EMAIL']='environment@example.com'
            self.assertEqual(configured_sec_contact(root=root),'environment@example.com')
            self.assertEqual(configured_sec_contact('explicit@example.com',root),'explicit@example.com')

    def test_embedding_windows_never_exceed_limit(self):
        from retrieval import LocalEmbedding
        import numpy as np
        class Tokenizer:
            def num_special_tokens_to_add(self,pair=False):return 2
            def encode(self,text,add_special_tokens=False,**kw):return [ord(c) for c in text]+([1,2] if add_special_tokens else [])
            def decode(self,ids,**kw):return ''.join(map(chr,ids))
        class Model:
            tokenizer=Tokenizer();max_seq_length=64
            def encode(self,parts,**kw):
                assert all(len(self.tokenizer.encode(t,add_special_tokens=True))<=self.max_seq_length for t in parts)
                assert any('END' in p for p in parts)
                return np.ones((len(parts),3))
        enc=LocalEmbedding.__new__(LocalEmbedding);enc.model=Model()
        self.assertEqual(len(enc.encode(['START'+'x'*1800+'END'])),1)
        self.assertEqual(enc.encode([]),[])

if __name__=='__main__':unittest.main()
