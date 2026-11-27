"""Offline regression tests for validation contracts."""
from __future__ import annotations


# --- Bankai Baseline ---
import hashlib
import sqlite3
import tempfile
import unittest
from pathlib import Path
from contextlib import closing
from integrity import backup_database, inventory
from evaluation import reference_path, verify_source_anchors

class BaselineTests(unittest.TestCase):
    def test_backup_is_read_only_and_cannot_overwrite(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);db=root/'source.sqlite3';target=root/'backup.sqlite3'
            with closing(sqlite3.connect(db)) as con, con:
                con.execute('CREATE TABLE app_jobs (id TEXT)');con.execute("INSERT INTO app_jobs VALUES ('one')")
            original=db.read_bytes();info=backup_database(db,target)
            self.assertEqual(info['integrity_check'],['ok']);self.assertEqual(info['app_table_counts'],{'app_jobs':1})
            self.assertEqual(original,db.read_bytes())
            with self.assertRaises(FileExistsError):backup_database(db,target)
    def test_inventory_counts_unique_originals_and_excludes_uploads(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            for name in ['data/bank1/a.txt','data/bank2/b.txt','data/uploads/job/a.txt']:
                p=root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text('same')
            r=inventory(root);self.assertEqual(r['original_document_files'],2);self.assertEqual(r['unique_original_documents'],1)
    def test_escape_path_resolution_still_requires_matching_hash(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);p=root/'Bank#U2019s Cash#U00ae.txt'
            p.write_text('This file is not the expected source.',encoding='utf-8')
            rel='Bank’s Cash®.txt';self.assertEqual(reference_path(root,rel),p.resolve())
            catalog={'documents':[{'relative_path':rel,'sha256':'0'*64}], 'cases':[]}
            report=verify_source_anchors(catalog,root);self.assertFalse(report['passed']);self.assertEqual(report['failures'][0]['reason'],'SHA256 mismatch')
            self.assertIsNone(reference_path(root,'../outside.txt'))

class ConsolidationTests(unittest.TestCase):
    def test_production_has_no_test_or_retired_module_dependency(self):
        import ast
        root=Path(__file__).resolve().parents[1]
        active={p.stem for p in (root/'code').glob('*.py')}
        retired={'extract','phase2','app_pipeline','database','review_store','research_ai','research_store','research_view','research_visual','executive_insights','english_presentation','research_workbench','research_showcase_en','bankai_baseline','m2b_acceptance','m2c_acceptance','m3_acceptance','m4_acceptance','validate','browser_check','legacy_ui_pages'}
        for path in [*(root/'code').glob('*.py'),*(root/'demo').glob('*.py')]:
            for node in ast.walk(ast.parse(path.read_text(encoding='utf8'))):
                modules=([node.module] if isinstance(node,ast.ImportFrom) else [a.name for a in node.names] if isinstance(node,ast.Import) else [])
                for name in filter(None,modules):
                    self.assertFalse(name.split('.')[0] in retired or name.startswith('test_'),f'{path.name}: {name}')
        self.assertEqual({p.stem for p in (root/'demo').glob('*.py')},{'bankai'})
        self.assertFalse(any(p.name.startswith('test_') for p in (root/'code').glob('*.py')))

    def test_local_app_refuses_nonloopback_before_loading_credentials(self):
        import importlib.util,sys,tomllib
        from unittest.mock import MagicMock,patch
        root=Path(__file__).resolve().parents[1]
        with (root/'.streamlit/config.toml').open('rb') as f:
            self.assertEqual(tomllib.load(f)['server']['address'],'127.0.0.1')
        st=MagicMock();st.get_option.return_value='0.0.0.0'
        with patch.dict(sys.modules,{'streamlit':st}):
            spec=importlib.util.spec_from_file_location('local_app_guard_test',root/'demo/bankai.py')
            module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
            with patch.object(module,'load_dotenv',side_effect=AssertionError('Unsafe bind must stop before credentials')):
                module.main()
        st.error.assert_called_once();self.assertFalse(st.sidebar.__enter__.called)

    def test_isolated_runner_copies_theme_and_removes_credentials(self):
        import os,subprocess
        from unittest.mock import patch
        from types import SimpleNamespace
        from validate import run_isolated_tests
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); report=root/'report';report.mkdir()
            for name in ('code','test','data','demo','.streamlit','docs'):(root/name).mkdir()
            (root/'docs/source_registry.json').write_text('{}')
            for name in ('SPONSOR_CODED_SUMMARY.csv','SPONSOR_FINDINGS.md'):(root/'docs'/name).write_text('fixture')
            (root/'docs/corpus_review_evidence').mkdir()
            (root/'docs/corpus_review_evidence/research_archive_manifest.json').write_text('{}')
            (root/'.streamlit/config.toml').write_text('[server]\nmaxUploadSize=300\n')
            (root/'.env').write_text('OPENAI_API_KEY=not-a-real-key')
            backup=root/'backup.sqlite3';backup.write_bytes(b'dummy test bytes')
            def fake(command,**kwargs):
                work=Path(kwargs['cwd']);self.assertTrue((work/'.streamlit/config.toml').exists());self.assertTrue((work/'test').is_dir());self.assertTrue((work/'docs/source_registry.json').is_file());self.assertTrue((work/'docs/corpus_review_evidence/research_archive_manifest.json').is_file());self.assertFalse((work/'.env').exists());self.assertNotIn('OPENAI_API_KEY',kwargs['env']);self.assertNotIn('AZURE_OPENAI_API_KEY',kwargs['env']);self.assertEqual((work/'output/research.sqlite3').read_bytes(),backup.read_bytes())
                for name in ('SPONSOR_CODED_SUMMARY.csv','SPONSOR_FINDINGS.md'):self.assertEqual((work/'docs'/name).read_bytes(),(root/'docs'/name).read_bytes())
                self.assertEqual(command[command.index('-s')+1],'test')
                return SimpleNamespace(stdout='test_all_routes_bilingual_headless (test_ui.M4Tests.test_all_routes_bilingual_headless) ... ok\nRan 1 test in 0.01s\nOK\n',returncode=0)
            with patch.dict(os.environ,{'OPENAI_API_KEY':'not-a-real-key','AZURE_OPENAI_API_KEY':'not-a-real-key'}),patch.object(subprocess,'run',side_effect=fake):
                result=run_isolated_tests(root,backup,report)
            self.assertTrue(result['current_gate_passed'])
            # One failing test method can emit several subtest errors; do not
            # report them as multiple failed methods or infer a pass count.
            output=('ERROR: test_routes (test_ui.M4Tests.test_routes) (lang=\'zh\')\n'
                    'ERROR: test_routes (test_ui.M4Tests.test_routes) (lang=\'en\')\n'
                    'Ran 3 tests in 0.01s\nFAILED (errors=2)\n')
            with patch.object(subprocess,'run',return_value=SimpleNamespace(stdout=output,returncode=1)):
                failed=run_isolated_tests(root,backup,report)
            self.assertFalse(failed['current_gate_passed']);self.assertIsNone(failed['passed'])
            self.assertEqual(failed['tests_run'],3);self.assertEqual(failed['failed_or_errored'],2)
            self.assertEqual(failed['distinct_failure_test_ids'],1)

    def test_backup_preserves_legacy_and_current_records(self):
        from integrity import table_fingerprints
        with tempfile.TemporaryDirectory() as temp:
            db=Path(temp)/'research.sqlite3'; copy=Path(temp)/'snapshot.sqlite3'
            with closing(sqlite3.connect(db)) as con,con:
                for table in ('documents','evidence','claims','matches','app_jobs','app_batches'):
                    con.execute(f'CREATE TABLE {table} (id TEXT, value TEXT)');con.execute(f'INSERT INTO {table} VALUES (?,?)',('one',table))
            before=table_fingerprints(db); raw=db.read_bytes();backup_database(db,copy)
            self.assertEqual(before,table_fingerprints(copy));self.assertEqual(raw,db.read_bytes())


