import unittest, json,copy,tempfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
import semantic_product_store as p
import semantic_product_decisions as d
import semantic_product_reader as reader
import semantic_product_quality as quality
import semantic_reviewed_pair as pair
import semantic_registry_context as compact
from semantic_resolution import canonical,RequestCapacityError
from semantic_group_plan import compile_plan,journal_request,V2,V4
from test_candidate_queue_guard import fixture

class RegistryContext(unittest.TestCase):
    def test_dictionary_exact_roundtrip(self):
        record={'id':'a','quote':'A precise claim.','near_claim_context':'Full source context. '*50,'reporting_sources':[{'fiscal_year':2025}]}
        old=dict(initiatives=[dict(id='i',source_support=[dict(record)])],features=[],details=[dict(id=str(i),source_support=[dict(record)]) for i in range(80)])
        new=compact.encode(old);self.assertEqual(compact.decode(new),old);self.assertLess(len(canonical(new)),len(canonical(old))/3)
        changed=copy.deepcopy(new);next(iter(changed['source_support_records'].values()))['quote']+=' altered'
        with self.assertRaises(ValueError):compact.decode(changed)
    def test_fallback_native_group_and_quality(self):
        with tempfile.TemporaryDirectory() as td,closing(p.open_product(':memory:')) as db:
            root=Path(td);src=root/'original.html';src.write_text('<p>The bank introduced an AI assistant for operations.</p>',encoding='utf-8');h=reader.register(db,root,src,'Citi',pair.MODEL,quality_pilot=True);n=len(reader._plan(db,h));run='app-common-'+h
            def send(w):
                env=fixture(w,new_details=True);data=json.loads(w['input'])
                if 'packets' in data and 'targets' not in data:
                    raw=json.loads(env['raw']);raw['initiatives'][0]['closest_registry_id']=data['registry']['initiatives'][0]['id'];raw['initiatives'][0]['distinction_reason']='Synthetic distinct identity';env['raw']=json.dumps(raw)
                return env
            reader.advance(db,root,h,run,n+2,send=send,stop_at=n)
            ids=d.eligible_document_facts(db,h);aid=p.store.raw_anchors(db,ids[0])[0]
            for i in range(550):p.store.add_initiative(db,'fixture-i-'+str(i),'Citi','Synthetic fixture identity '+str(i),'AI',actor='fixture',reason='Fixture only',evidence=[aid])
            db.commit()
            with self.assertRaises(RequestCapacityError):p.batch.batch_request(db,ids,policy='integration3')
            full=p.prepare_local_review_batch(db,ids);q=p.prepare_batch(db,ids)
            self.assertTrue(q['version'].endswith('-integration4-compact'));self.assertEqual(compact.decode(q['registry']),full['registry'])
            self.assertEqual(d.fresh_request(db,q),q);g=d.next_quality_group(db,h);self.assertEqual(g,journal_request(q,V4));self.assertIn('source_support_records',d.wire_for(g,pair.MODEL)['input']);self.assertLess(len(canonical(g['group'])),180000)
            row=d.submit(db,run,g,send=send);self.assertEqual(row['status'],'PENDING_REVIEW',row['error'])
            qr=quality.prepare(db,g['request_id']);self.assertIn('source_support_records',qr['instructions']);self.assertEqual(d.fresh_request(db,qr),qr)
            self.assertEqual(d.submit(db,run,qr,send=send)['status'],'QUALITY_PENDING_REVIEW')
    def test_old_contract_and_still_blocked(self):
        with tempfile.TemporaryDirectory() as td,closing(p.open_product(':memory:')) as db:
            root=Path(td);src=root/'original.html';src.write_text('<p>The bank introduced an AI assistant.</p>',encoding='utf-8');h=reader.register(db,root,src,'Citi',pair.MODEL,quality_pilot=True);n=len(reader._plan(db,h));reader.advance(db,root,h,'app-common-'+h,n+2,send=fixture,stop_at=n);ids=d.eligible_document_facts(db,h)
            old=p.batch.batch_request(db,ids,policy='integration3');self.assertEqual(p.prepare_batch(db,ids),old)
            aid=p.store.raw_anchors(db,ids[0])[0]
            for i in range(360):p.store.add_initiative(db,'fixture-'+str(i),'Citi','Synthetic identity '+str(i)+' '+('a'*600),'AI',actor='fixture',reason='Fixture only',evidence=[aid])
            db.commit()
            with self.assertRaises(RequestCapacityError):p.prepare_batch(db,ids)

    def test_catalog_coverage_missing_support_and_stale_request(self):
        with tempfile.TemporaryDirectory() as td,closing(p.open_product(':memory:')) as db:
            root=Path(td);src=root/'assistant.html'
            src.write_text('<p>The bank introduced an AI assistant for back-office operations.</p>',encoding='utf-8')
            h=reader.register(db,root,src,'Citi',pair.MODEL,quality_pilot=True)
            n=len(reader._plan(db,h));run='app-common-'+h
            reader.advance(db,root,h,run,n+2,send=fixture,stop_at=n)
            ids=d.eligible_document_facts(db,h);aid=p.store.raw_anchors(db,ids[0])[0]
            for key,name in (('alias','AI assistant operations'),('unmatched','Remote payments settlement')):
                p.store.add_initiative(db,key,'Citi',name,'AI',actor='fixture',reason='Fixture only',evidence=[aid])
            db.commit()
            batch=p.batch.batch_request(db,ids,policy=compact.CATALOG_POLICY)
            self.assertEqual([x['id'] for x in batch['registry']['initiatives']],['alias','unmatched'])
            self.assertEqual(set(batch['registry']['retrieved_support']),{'alias'})
            self.assertEqual([x['source_anchor_ids'] for x in batch['registry']['initiatives']],[[aid],[aid]])
            with self.assertRaisesRegex(ValueError,'requires enumerated'):journal_request(batch,V2)
            with self.assertRaisesRegex(ValueError,'requires grouping'):d.submit(db,run,batch,send=fixture)
            q=journal_request(batch,V4)
            def send(w):
                env=fixture(w,new_details=True);raw=json.loads(env['raw'])
                raw['initiatives'][0].update(closest_registry_id='alias',distinction_reason='Fixture probes exact scope')
                env['raw']=json.dumps(raw);return env
            raw=json.loads(send(d.wire_for(q,pair.MODEL))['raw'])
            bad=copy.deepcopy(raw);bad['initiatives'][0]['closest_registry_id']='unmatched'
            with self.assertRaisesRegex(ValueError,'Missing exact historical support'):compile_plan(batch,q['group'],bad)
            self.assertEqual(d.submit(db,run,q,send=send)['status'],'PENDING_REVIEW')
            review=quality.prepare(db,q['request_id'])
            self.assertEqual(review['payload']['registry'],batch['registry'])
            self.assertEqual(d.fresh_request(db,review),review)
            self.assertEqual(pair.checked_wire(db,root,h,review,pair.MODEL)['source_documents'],[h])
            db.execute("UPDATE initiative SET name='Revised exact identity' WHERE id='unmatched'");db.commit()
            with self.assertRaisesRegex(ValueError,'Stale'):d.fresh_request(db,review)
            db.execute("UPDATE initiative SET name='Remote payments settlement' WHERE id='unmatched'")
            db.execute("UPDATE source_block SET text=text || ' corrupted' WHERE document_id=?",(h,));db.commit()
            with self.assertRaisesRegex(ValueError,'Historical registry source differs'):
                compact.verify_original_support(db,batch['registry'])

    def test_catalog_retrieves_near_duplicate_and_keeps_distinct_measure(self):
        def row(identifier,text):
            return dict(id=identifier,initiative_id='assistant',statement=text,source_support=[dict(id='anchor-'+identifier,quote=text)])
        registry=dict(initiatives=[dict(id='assistant',name='Bank employee virtual assistant',source_support=[dict(id='anchor-assistant')])],features=[],details=[
            row('monthly','Assistant totals 1200 employee requests monthly'),row('quarterly','Assistant totals 1200 employee requests quarterly'),
            row('unique','Assistant serves 400 unique employees'),row('other','Unrelated payments settlement')])
        found=compact.catalog(registry,['The employee assistant served 1200 requests monthly'])
        self.assertEqual([d['id'] for d in found['details']],['monthly','quarterly','unique','other'])
        self.assertEqual(found['details'][0]['statement'],registry['details'][0]['statement'])
        self.assertEqual(found['retrieved_support']['monthly'],registry['details'][0]['source_support'])
        self.assertEqual(found['retrieved_support']['quarterly'],registry['details'][1]['source_support'])
        self.assertNotIn('other',found['retrieved_support'])

    def test_catalog_continues_to_enforce_serialized_byte_limit(self):
        with patch.object(pair,'MAX_WIRE',36):
            compact.check_wire_capacity({'text':'a'*9})
            with self.assertRaisesRegex(RequestCapacityError,'byte limit'):
                compact.check_wire_capacity({'text':'甲'*9})
if __name__=='__main__':unittest.main()
