"""Real native writer; synthetic source, no model calls."""
import json,tempfile,unittest,copy
from unittest.mock import patch
import semantic_resolution as resolution
import semantic_product_decisions as decisions
import semantic_pilot as pilot
from contextlib import closing
from pathlib import Path
import historical_source_review as hist
import semantic_product_store as p
import semantic_product_reader as reader
import semantic_release_readiness as ready
import semantic_reviewed_pair as pair
from test_candidate_queue_guard import fixture

class HistoricalBatch(unittest.TestCase):
    def test_native_split_idempotency_candidate_binding_and_coverage(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);path=root/p.AREA;path.parent.mkdir(parents=True);src=root/'original.html';text='The bank introduced an AI assistant and processed 100 requests.';src.write_text('<p>'+text+'</p>',encoding='utf-8')
            with closing(p.open_product(path)) as db:
                h=reader.register(db,root,src,'Citi',pair.MODEL,quality_pilot=True);n=len(reader._plan(db,h));reader.advance(db,root,h,'fixture-r3',n+2,send=fixture,stop_at=n)
                fid,=p.pending_facts(db,'Citi');raw=p.store._row(db,'raw_fact',fid);inp=db.execute('SELECT * FROM candidate_input WHERE fact_id=?',(fid,)).fetchone();aid,=p.store.raw_anchors(db,fid);anchor=p.store._row(db,'anchor',aid)
                block=db.execute('SELECT text FROM source_block WHERE document_id=? AND block_id=? AND block_sha=?',(h,anchor['block_id'],anchor['block_sha'])).fetchone()[0]
                # Use existing identity for the two atomic children.
                p.store.add_initiative(db,'fixture-i','Citi','Fixture assistant','AI',actor='fixture',reason='Synthetic test',evidence=[aid])
                spec=dict(status='EXPLICIT_PRODUCT_REVIEW_NOT_FORMAL_RESEARCH',reviewer='SYNTHETIC R3 TEST',groups=[dict(document=h,issuer='Citi',context=block,items=[dict(fact_id=fid,quotes=[anchor['quote']],initiative=dict(existing_id='fixture-i'),reason='Independent split',expected=dict(input_status=inp['input_status'],origin=inp['origin'],payload=json.loads(raw['payload']),anchor_ids=[aid]),parts=[dict(quote='The bank introduced an AI assistant',reason='Deployment clause',detail=dict(kind='CAPABILITY',modality='OBSERVED',statement='The bank introduced an AI assistant.')),dict(quote='processed 100 requests',reason='Usage clause',detail=dict(kind='ADOPTION',modality='OBSERVED',statement='The assistant processed 100 requests.',metric='Requests',unit='requests',value='100',classification_correction='Separate usage clause.'))])])])
                before=list(db.iterdump());bad=copy.deepcopy(spec);bad['groups'][0]['items'][0]['expected']['origin']='WRONG'
                with self.assertRaisesRegex(ValueError,'candidate changed'):hist.apply(db,root,bad)
                self.assertEqual(before,list(db.iterdump()))
                bad=copy.deepcopy(spec);bad['groups'][0]['items'][0]['parts'][1]['quote']='processed 1000 requests'
                with self.assertRaisesRegex(ValueError,'not uniquely bound'):hist.apply(db,root,bad)
                self.assertEqual(before,list(db.iterdump()))
                journal=[tuple(r) for r in db.execute('SELECT * FROM semantic_proposal')];r=hist.apply(db,root,spec);self.assertEqual(r['added'],2);self.assertEqual(hist.apply(db,root,spec)['added'],0);self.assertEqual(journal,[tuple(r) for r in db.execute('SELECT * FROM semantic_proposal')]);self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())
                self.assertEqual(p.product_metrics(db)['details'],2)
            with closing(pair.read_only(path)) as db:
                a=ready.historical_inventory(db,root);c=a['by_bank']['Citi'];self.assertEqual(c['candidate_total'],1);self.assertEqual(c['unreviewed_keep_proposed'],0);self.assertEqual(c['originals_verified'],1);self.assertEqual(c['documents'][0]['accepted_ai_details'],2);self.assertFalse(a['semantic_acceptance'])

    def test_full_registry_oversize_offline_only(self):
        with tempfile.TemporaryDirectory() as td, closing(p.open_product(':memory:')) as db:
            root=Path(td);src=root/'original.html';text='The bank introduced an AI assistant and processed 100 requests.';src.write_text('<p>'+text+'</p>',encoding='utf-8')
            h=reader.register(db,root,src,'Citi',pair.MODEL,quality_pilot=True);n=len(reader._plan(db,h));reader.advance(db,root,h,'fixture-local',n+2,send=fixture,stop_at=n)
            fid,=p.pending_facts(db,'Citi');aid,=p.store.raw_anchors(db,fid);a=p.store._row(db,'anchor',aid)
            # Repeated evidence is dictionary-compressed. Use distinct identity
            # text that exceeds the cap even when every identity shares one anchor.
            identities = {f'fixture-identity-{i}' for i in range(360)}
            for identity in sorted(identities):
                name = f'Synthetic engineering identity {identity} ' + 'a' * 600
                p.store.add_initiative(db,identity,'Citi',name,'AI',actor='fixture',reason='Synthetic volume test',evidence=[aid])
            db.commit()
            with self.assertRaisesRegex(resolution.RequestCapacityError,'Request too large'):p.prepare_batch(db,[fid])
            q=p.prepare_local_review_batch(db,[fid]);self.assertGreater(len(resolution.canonical(q)),resolution.MAX_REQUEST_CHARS)
            self.assertEqual({item['id'] for item in q['registry']['initiatives']}, identities)
            for item in q['registry']['initiatives']:
                self.assertEqual([(support['id'], support['quote']) for support in item['source_support']],
                                 [(aid, a['quote'])])
            for wire in (pilot.wire_for,decisions.wire_for):
                with self.assertRaisesRegex(ValueError,'cannot be dispatched'):wire(q,pair.MODEL)
            with self.assertRaisesRegex(ValueError,'Not a common product request'):decisions.fresh_request(db,q)
            ref=next(k for k,v in q['refs'].items() if v['type']=='anchor' and v['id']==aid)
            ans=dict(request_id=q['request_id'],decisions=[dict(fact_id=fid,action='NEW_DETAIL',reason='Synthetic source review',evidence=[dict(ref=ref,quote=a['quote'])],initiative=dict(existing_id='fixture-identity-0'),feature=None,detail=dict(kind='CAPABILITY',modality='OBSERVED',statement=text))])
            before=list(db.iterdump())
            with self.assertRaisesRegex(ValueError,'explicit source review'):p.apply_reviewed_batch(db,q,ans,reviewer='fixture',origin='MODEL_PROPOSAL_REVIEW')
            self.assertEqual(before,list(db.iterdump()))
            bad=copy.deepcopy(ans);bad['decisions'][0]['evidence'][0]['quote']+=' changed'
            with self.assertRaises(ValueError):p.apply_reviewed_batch(db,q,bad,reviewer='fixture')
            self.assertEqual(before,list(db.iterdump()))
            journal=[tuple(r) for r in db.execute('SELECT * FROM semantic_proposal')]
            self.assertEqual(len(p.apply_reviewed_batch(db,q,ans,reviewer='fixture')),1)
            self.assertEqual(p.apply_reviewed_batch(db,q,ans,reviewer='fixture'),'ALREADY_APPLIED')
            self.assertEqual(journal,[tuple(r) for r in db.execute('SELECT * FROM semantic_proposal')])
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())

    def test_local_packet_preserves_legacy_provider_wire(self):
        with tempfile.TemporaryDirectory() as td, closing(p.open_product(':memory:')) as db:
            root=Path(td);src=root/'original.html';src.write_text('<p>The bank introduced an AI assistant.</p>',encoding='utf-8')
            h=reader.register(db,root,src,'Citi',pair.MODEL,quality_pilot=True);n=len(reader._plan(db,h));reader.advance(db,root,h,'fixture-legacy',n+2,send=fixture,stop_at=n)
            fid,=p.pending_facts(db,'Citi');ordinary=p.prepare_batch(db,[fid]);q=p.prepare_local_review_batch(db,[fid])
            self.assertEqual({k:v for k,v in ordinary.items() if k not in ('version','request_id')},{k:v for k,v in q.items() if k not in ('version','request_id')})
            self.assertEqual(q['version'],ordinary['version']+'-local-review')
            self.assertNotEqual(q['request_id'],ordinary['request_id'])
            self.assertIn('input',pilot.wire_for(ordinary,pair.MODEL))