class UnifiedCorpusValidationTests(unittest.TestCase):
    def test_combined_preflight_uses_existing_tool_and_reports_unresolved_pages(self):
        import csv
        from types import SimpleNamespace
        from unittest.mock import patch
        from validate import run_corpus_preflight
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); (root/'docs').mkdir(); out=root/'report';out.mkdir()
            (root/'docs/corpus_manifest.csv').write_text('source_type,target_path\nannual,data/a.pdf\nannual,data/b.pdf\n',encoding='utf8')
            def fake(command,**kwargs):
                self.assertIn('--check-only',command);self.assertIn('--preflight',command);self.assertIn('--compare-modes',command)
                self.assertNotIn('OPENAI_API_KEY',kwargs['env'])
                target=Path(command[command.index('--report')+1]);self.assertEqual(target,out/'corpus_preflight.csv')
                target.write_text('target_path,status,preflight_status,baseline_calls,focused_calls,focused_omitted_sections,unresolved_pages\ndata/a.pdf,EXISTING,OK,10,4,3,7\ndata/b.pdf,EXISTING,OK,20,8,5,\n',encoding='utf8')
                return SimpleNamespace(stdout='preflight result',returncode=0)
            with patch('validate.subprocess.run',side_effect=fake):
                result=run_corpus_preflight(root,out)
            self.assertTrue(result['passed']);self.assertEqual(result['full_baseline_calls'],30);self.assertEqual(result['focused_baseline_calls'],12)
            self.assertEqual(result['unresolved_pages'],[{'document':'data/a.pdf','pages':'7'}]);self.assertTrue((out/'corpus_preflight_log.txt').exists())

    def test_incomplete_manifest_or_failed_child_is_not_a_pass(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from validate import run_corpus_preflight
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);(root/'docs').mkdir();out=root/'report';out.mkdir()
            (root/'docs/corpus_manifest.csv').write_text('source_type,target_path\nannual,data/a.pdf\nannual,data/b.pdf\n',encoding='utf8')
            (out/'corpus_preflight.csv').write_text('target_path,status,preflight_status,baseline_calls,focused_calls,focused_omitted_sections\ndata/a.pdf,EXISTING,OK,10,4,3\n',encoding='utf8')
            with patch('validate.subprocess.run',return_value=SimpleNamespace(stdout='partial',returncode=0)):
                result=run_corpus_preflight(root,out)
            self.assertFalse(result['passed']);self.assertFalse(result['manifest_coverage_complete'])

    def test_normal_and_combined_runner_do_not_skip_regression(self):
        from unittest.mock import patch
        from validate import run_release_checks
        with patch('validate.run_isolated_tests',return_value={'current_gate_passed':True}) as tests, patch('validate.run_corpus_preflight',return_value={'passed':True}) as corpus, patch('validate.run_r2_preflight',return_value={'passed':True}) as r2:
            _,result,_=run_release_checks(None,None,None)
            self.assertIsNone(result['passed']);self.assertEqual(tests.call_count,1);corpus.assert_not_called();r2.assert_not_called()
            for serial in (True,False):
                _,result,timing=run_release_checks(None,None,None,corpus=True,serial=serial)
                self.assertTrue(result['passed']);self.assertEqual(timing['execution'],'serial' if serial else 'parallel')
            self.assertEqual(tests.call_count,3);self.assertEqual(corpus.call_count,2);self.assertEqual(r2.call_count,2)


    def test_extraction_preflight_requires_exact_registry_and_zero_api(self):
        import json
        from types import SimpleNamespace
        from unittest.mock import patch
        from validate import run_r2_preflight
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);(root/'docs').mkdir();out=root/'report';out.mkdir()
            (root/'docs/source_registry.json').write_text(json.dumps({'sources':[{'path':'data/a.pdf','file_sha256':'a'*64}]}))
            def fake(command,**kwargs):
                self.assertIn('r2-preflight',command);self.assertNotIn('OPENAI_API_KEY',kwargs['env'])
                Path(command[command.index('--report')+1]).write_text(json.dumps({'passed':True,'documents':1,'api_calls':0,'source_files':[{'path':'data/a.pdf','sha256':'a'*64,'text_layer_conserved':True}]}))
                return SimpleNamespace(stdout='OK',returncode=0)
            with patch('validate.subprocess.run',side_effect=fake):
                result=run_r2_preflight(root,out)
            self.assertTrue(result['passed']);self.assertTrue(result['registry_coverage_complete'])

    def test_extraction_preflight_rejects_missing_source_even_if_child_says_pass(self):
        import json
        from types import SimpleNamespace
        from unittest.mock import patch
        from validate import run_r2_preflight
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);(root/'docs').mkdir();out=root/'report';out.mkdir()
            (root/'docs/source_registry.json').write_text(json.dumps({'sources':[{'path':'data/a.pdf','file_sha256':'a'*64}]}))
            (out/'registered_corpus_preflight.json').write_text(json.dumps({'passed':True,'documents':0,'api_calls':0,'source_files':[]}))
            with patch('validate.subprocess.run',return_value=SimpleNamespace(stdout='partial',returncode=0)):
                result=run_r2_preflight(root,out)
            self.assertFalse(result['passed']);self.assertFalse(result['registry_coverage_complete'])


