"""Real archived inputs, explicit developer fixture decisions, no provider calls.
These are transactional integration tests, not an autonomous model benchmark.
"""
from contextlib import closing
from pathlib import Path
import copy
import json
import sqlite3
import tempfile
import unittest

import semantic_product_store as p
from semantic_batch import batch_request

ROOT=Path(__file__).resolve().parents[1]
ACTOR='Developer source-reviewed integration fixture; not provider output or independent research approval'
LAUNCH='r2f_314a1be78cd3bc3d5166'
ANNUAL='gap_fact_79ef6aa6d3506676807214bfaf613fcf'
MILESTONE='new_65662aa0720938abd9312a8bedd141d64f8183d9bea8885dbd7e58b1866d7978'
REPEAT='new_64cb43a02ba05b227f1eb9d0a635e0cfd46df0d64b4028a7688779a3fc561f72'
MOBILE='new_9de3ca40d958397cd451ec7fa9fb60d23d3355c0596ca5542283c0045d39e679'
SPANISH_USERS='new_59f193363215edebfaa98f64410013038e87c5e31d173100905354fe54b157b8'
SPANISH_INTERACTIONS='new_86c45f1ed92021b319200e3ba409996393461d69d479255bd80ba11efe10017e'

class SharedProductStore(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory()
        cls.path=Path(cls.tmp.name)/'product.sqlite3'
        with closing(p.open_product(cls.path)) as db:
            p.import_history(db,ROOT);p.sync_workspace(db,ROOT)
    @classmethod
    def tearDownClass(cls):cls.tmp.cleanup()
    def setUp(self):
        self.db=p.open_product(':memory:')
        with closing(sqlite3.connect(self.path)) as src:src.backup(self.db)
    def tearDown(self):self.db.close()
    def ev(self,q,f):
        # Cite original fact spans, not the model's generated summary.
        ids=set(p.store.raw_anchors(self.db,f))
        pack=next(x for x in q['packets'] if x['fact']['id']==f)
        return [dict(ref=k,quote=q['refs'][k]['text']) for k in dict.fromkeys(pack['refs'].values()) if q['refs'][k].get('id') in ids]
    def new(self,q,f,i,statement,kind='ADOPTION',**kw):
        return dict(fact_id=f,action='NEW_DETAIL',reason='Explicit source review of this distinct claim for engineering verification.',evidence=self.ev(q,f),initiative=i,feature=None,detail=dict(kind=kind,modality='OBSERVED',statement=statement,**kw))
    def apply(self,q,ds):return p.apply_reviewed_batch(self.db,q,dict(request_id=q['request_id'],decisions=ds),reviewer=ACTOR)
    def init_fargo(self):
        q=p.prepare_batch(self.db,[LAUNCH]);d=self.new(q,LAUNCH,dict(name='Fargo',scope='AI',reason='Original quote explicitly identifies Fargo as AI-powered virtual assistant.',evidence=self.ev(q,LAUNCH)),'Fargo was introduced in April 2023.',kind='DEPLOYMENT',event_start='2023-04-01',event_end='2023-04-30',population='customers')
        result=self.apply(q,[d]);self.assertEqual(self.apply(q,[d]),'ALREADY_APPLIED')
        return result[0]['detail_id'],self.db.execute('SELECT id FROM initiative').fetchone()[0]
    def test_import_retains_candidates_without_promotion(self):
        s=p.summary(self.db)
        self.assertEqual(s['origins'],{'HISTORICAL':1136,'INCREMENTAL':19})
        self.assertEqual(s['ai']['imported_documents'],27)
        self.assertEqual(s['ai']['details'],0)
        self.assertEqual(s['digital']['details'],0)
        self.assertEqual(s['imported_receipts'],329)
        self.assertEqual(p.sync_workspace(self.db,ROOT),0)
        p.import_history(self.db,ROOT)
        self.assertEqual(p.summary(self.db),s)
        self.assertEqual(self.db.execute('PRAGMA foreign_key_check').fetchall(),[])
        pending=set(p.pending_facts(self.db));self.assertIn(MOBILE,pending);self.assertIn(LAUNCH,pending)
        self.assertFalse(pending & {x[0] for x in self.db.execute("SELECT fact_id FROM candidate_input WHERE input_status='EXCLUDE'")})
        self.assertEqual(len(pending),739)
    def test_packet_preserves_historical_measurement_and_original_refs(self):
        q=p.prepare_batch(self.db,[ANNUAL]);packet=q['packets'][0];ob=packet['prior_reading']['observations'][0]
        self.assertEqual(ob['detail']['measurement_end'],'2025-12-31');self.assertEqual(ob['scope'],'AI')
        self.assertTrue(ob['source_refs']['claim']);self.assertTrue(self.ev(q,ANNUAL))
        self.assertNotIn('prior_reading',batch_request(self.db,[ANNUAL])['packets'][0])
    def test_cross_source_identity_duplicate_and_followup(self):
        launch,iid=self.init_fargo()
        q=p.prepare_batch(self.db,[ANNUAL]);annual=self.new(q,ANNUAL,dict(existing_id=iid),'Fargo handled nearly 600 million autonomous customer interactions in 2025.',population='customers',metric='autonomous customer interactions',metric_definition='Interactions handled autonomously by Fargo',unit='interactions',value='nearly 600 million',measurement_basis='PERIOD',measurement_grain='YEAR',measurement_start='2025-01-01',measurement_end='2025-12-31')
        annual_id=self.apply(q,[annual])[0]['detail_id']
        q=p.prepare_batch(self.db,[MILESTONE,REPEAT,MOBILE]);first=self.new(q,MILESTONE,dict(existing_id=iid),'Fargo has supported more than one billion interactions since launch.',population='customers',metric='customer interactions',unit='interactions',value='more than 1 billion',measurement_basis='CUMULATIVE',measurement_origin='since launch')
        repeat=dict(fact_id=REPEAT,action='SAME_EVENT',reason='The executive quote restates the same milestone within the same disclosure; keep the more-than qualifier from the lead claim.',evidence=self.ev(q,REPEAT),existing_detail_id='local:'+MILESTONE)
        excluded=dict(fact_id=MOBILE,action='OUT_OF_SCOPE',reason='This claim is about overall mobile app users, not Fargo or a concrete AI transformation initiative.',evidence=self.ev(q,MOBILE))
        result=self.apply(q,[first,repeat,excluded]);self.assertEqual(result[0]['detail_id'],result[1]['detail_id'])
        self.assertEqual(self.apply(q,[first,repeat,excluded]),'ALREADY_APPLIED')
        rows=p.product_records(self.db);self.assertEqual(len(rows),1);self.assertEqual(len(rows[0]['details']),3)
        milestone=next(x for x in rows[0]['details'] if x['id']==result[0]['detail_id']);self.assertEqual(len(milestone['evidence']),2)
        self.assertEqual(milestone['value'],'more than 1 billion')
        self.assertEqual(p.summary(self.db)['decisions'],{'ACCEPTED':4,'EXCLUDED':1})
        # A real launch -> subsequent 2025 measured use; cumulative 2026 value
        # is not an annual-period metric and its observation date is unknown.
        t=p.prepare_followups(self.db,iid,launch);decisions=[]
        for pair in t['pairs']:
            a,b=pair['earlier_id'],pair['later_id'];ev=[dict(ref=k,quote=t['refs'][k]['text']) for x in (a,b) for k in t['claim_refs'][x]]
            if b==annual_id:decisions.append(dict(pair,action='LINK',kind='OBSERVED_USAGE',time_basis='EVENT_TO_MEASUREMENT',reason='The dated launch precedes the observed 2025 customer usage period.',evidence=ev))
            else:decisions.append(dict(pair,action='DEFER',reason='Do not invent an observation cutoff for the cumulative milestone.',evidence=ev))
        ans=dict(request_id=t['request_id'],decisions=decisions)
        self.assertEqual(p.apply_reviewed_followups(self.db,t,ans,reviewer=ACTOR),'REVIEWED')
        self.assertEqual(p.apply_reviewed_followups(self.db,t,ans,reviewer=ACTOR),'ALREADY_APPLIED')
        self.assertEqual(p.summary(self.db)['ai']['followed_details'],1)
        self.assertEqual(len(p.product_records(self.db)[0]['links']),1)
        # State survives close/reopen, not just an in-memory return value.
        with tempfile.TemporaryDirectory() as temp:
            file=Path(temp)/'copy.sqlite3'
            with closing(sqlite3.connect(file)) as disk:self.db.backup(disk)
            with closing(p.open_product(file)) as reopened:self.assertEqual(p.product_records(reopened),p.product_records(self.db))
    def test_atomic_error_and_stale_request_no_partial_write(self):
        _,iid=self.init_fargo();q=p.prepare_batch(self.db,[MILESTONE,REPEAT]);first=self.new(q,MILESTONE,dict(existing_id=iid),'Fargo has supported more than one billion interactions.')
        bad=dict(fact_id=REPEAT,action='SAME_EVENT',reason='Engineering invalid binding.',evidence=self.ev(q,REPEAT),existing_detail_id='nonexistent')
        before=p.summary(self.db)
        with self.assertRaises(ValueError):self.apply(q,[first,bad])
        self.assertEqual(p.summary(self.db),before)
        self.assertEqual(len(p.product_records(self.db)[0]['details']),1)
        q2=p.prepare_batch(self.db,[MILESTONE]);self.apply(q2,[first])
        with self.assertRaises(ValueError):self.apply(q,[first,bad])
    def test_real_shared_sentence_requires_explicit_atomic_spans(self):
        _,iid=self.init_fargo();q=p.prepare_batch(self.db,[SPANISH_USERS,SPANISH_INTERACTIONS]);ev=self.ev(q,SPANISH_USERS)
        self.assertEqual(p.store.raw_anchors(self.db,SPANISH_USERS),p.store.raw_anchors(self.db,SPANISH_INTERACTIONS))
        a=self.new(q,SPANISH_USERS,dict(existing_id=iid),'More than 3 million Spanish-speaking customers used Fargo.',metric='customers',unit='customers',value='More than 3 million')
        b=self.new(q,SPANISH_INTERACTIONS,dict(existing_id=iid),'Over 160 million interactions by Spanish-speaking customers.',metric='interactions',unit='interactions',value='Over 160 million')
        with self.assertRaisesRegex(ValueError,'span already assigned'):self.apply(q,[a,b])
        self.assertEqual(len(p.product_records(self.db)[0]['details']),1)
        # Use the existing compound-claim contract, not a hardcoded product rule.
        q=p.prepare_batch(self.db,[SPANISH_USERS,SPANISH_INTERACTIONS]);parts=[]
        for item,quote in ((a,'More than 3 million Spanish‑speaking customers have used\nFargo'),(b,'engaging with the virtual assistant over 160 million times')):
            self.assertIn(quote,ev[0]['quote']);item=dict(item);item.pop('fact_id');item['evidence']=self.ev(q,SPANISH_USERS);item['claim']=[dict(ref=item['evidence'][0]['ref'],quote=quote)];parts.append(item)
        split=dict(fact_id=SPANISH_USERS,action='SPLIT',reason='Two distinct metric numerators in one source sentence, not two copies of one event.',parts=parts)
        deferred=dict(fact_id=SPANISH_INTERACTIONS,action='DEFER',reason='Second raw card shares the original full sentence; distinct measures already represented by explicit split spans, avoid adding another counted detail until duplicate-span attachment is supported.',evidence=self.ev(q,SPANISH_INTERACTIONS))
        self.apply(q,[split,deferred]);self.assertEqual(len(p.product_records(self.db)[0]['details']),3)
        self.assertEqual(p.summary(self.db)['decisions'],{'ACCEPTED':2,'PENDING':1})
        q=p.prepare_batch(self.db,[SPANISH_INTERACTIONS]);again=self.new(q,SPANISH_INTERACTIONS,dict(existing_id=iid),'Over 160 million interactions by Spanish-speaking customers.',metric='interactions',unit='interactions',value='Over 160 million')
        with self.assertRaisesRegex(ValueError,'span already assigned'):self.apply(q,[again])
        self.assertEqual(len(p.product_records(self.db)[0]['details']),3)

    def test_saved_upload_recovery_without_redispatch(self):
        from unittest.mock import Mock, patch
        import semantic_documents as w
        import semantic_incremental as i
        import zipfile
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);target=root/p.AREA;target.parent.mkdir(parents=True)
            with closing(w.open_store(root)):pass
            with closing(p.open_product(target)):pass
            archive=next((ROOT/w.AREA/'runs').glob('*.zip'))
            with zipfile.ZipFile(archive) as z:
                cfg=json.loads(z.read('run.json'));source=root/Path(cfg['source_name']).name
                source.write_bytes(z.read('original'+source.suffix.lower()))
            # Actual archived PDF; intentionally synthetic provider decision.
            # This tests the persistence/recovery path, not semantic accuracy.
            def fake(wire):
                payload=json.loads(wire['input']);rows=[]
                for b in payload['blocks']:
                    rows.append(dict(slot=b['slot'],disposition='EXCLUDE',basis=b['text'],reason='Transport-only fixture, not semantic classification.',claims=[]))
                return dict(status='completed',provider_response_id='fixture_'+i.digest(wire),reported_model='fixture',raw=json.dumps(dict(blocks=rows)),usage=dict(input_tokens=1,output_tokens=1,total_tokens=2),seconds=0)
            send=Mock(side_effect=fake);history=lambda _: ([],{},set(),'fixture-base')
            args=(root,source,cfg['bank'],cfg['published'],cfg['url'],'fixture',40,send)
            with patch.object(p,'sync_workspace',side_effect=RuntimeError('simulated storage interruption')):
                first=w.ingest(*args,history_loader=history)
            self.assertEqual(first['status'],'SAVED_PROPOSALS');self.assertEqual(first['product_sync'],'PENDING_RECOVERY');calls=send.call_count
            self.assertGreater(calls,0)
            second=w.ingest(*args,history_loader=history)
            self.assertEqual(second['status'],'ALREADY_PRESENT');self.assertEqual(second['product_sync'],'IMPORTED');self.assertEqual(send.call_count,calls)
            third=w.ingest(*args,history_loader=history)
            self.assertEqual(third['product_sync'],'ALREADY_PRESENT_OR_HISTORICAL');self.assertEqual(send.call_count,calls)
            with closing(p.open_product(target)) as db:
                self.assertEqual(p.summary(db)['ai']['imported_documents'],1)
                self.assertEqual(p.summary(db)['ai']['details'],0)

if __name__=='__main__':unittest.main()
