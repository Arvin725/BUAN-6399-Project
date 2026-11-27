"""Actual archived inputs; injected semantic decisions are engineering fixtures only."""
from contextlib import closing
from pathlib import Path
import json
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock

import semantic_product_store as p
import semantic_product_migration as migration
import semantic_product_decisions as decisions
import semantic_product_preview as preview
from semantic_resolution import digest

ROOT=Path(__file__).resolve().parents[1]
FARGO_REPEAT='new_64cb43a02ba05b227f1eb9d0a635e0cfd46df0d64b4028a7688779a3fc561f72'
FARGO_TARGET='new_65662aa0720938abd9312a8bedd141d64f8183d9bea8885dbd7e58b1866d7978'
CITI_REPEAT='new_03c4e7e850d91c2945418244ec5bdd7b0ef8fe0475634214656e03a53e72a4fa'
CITI_TARGET='new_e69b91cb47ca7a962f2746469c1467140ccf5ddf181866a206d9f22d5e6eedcc'
SMART='gap_fact_7f352baf0bea1973bf487e4da2acfeaf'
ACTOR='Engineering fixture source review; not autonomous model result'

class ProductMigration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory()
        cls.base=Path(cls.temp.name)/'base.sqlite3'
        with closing(p.open_product(cls.base)) as db:
            p.import_history(db,ROOT);p.sync_workspace(db,ROOT)
            cls.result=migration.migrate_reviewed(db,ROOT)
    @classmethod
    def tearDownClass(cls):cls.temp.cleanup()
    def setUp(self):
        self.db=p.open_product(':memory:')
        with closing(sqlite3.connect(self.base)) as src:src.backup(self.db)
    def tearDown(self):self.db.close()
    def evidence(self,q,f):
        ids=set(p.store.raw_anchors(self.db,f));pack=next(x for x in q['packets'] if x['fact']['id']==f)
        return [dict(ref=k,quote=q['refs'][k]['text']) for k in dict.fromkeys(pack['refs'].values()) if q['refs'][k].get('id') in ids]
    def duplicate(self,q,f,target):
        return dict(fact_id=f,action='SAME_EVENT',reason='Source review fixture: the same disclosure and milestone or scheduled rollout, not a new event.',evidence=self.evidence(q,f),existing_detail_id=target)
    def fixture(self,q,ds):
        return Mock(return_value=dict(status='completed',provider_response_id='engineering_fixture_'+q['request_id'],reported_model='engineering_fixture',raw=json.dumps(dict(request_id=q['request_id'],decisions=ds)),usage=dict(input_tokens=0,output_tokens=0,total_tokens=0),seconds=0))
    def run_id(self,cap=2):return decisions.start_run(self.db,'fixture-run','engineering_fixture',cap)
    def test_migration_source_and_bank_parity(self):
        v=preview.project(ROOT)
        self.assertEqual(self.result['status'],'MIGRATED')
        self.assertEqual(self.result['newly_indexed_receipts'],85)
        self.assertEqual(p.summary(self.db)['imported_receipts'],414)
        self.assertEqual(p.summary(self.db)['decisions'],{'ACCEPTED':39})
        self.assertEqual(len(p.pending_facts(self.db)),703)
        rows=p.product_records(self.db)
        old={d['id']:d for x in v['programs'] for d in x['details']}
        self.assertEqual({d['id'] for x in rows for d in x['details']},set(old))
        for x in rows:
            for d in x['details']:
                self.assertEqual((d['statement'],d['kind'],d['modality']),tuple(old[d['id']][k] for k in ('statement','kind','modality')))
                for a in d['evidence']:
                    b=self.db.execute('SELECT text FROM source_block WHERE document_id=? AND block_id=? AND block_sha=?',(a['document_id'],a['block_id'],a['block_sha'])).fetchone()[0]
                    self.assertEqual(b[a['start']:a['end']],a['quote'])
        self.assertEqual(dict(self.db.execute('SELECT relation,COUNT(*) FROM product_relation GROUP BY relation')),{'DETAIL_FOLLOWUP':8,'PROGRAM_HISTORY':11,'PROGRAM_PROGRESS':2})
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM followup').fetchone()[0],0)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM integration_decision d JOIN candidate_input c ON d.fact_id=c.fact_id WHERE c.input_status='QUARANTINED'").fetchone()[0],3)
        self.assertEqual(self.db.execute('PRAGMA foreign_key_check').fetchall(),[])
        before=p.summary(self.db);self.assertEqual(migration.migrate_reviewed(self.db,ROOT)['status'],'ALREADY_MIGRATED');self.assertEqual(before,p.summary(self.db))
    def test_duplicate_proposals_do_not_auto_publish(self):
        rid=self.run_id();before=p.product_metrics(self.db)
        for fid,target in ((FARGO_REPEAT,FARGO_TARGET),(CITI_REPEAT,CITI_TARGET)):
            q=p.prepare_batch(self.db,[fid]);send=self.fixture(q,[self.duplicate(q,fid,target)])
            original_refs=self.db.execute('SELECT COUNT(*) FROM detail_evidence WHERE detail_id=?',(target,)).fetchone()[0]
            row=decisions.submit(self.db,rid,q,send=send)
            self.assertEqual(row['status'],'PENDING_REVIEW',row['error'])
            self.assertEqual(json.loads(row['receipt'])['origin'],'ENGINEERING_FIXTURE')
            self.assertEqual(p.product_metrics(self.db),before)
            self.assertEqual(self.db.execute('SELECT COUNT(*) FROM detail_evidence WHERE detail_id=?',(target,)).fetchone()[0],original_refs)
            self.assertEqual(decisions.submit(self.db,rid,q,send=send)['status'],'PENDING_REVIEW');self.assertEqual(send.call_count,1)
            outcome=decisions.approve(self.db,q['request_id'],reviewer=ACTOR)
            self.assertEqual(outcome[0]['detail_id'],target)
            self.assertEqual(decisions.approve(self.db,q['request_id'],reviewer=ACTOR),'ALREADY_APPLIED')
            self.assertEqual(self.db.execute('SELECT COUNT(*) FROM detail_evidence WHERE detail_id=?',(target,)).fetchone()[0],original_refs+1)
            self.assertEqual(self.db.execute('SELECT origin FROM integration_decision WHERE fact_id=?',(fid,)).fetchone()[0],'ENGINEERING_FIXTURE_REVIEW')
            self.assertEqual(p.product_metrics(self.db),before)
        q=p.prepare_batch(self.db,[SMART]);send=Mock()
        with self.assertRaisesRegex(ValueError,'call limit'):decisions.submit(self.db,rid,q,send=send)
        send.assert_not_called()
    def test_real_source_new_initiative_through_same_writer(self):
        rid=self.run_id(1);q=p.prepare_batch(self.db,[SMART]);ev=self.evidence(q,SMART)
        self.assertTrue(any('2.5 million times' in x['quote'] and 'conversational AI' in x['quote'] for x in ev))
        response=dict(fact_id=SMART,action='NEW_DETAIL',reason='Source review fixture: actual use of the named AI assistant; not internal code tools.',evidence=ev,initiative=dict(name='U.S. Bank Smart Assistant',scope='AI',reason='Original claim explicitly names the assistant and conversational AI.',evidence=ev),feature=None,detail=dict(kind='ADOPTION',modality='OBSERVED',statement='U.S. Bank Smart Assistant is used 2.5 million times monthly through the website and mobile app.',metric='assistant uses',unit='times per month',value='2.5 million',measurement_basis='PERIOD',measurement_grain='OTHER'))
        send=self.fixture(q,[response]);before=p.product_metrics(self.db)
        row=decisions.submit(self.db,rid,q,send=send);self.assertEqual(row['status'],'PENDING_REVIEW',row['error']);self.assertEqual(p.product_metrics(self.db),before)
        decisions.approve(self.db,q['request_id'],reviewer=ACTOR)
        after=p.product_metrics(self.db);self.assertEqual(after['initiatives'],before['initiatives']+1);self.assertEqual(after['details'],before['details']+1)
        self.assertEqual(after['followed_details'],before['followed_details'])
        with tempfile.TemporaryDirectory() as t:
            disk=Path(t)/'reopened.sqlite3'
            with closing(sqlite3.connect(disk)) as dest:self.db.backup(dest)
            with closing(p.open_product(disk)) as reopened:
                self.assertEqual(p.product_metrics(reopened),after);self.assertEqual(decisions._get(reopened,q['request_id'])['status'],'APPLIED')
    def test_bad_response_and_regroup_never_redispatch(self):
        rid=self.run_id();q=p.prepare_batch(self.db,[FARGO_REPEAT]);item=self.duplicate(q,FARGO_REPEAT,'not-an-id');send=self.fixture(q,[item]);before=p.product_metrics(self.db)
        row=decisions.submit(self.db,rid,q,send=send);self.assertEqual(row['status'],'VALIDATION_FAILED');self.assertTrue(row['receipt']);self.assertEqual(p.product_metrics(self.db),before)
        with self.assertRaises(ValueError):decisions.approve(self.db,q['request_id'],reviewer=ACTOR)
        self.assertEqual(decisions.submit(self.db,rid,q,send=send)['status'],'VALIDATION_FAILED');self.assertEqual(send.call_count,1)
        changed=p.prepare_batch(self.db,[FARGO_REPEAT],window=7)
        with self.assertRaisesRegex(ValueError,'journaled proposal'):decisions.submit(self.db,rid,changed,send=send)
        self.assertEqual(send.call_count,1)
    def test_unknown_dispatch_blocks_later_calls(self):
        rid=self.run_id();q=p.prepare_batch(self.db,[FARGO_REPEAT]);send=Mock(side_effect=TimeoutError('lost response'))
        row=decisions.submit(self.db,rid,q,send=send);self.assertEqual(row['status'],'UNKNOWN_DISPATCH');self.assertEqual(decisions.submit(self.db,rid,q,send=send)['status'],'UNKNOWN_DISPATCH')
        next_q=p.prepare_batch(self.db,[CITI_REPEAT]);other=Mock()
        with self.assertRaisesRegex(ValueError,'Unresolved dispatch'):decisions.submit(self.db,rid,next_q,send=other)
        self.assertEqual(send.call_count,1);other.assert_not_called()
    def test_followups_exclude_migrated_pairs_and_focus(self):
        iid=self.db.execute('SELECT initiative_id FROM detail WHERE id=?',(FARGO_TARGET,)).fetchone()[0]
        q=p.prepare_followups(self.db,iid,touched_id=FARGO_TARGET)
        self.assertTrue(q['pairs']);self.assertTrue(all(FARGO_TARGET in (x['earlier_id'],x['later_id']) for x in q['pairs']))
        old=set(map(tuple,self.db.execute('SELECT earlier_id,later_id FROM product_relation')))
        self.assertFalse(old&{(x['earlier_id'],x['later_id']) for x in q['pairs']})
        ds=[]
        for pair in q['pairs']:
            ev=[dict(ref=k,quote=q['refs'][k]['text']) for x in (pair['earlier_id'],pair['later_id']) for k in q['claim_refs'][x]]
            ds.append(dict(pair,action='DEFER',reason='Engineering fixture only; do not infer precise metric dates.',evidence=ev))
        before=p.product_metrics(self.db);send=self.fixture(q,ds);row=decisions.submit(self.db,self.run_id(1),q,send=send)
        self.assertEqual(row['status'],'PENDING_REVIEW',row['error']);decisions.approve(self.db,q['request_id'],reviewer=ACTOR);self.assertEqual(p.product_metrics(self.db),before)

if __name__=='__main__':unittest.main()