class BrowserGateTests(unittest.TestCase):
    def test_browser_gate_requires_actual_all_routes_and_paid_gate(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from validate import run_browser_check, PAGES
        import json
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);out=root/'report';out.mkdir()
            checks=[{'check':p,'language':l,'passed':True} for p in PAGES for l in ('zh','en')]
            checks += [{'check':p,'language':l,'passed':True} for p in ('archive_search_export','authorization_gate','new_candidate_export') for l in ('zh','en')]
            checks += [{'check':'upload_and_prepare','language':'en','passed':True},{'check':'injected_result_and_fresh_consent','language':'zh','passed':True}]
            data={'passed':True,'provider_attempts':0,'injected_attempts':2,'copied_originals':25,'page_errors':[],'checks':checks}
            def fake(command,**kwargs):
                self.assertFalse(kwargs['env'].get('OPENAI_API_KEY'))
                folder=Path(command[command.index('--out')+1]);self.assertEqual(folder,out/'browser')
                self.assertIn('--archive',command);self.assertNotIn(str(out),str(command[command.index('--archive')+1]))
                folder.mkdir(exist_ok=True)
                (folder/'browser_report.json').write_text(json.dumps(data))
                return SimpleNamespace(returncode=0,stdout='browser fixture')
            with patch('validate.subprocess.run',side_effect=fake):
                self.assertTrue(run_browser_check(root,out)['passed'])
                checks[-1]['passed']=False;self.assertFalse(run_browser_check(root,out)['passed'])
                checks[-1]['passed']=True;data['provider_attempts']=1;self.assertFalse(run_browser_check(root,out)['passed'])
                data['provider_attempts']=0;checks.pop(0);self.assertFalse(run_browser_check(root,out)['passed'])
    def test_browser_gate_fails_on_missing_report(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from validate import run_browser_check
        with tempfile.TemporaryDirectory() as tmp,patch('validate.subprocess.run',return_value=SimpleNamespace(returncode=2,stdout='failed')):
            root=Path(tmp);self.assertFalse(run_browser_check(root,root)['passed'])


class ArtifactRetentionTests(unittest.TestCase):
    def test_compact_preserves_reports_and_production_database(self):
        from validate import compact_validation_artifacts
        import json
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); run=root/'validation'/'run'; raw=run/'live'/'http'; raw.mkdir(parents=True)
            db=root/'research.sqlite3';db.write_bytes(b'production')
            (run/'research_snapshot.sqlite3').write_bytes(b'snapshot'); (raw/'download.pdf').write_bytes(b'pdf')
            (run/'acceptance_summary.json').write_text('{}')
            result=compact_validation_artifacts(run)
            self.assertEqual(result['artifact_count'],2);self.assertFalse(raw.exists());self.assertFalse((run/'research_snapshot.sqlite3').exists())
            self.assertEqual(db.read_bytes(),b'production');self.assertTrue((run/'acceptance_summary.json').exists())
            self.assertEqual(len(json.loads((run/'artifact_manifest.json').read_text())['artifacts']),2)
    def test_full_retention_keeps_raw_and_snapshot(self):
        from validate import compact_validation_artifacts
        with tempfile.TemporaryDirectory() as tmp:
            run=Path(tmp);raw=run/'live'/'http';raw.mkdir(parents=True);(raw/'source').write_bytes(b'x');(run/'research_snapshot.sqlite3').write_bytes(b'y')
            self.assertEqual(compact_validation_artifacts(run,keep=True)['retention'],'full');self.assertTrue((raw/'source').exists());self.assertTrue((run/'research_snapshot.sqlite3').exists())
