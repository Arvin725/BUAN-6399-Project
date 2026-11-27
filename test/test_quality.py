"""R6 contract tests: no network, no paid model, independent source review guards."""
import copy,json,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from models import sha256
from quality import *
from test_extraction import row
from sources import r2_parse

class QualityContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);(self.root/'docs').mkdir();(self.root/'data').mkdir()
        self.text='We will introduce a digital review tool.';self.value='The digital review tool reduced processing time by 20%.'
        raw=('<html><p>'+self.text+'</p><p>'+self.value+'</p></html>').encode();self.h=sha256(raw);(self.root/'data/test.html').write_bytes(raw)
        self.r=row(raw,'data/test.html');(self.root/'docs/source_registry.json').write_text(json.dumps({'version':'r2-source-registry-1','sources':[self.r]}),encoding='utf8')
        self.m=manifest(self.root,historical_hashes=[]);self.p=r2_parse('test.html',raw)
        self.f={'id':'a','initiative':'digital review tool','aliases':[],'kind':'COMMITMENT','modality':'PROSPECTIVE','direction':'UNKNOWN','anchors':[{'page':None,'quote':self.text}], 'coding':{k:None for k in CODE},'fields':{k:None for k in FIELDS},'rationale':'Source wording.'}
        self.v={**self.f,'id':'b','kind':'OPERATIONAL_VALUE','modality':'OBSERVED','direction':'POSITIVE','anchors':[{'page':None,'quote':self.value}],'coding':None,'fields':None}
        self.review={'scope_sha256':self.m['sha256'],'split':'HELD_OUT_CANDIDATE','reviewer_id':'A','blind_to_predictions':True,'documents':[{'document_sha256':self.h,'text_review_complete':True,'visual_review_complete':True,'reviewed_pages':[],'notes':'Reviewed complete HTML source and original visuals','facts':[self.f,self.v]}],'pairs_review_complete':True,'pairs':[{'origin':'a','followup':'b','identity':'SAME','direct':True,'rationale':'Fixture same tool.'}]}
    def validated(self):return validate_review(self.root,self.m,self.review)
    def test_scope(self):self.assertEqual(len(selected(self.m,'HELD_OUT_CANDIDATE')),1)
    def test_scope_tamper(self):
        x=copy.deepcopy(self.m);x['documents'][0]['split']='DEVELOPMENT'
        with self.assertRaises(ValueError):selected(x,'DEVELOPMENT')
    def test_review(self):self.assertEqual(len(self.validated()),2)
    def test_quote_fabrication(self):
        self.f['anchors'][0]['quote']='The bank has saved one billion dollars.'
        with self.assertRaisesRegex(ValueError,'Quote'):self.validated()
    def test_future_value_rejected(self):
        self.v['modality']='PROSPECTIVE'
        with self.assertRaisesRegex(ValueError,'direction'):self.validated()
    def test_missing_pair(self):
        self.review['pairs']=[]
        with self.assertRaisesRegex(ValueError,'Pair review'):self.validated()
    def test_unreviewed_document(self):
        self.review['documents'][0]['visual_review_complete']=False
        with self.assertRaisesRegex(ValueError,'Incomplete'):self.validated()
    def test_reviewers_distinct(self):
        with self.assertRaisesRegex(ValueError,'distinct'):freeze_gold(self.root,self.m,self.review,self.review,self.review,rationale='Review',heldout_attested=True)
    def test_freeze(self):
        b=copy.deepcopy(self.review);b['reviewer_id']='B';c=copy.deepcopy(self.review);c['reviewer_id']='C';c['blind_to_predictions']=False
        g=freeze_gold(self.root,self.m,self.review,b,c,rationale='Resolved disagreements.',heldout_attested=True);check_fingerprint(g)
    def test_no_prediction_leak(self):
        out=self.root/'packet';prepare_packet(self.root,self.m,'HELD_OUT_CANDIDATE',out);self.assertEqual(read(out/'reviewer_A.json')['documents'][0]['facts'],[])
    def test_duplicate_prediction(self):
        g=self.validated();p=[{**g[0],'id':'x','eligible':True},{**g[0],'id':'y','eligible':True}];r=score(g,p);self.assertEqual(r['count_results']['commitment_extraction'],{'tp':1,'fp':1,'fn':0});self.assertEqual(r['count_results']['outcome_extraction']['fn'],1)
    def test_source_invalid(self):
        g=self.validated();p=[{**g[0],'id':'x','eligible':False,'source_invalid':True}];r=score(g,p);self.assertEqual(r['critical_observations']['source_anchor_unverified'],1);self.assertEqual(r['count_results']['commitment_extraction'],{'tp':0,'fp':1,'fn':1})
    def test_wrong_issuer(self):
        g=self.validated();p=[{**g[0],'id':'x','issuer_id':'different','eligible':True}];self.assertEqual(score(g,p)['count_results']['commitment_extraction']['tp'],0)
    def test_missing_code_not_correct(self):
        g=self.validated();p=[{**g[0],'id':'x','eligible':True,'coding':{}}];self.assertEqual(score(g,p)['accuracy_results']['coding_specificity']['correct'],0)
    def test_missing_extraction_not_correct_coding(self):
        self.assertEqual(score(self.validated(),[])['accuracy_results']['coding_specificity'],{'correct':0,'total':1})
    def test_missing_independent_semantic_judgment(self):
        g=self.validated();p=[{**g[0],'id':'x','eligible':True,'summary_en':'Some generated text'}];self.assertIn('summary_en',score(g,p)['unreviewed_semantic_fields'])
    def test_scope_no_holdout(self):
        with self.assertRaisesRegex(ValueError,'Held-out'):manifest(self.root,historical_hashes=[self.h])
    def test_gate_cannot_certify_partial_engine(self):
        a=self.review;b=copy.deepcopy(a);c=copy.deepcopy(a);b['reviewer_id']='B';c['reviewer_id']='C';g=freeze_gold(self.root,self.m,a,b,c,rationale='Fixture',heldout_attested=True)
        def bundle(name):return fingerprint({'engine':name,'scope_sha256':self.m['sha256'],'split':a['split'],'facts':[],'pairs':[],'covered_hashes':[],'unsupported':[]})
        r=compare(self.m,g,bundle('LEGACY'),bundle('R2'));self.assertFalse(r['fair_comparison_ready']);self.assertNotEqual(r['quality_gate']['status'],'PASS')
    def test_real_r2_export_adapter_with_mock_model(self):
        from jobs import r2_create_job,r2_run_job
        from test_extraction import discovery,span,classify_reply,coding_reply
        from models import R1Fact
        class Model:
            def extract_stage(inner,stage,payload):
                if stage=='discover':return discovery(payload,[[span(s)] for s in payload['targets'] if self.text in s['text']])
                if stage=='classify':return classify_reply(payload['candidates'])
                return coding_reply([R1Fact.model_validate(f) for f in payload['commitment_facts']])
        job=r2_create_job(root=self.root,model='mock-only')['job_id'];r2_run_job(job,root=self.root,authorize_calls=10,extractor_factory=lambda _:Model())
        bundle=export_r2(self.root,self.m,'HELD_OUT_CANDIDATE',[job]);self.assertTrue(bundle['coverage_verified']);self.assertEqual(len(bundle['facts']),1);self.assertTrue(bundle['facts'][0]['eligible']);check_fingerprint(bundle)
    def test_development_diagnostic_isolated_resume_and_unreviewed_extras(self):
        from test_extraction import discovery,span,classify_reply,coding_reply
        from models import R1Fact
        m=fingerprint({**{k:v for k,v in self.m.items() if k!='sha256'},'documents':[{**d,'split':'DEVELOPMENT'} for d in self.m['documents']]})
        write_json(self.root/'docs/gold_scope.json',m)
        f={**self.f,'issuer_id':self.r['issuer_id'],'document_sha256':self.h}
        write_json(self.root/'docs/development_annotations.json',fingerprint({'status':'DRAFT_NOT_GOLD','facts':[f],'note':'Incomplete positive examples'}))
        calls=[]
        class Model:
            def extract_stage(inner,stage,payload):
                calls.append(stage)
                if stage=='discover':return discovery(payload,[[span(s)] for s in payload['targets'] if self.text in s['text']])
                if stage=='classify':return classify_reply(payload['candidates'])
                return coding_reply([R1Fact.model_validate(f) for f in payload['commitment_facts']])
        a=development_diagnostic(self.root,model='mock-only',authorize_calls=0,extractor_factory=lambda _:Model())
        self.assertEqual(a['status'],'PAUSED');self.assertEqual(calls,[]);self.assertFalse((self.root/'output/jobs').exists())
        b=development_diagnostic(self.root,job=a['job_id'],authorize_calls=10,extractor_factory=lambda _:Model())
        self.assertEqual(b['status'],'DIAGNOSTIC_COMPLETE');self.assertEqual(b['api_attempts'],3);self.assertEqual(b['quality_status'],'INSUFFICIENT_NOT_INDEPENDENT')
        self.assertNotIn('precision',b);self.assertNotIn('recall',b);self.assertEqual(b['formal_approvals'],0)
        self.assertEqual(b['reference_unmatched']+b['strict_reference_matches'],1)
        self.assertEqual(b['predictions_unreviewed']+b['strict_reference_matches'],b['predictions'])
        again=development_diagnostic(self.root,job=a['job_id'],authorize_calls=0,extractor_factory=lambda _:Model());self.assertEqual(again['api_attempts'],3);self.assertEqual(len(calls),3)
        d=read(self.root/'docs/development_annotations.json');d['note']='Tamper';(self.root/'docs/development_annotations.json').write_text(json.dumps(d))
        with self.assertRaisesRegex(ValueError,'Manifest changed'):development_diagnostic(self.root,job=a['job_id'],authorize_calls=1,extractor_factory=lambda _:Model())

    def test_case_uses_normal_workspace_and_resumes(self):
        from quality import run_case
        from test_extraction import discovery,span,classify_reply,coding_reply
        from models import R1Fact
        calls=[]
        class Model:
            def extract_stage(inner,stage,payload):
                calls.append(stage)
                if stage=='discover':return discovery(payload,[[span(s)] for s in payload['targets'] if self.text in s['text']])
                if stage=='classify':return classify_reply(payload['candidates'])
                return coding_reply([R1Fact.model_validate(f) for f in payload['commitment_facts']])
        a,_=run_case(self.root,paths=[self.r['path']],model='mock-only',authorize_calls=0,extractor_factory=lambda _:Model())
        self.assertEqual(a['status'],'PAUSED');self.assertEqual(calls,[])
        b,path=run_case(self.root,job=a['job_id'],authorize_calls=3,extractor_factory=lambda _:Model())
        self.assertEqual(b['status'],'PRELIMINARY');self.assertEqual(b['api_attempts'],3);self.assertEqual(b['formal_approvals'],0);self.assertEqual(b['eligible_research_n'],0)
        self.assertEqual(len(b['cases']),1);self.assertTrue(path.exists())
        c,_=run_case(self.root,job=a['job_id'],authorize_calls=0,extractor_factory=lambda _:Model())
        self.assertEqual(c['revision_id'],b['revision_id']);self.assertEqual(len(calls),3)

    def test_replay_reuses_paid_discovery_and_classification_without_debit(self):
        from quality import run_case, prepare_case_replay
        from test_extraction import discovery,span,classify_reply,coding_reply
        from models import R1Fact
        calls=[]
        class Model:
            def extract_stage(inner,stage,payload):
                calls.append(stage)
                if stage=='discover':return discovery(payload,[[span(x)] for x in payload['targets'] if self.text in x['text']])
                if stage=='classify':return classify_reply(payload['candidates'])
                return coding_reply([R1Fact.model_validate(f) for f in payload['commitment_facts']])
        a,_=run_case(self.root,paths=[self.r['path']],model='mock-only',authorize_calls=2,extractor_factory=lambda _:Model())
        self.assertEqual(a['status'],'PAUSED');self.assertEqual(calls,['discover','classify'])
        job,seed=prepare_case_replay(self.root,a['job_id']);self.assertEqual(sum(len(g['decisions']) for g in seed['groups'].values()),1)
        self.assertEqual(prepare_case_replay(self.root,a['job_id'])[0],job)
        b,_=run_case(self.root,job=job,authorize_calls=0,extractor_factory=lambda _:Model());self.assertEqual(b['api_attempts'],0);self.assertEqual(calls,['discover','classify'])
        c,_=run_case(self.root,job=job,authorize_calls=1,extractor_factory=lambda _:Model());self.assertEqual(c['status'],'PRELIMINARY');self.assertEqual(c['api_attempts'],1);self.assertEqual(calls,['discover','classify','code']);self.assertEqual(c['formal_approvals'],0);self.assertEqual(len(c['cases']),1)

    def test_visual_gold_not_silently_dropped(self):
        g=self.validated();g[1]['anchors']=[{'page':1,'quote':'Visual-only chart value','kind':'VISUAL','bbox':[1,2,20,30],'render_sha256':'a'*64}]
        p=[{**g[1],'id':'x','eligible':True,'anchors':[{'page':1,'quote':'Visual-only chart value'}]}];self.assertEqual(score(g,p)['count_results']['outcome_extraction']['fn'],1)
    def test_visual_crop_source_hash(self):
        import pymupdf
        d=pymupdf.open();p=d.new_page();p.insert_text((50,50),'Visual example');raw=d.tobytes();d.close();(self.root/'data/test.pdf').write_bytes(raw);r=row(raw,'data/test.pdf');p=r2_parse('test.pdf',raw);bbox=[30,30,250,100];png=visual_crop(self.root,r,1,bbox)
        f={**self.v,'anchors':[{'page':1,'quote':'Visual example','kind':'VISUAL','bbox':bbox,'render_sha256':sha256(png)}]};validate_fact(f,r['file_sha256'],r,p,root=self.root)
        f['anchors'][0]['render_sha256']='0'*64
        with self.assertRaisesRegex(ValueError,'receipt'):validate_fact(f,r['file_sha256'],r,p,root=self.root)

