import json, tempfile, shutil, unittest, zipfile, sqlite3
from pathlib import Path
from contextlib import closing
import semantic_documents as w
import semantic_incremental as i
import semantic_product_preview as v
ROOT=Path(__file__).resolve().parents[1]

class Preview(unittest.TestCase):
    def test_real_app_result(self):
        a=v.source_review_audit(ROOT/w.EVIDENCE/v.NEW)
        self.assertEqual(a['receipt_count'],26)
        self.assertEqual(a['total_receipts'],414)
        self.assertEqual(len(a['metadata_blocks']),10)
        self.assertEqual(len(a['metadata_cards']),4)
        self.assertEqual(len(a['report']['cards']),13)
        self.assertEqual(len(a['report']['pair_decisions']),90)
        # Exclusion derives from physical location and repeated print markers.
        self.assertFalse({x['card_id'] for x in v.ledger(ROOT)['documents'][1]['details']} & set(a['metadata_cards']))

    def test_review_projection_on_reconstructed_workspace(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)
            for p in [i.e.OUTPUT,i.r.u.TARGET,w.EVIDENCE/v.LEDGER,w.EVIDENCE/v.NEW,w.EVIDENCE/w.REFINED]:
                (root/p).parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(ROOT/p,root/p)
            # Reconstruct from actual original paid responses; this fixture is
            # not a claim about the user's Windows database or approval status.
            for file in (w.REFINED,v.NEW):
                p=root/w.EVIDENCE/file
                with zipfile.ZipFile(p) as z:
                    source=w.json_read(z,'source_index.json');rep=w.json_read(z,'summary.json');rows,raw=w.checked_receipts(z,rep,rep['history'],file)
                    if file==w.REFINED:
                        cc,_,_=w.read_replay(source,raw)
                        rep=dict(rep,cards=list({c['id']:c for c in rep['cards']+cc}.values()))
                    w.install_result(root,p,source,rep,rows)
            got=v.project(root);self.assertEqual(len(got['programs']),6);self.assertEqual(len(got['reviewed_new_documents']),2)
            total=v.counts(got);self.assertEqual(total,dict(documents=13,programs=6,followed_programs=5,details=39,followed_details=7,analyzed=27))
            rows=[v.counts(got,b) for b in set(got['analyzed_documents'].values())]
            self.assertEqual({k:sum(x[k] for x in rows) for k in total},total)
            self.assertEqual(v.counts(got,'Citi'),dict(documents=1,programs=1,followed_programs=0,details=5,followed_details=0,analyzed=9))
            # Processed but unreviewed upload cannot inflate any reviewed card.
            pending=dict(got,analyzed_documents={**got['analyzed_documents'],'new_unreviewed':'Citi'})
            self.assertEqual(v.counts(pending),dict(total,analyzed=28))
            # Duplicate IDs and cross-bank source mismatch must fail, not look like growth.
            import copy
            invalid=copy.deepcopy(got);invalid['programs'][0]['details'].append(invalid['programs'][0]['details'][0])
            with self.assertRaises(ValueError):v.counts(invalid)
            invalid=copy.deepcopy(got);ev=invalid['programs'][0]['details'][0]['evidence'][0];invalid['analyzed_documents'][ev['document']]='Citi'
            with self.assertRaises(ValueError):v.counts(invalid)
            c=next(p for p in got['programs'] if p['program']=='Citi Stylus Workspaces');self.assertEqual(len(c['details']),5);self.assertFalse(c['links']);self.assertFalse(c['has_program_progress'])
            f=next(p for p in got['programs'] if p['program']=='Fargo');self.assertEqual(sum(d['review_origin']=='NEW_DOCUMENT_DEVELOPER_REVIEW' for d in f['details']),3)
            self.assertEqual(sum(len(p['earlier_detail_ids_with_followup']) for p in got['programs']),7)
            before=i.sha_file(w.database(root));self.assertEqual(v.project(root),got);self.assertEqual(i.sha_file(w.database(root)),before)
            with closing(sqlite3.connect(w.database(root))) as db,db:db.execute('DELETE FROM receipt WHERE id=(SELECT id FROM receipt LIMIT 1)')
            with self.assertRaises(ValueError):v.project(root)

    def test_default_routes_share_reviewed_view_without_old_archive(self):
        from unittest.mock import MagicMock,patch
        import research_archive as archive
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);p=root/w.EVIDENCE/v.LEDGER;p.parent.mkdir(parents=True);p.write_text('{}')
            old=root/archive.ROOT_REL/'research_archive_manifest.json';old.write_text('{}')
            st=MagicMock();st.radio.side_effect=lambda title,choices,**kw:choices[0]
            with patch.object(archive,'load',side_effect=AssertionError('Legacy archive must not be loaded')),patch('ui_pages._r5_header'),patch.object(v,'render_dashboard') as dash,patch.object(v,'render') as results:
                archive.render(st,'zh',None,root,None,'overview',MagicMock());dash.assert_called_once_with(st,'zh',root)
                archive.render(st,'en',None,root,None,'results',MagicMock());results.assert_called_once_with(st,'en',root)

    def test_layout_negative_and_coverage(self):
        import pymupdf
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'test.pdf';doc=pymupdf.open()
            for n in range(2):
                pg=doc.new_page();pg.insert_text((24,20),'2026/11/26 12:34\nBrowser printed title',fontsize=6)
                pg.insert_text((24,100),'Annual financial AI results: 42 million customers.',fontsize=12)
                pg.insert_text((24,800),'Repeated contractual footnote: 5% rate.',fontsize=8)
            doc.save(p);doc.close();source=i.parse_file(p,'Citi',exclude_print_metadata=True)
            blocks={b['id']:b for b in source['blocks']};skipped=set(source['print_metadata']);sent={k for q in i.read_plan(source) for k in q['binding']['blocks']}
            self.assertEqual(skipped|sent,set(blocks));self.assertFalse(skipped&sent)
            self.assertTrue(all('Annual financial' not in blocks[x]['text'] and 'contractual footnote' not in blocks[x]['text'] for x in skipped))
            self.assertEqual(len(i.layout_decisions(source)),len(skipped))
    def test_new_layout_aware_run_is_durable_and_idempotent(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);p=root/'new.pdf'
            with zipfile.ZipFile(ROOT/w.EVIDENCE/v.NEW) as z:p.write_bytes(z.read('original.pdf'))
            with closing(w.open_store(root)):pass
            def fake(wire):
                payload=json.loads(wire['input']);response=dict(blocks=[dict(slot=b['slot'],disposition='EXCLUDE',basis=b['text'],reason='fixture, not an actual semantic assessment',claims=[]) for b in payload['blocks']])
                return dict(status='completed',provider_response_id='fixture_'+i.digest(wire),reported_model='fixture',raw=json.dumps(response),usage=dict(input_tokens=1,output_tokens=1,total_tokens=2),seconds=0)
            send=Mock(side_effect=fake);hist=lambda _: ([],{},set(),'fixture-base')
            a=w.ingest(root,p,'Citi','2025-09-22',None,'fixture',40,send,history_loader=hist)
            self.assertEqual(a['status'],'SAVED_PROPOSALS');n=send.call_count
            with zipfile.ZipFile(a['artifact']) as z:
                source=w.json_read(z,'source_index.json');report=w.json_read(z,'summary.json')
                self.assertEqual(len(source['print_metadata']),10)
                self.assertEqual(len(report['read_decisions']),len(source['blocks']))
                self.assertEqual(n,len(i.read_plan(source)))
                for f in [x for x in z.namelist() if x.startswith('requests/')]:
                    bind=w.json_read(z,f)['request']['binding']['blocks'];self.assertFalse(set(bind)&set(source['print_metadata']))
            self.assertEqual(w.ingest(root,p,'Citi','2025-09-22',None,'fixture',40,send,history_loader=hist)['status'],'ALREADY_PRESENT');self.assertEqual(n,send.call_count)
if __name__=='__main__':unittest.main()