class EmbeddingCacheTests(unittest.TestCase):
    """Simulate the filtered CPU snapshot; no Hub network or weights needed."""
    def setUp(self):
        from unittest.mock import Mock, patch
        import sys
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.directory=Path(self.tmp.name)/'snapshots'/EMBEDDING_REVISION
        self.directory.mkdir(parents=True)
        self.weight=self.directory/'model.safetensors';self.weight.write_bytes(b'fixture weights')
        self.hub=SimpleNamespace(try_to_load_from_cache=Mock(return_value=str(self.weight)),
                                 snapshot_download=Mock(return_value=str(self.directory)))
        patcher=patch.dict(sys.modules,{'huggingface_hub':self.hub});patcher.start();self.addCleanup(patcher.stop)
        patcher=patch('quality.EMBEDDING_WEIGHT_SHA256',sha256(b'fixture weights'));patcher.start();self.addCleanup(patcher.stop)
    def test_filtered_snapshot_reused_without_full_repo(self):
        self.assertFalse((self.directory/'onnx/model.onnx').exists())
        self.assertEqual(resolve_pinned_embedding(),self.directory)
        self.hub.try_to_load_from_cache.assert_called_once_with(EMBEDDING_REPO,'model.safetensors',revision=EMBEDDING_REVISION)
        self.hub.snapshot_download.assert_not_called()
    def test_missing_cache_fails_without_implicit_download(self):
        self.hub.try_to_load_from_cache.return_value=None
        with self.assertRaisesRegex(ValueError,'not in local cache'):resolve_pinned_embedding()
        self.hub.snapshot_download.assert_not_called()
    def test_corrupt_cached_weight_rejected(self):
        self.weight.write_bytes(b'corrupted')
        with self.assertRaisesRegex(ValueError,'differ from reviewed release'):resolve_pinned_embedding()
        self.hub.snapshot_download.assert_not_called()
    def test_explicit_download_keeps_filtered_scope(self):
        self.assertEqual(resolve_pinned_embedding(download=True),self.directory)
        self.hub.snapshot_download.assert_called_once_with(repo_id=EMBEDDING_REPO,revision=EMBEDDING_REVISION,allow_patterns=list(EMBEDDING_DOWNLOAD_PATTERNS),token=False)
        self.hub.try_to_load_from_cache.assert_not_called()
