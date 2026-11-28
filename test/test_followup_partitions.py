import unittest,json,copy
from contextlib import closing
from unittest.mock import Mock,patch
from test_product_followup_v2 import fixture,proposal
import semantic_product_store as p
import semantic_product_decisions as j
import semantic_followup_partitions as part
from semantic_resolution import digest,canonical,rebuild_followup

class FollowupPartition(unittest.TestCase):
    def test_selection_replay_and_full_original_evidence(self):
        with closing(fixture()) as db:
            base=p.prepare_followups(db,'program');r=part.plan(db,'program',model='fixture',max_pairs=1)
            self.assertEqual(r['eligible'],len(base['pairs']));self.assertGreater(r['planned'],0)
            self.assertEqual(r['planned']+len(r['blocked']),r['eligible'])
            for b in r['batches']:
                q=b['request'];self.assertEqual(j.fresh_request(db,q),q);self.assertEqual(rebuild_followup(db,q),q)
                for x in q['pairs']:
                    for d in x.values():
                        for ref in base['claim_refs'][d]+base['scope_refs'][d]:self.assertEqual(q['refs'][ref],base['refs'][ref])
            self.assertEqual(p.prepare_followups(db,'program'),base)
            self.assertEqual(r['authority'],'NONE')
    def test_journaled_pairs_not_replanned(self):
        with closing(fixture()) as db:
            q,r=proposal(db);j.start_run(db,'old','fixture',1);send=Mock(return_value=dict(status='completed',raw=json.dumps(r),provider_response_id='fixture'))
            row=j.submit(db,'old',q,send=send);self.assertEqual(row['status'],'PENDING_REVIEW');before=list(db.iterdump())
            plan=part.plan(db,'program',model='fixture',max_pairs=1)
            self.assertEqual(plan['journaled'],1)
            self.assertTrue(all(x!=q['pairs'][0] for b in plan['batches'] for x in b['request']['pairs']));self.assertEqual(before,list(db.iterdump()))
    def test_selected_native_submit_and_approve(self):
        with closing(fixture()) as db:
            old,r=proposal(db);q=p.prepare_followups(db,'program',selected_pairs=old['pairs']);r['request_id']=q['request_id'];j.start_run(db,'new','fixture',1)
            send=Mock(return_value=dict(status='completed',raw=json.dumps(r),provider_response_id='fixture'))
            self.assertEqual(j.submit(db,'new',q,send=send)['status'],'PENDING_REVIEW');self.assertEqual(j.approve(db,q['request_id'],reviewer='fixture'),'REVIEWED');self.assertEqual(j.approve(db,q['request_id'],reviewer='fixture'),'ALREADY_APPLIED');send.assert_called_once()
    def test_invalid_and_capacity(self):
        with closing(fixture()) as db:
            q=p.prepare_followups(db,'program');x=q['pairs'][0]
            for pairs in ([],[x,x],[dict(earlier_id='bogus',later_id=x['later_id'])]):
                with self.assertRaises(ValueError):p.prepare_followups(db,'program',selected_pairs=pairs)
            result=part.plan(db,'program',model='fixture',max_wire=1);self.assertEqual(result['planned'],0);self.assertEqual(len(result['blocked']),result['eligible'])
    def test_unselected_contract_unchanged(self):
        with closing(fixture()) as db:
            for version in ('semantic-resolution-2-followup-product1','semantic-resolution-2-followup-product2'):
                q=p.prepare_followups(db,'program',version=version);self.assertNotIn('selected_pairs',q);self.assertEqual(j.fresh_request(db,q),q)

    def test_paid_response_diagnostics_preserve_exact_rows_and_missing_pairs(self):
        with closing(fixture()) as db:
            _,reply=proposal(db)
            q=p.prepare_followups(db,'program')
            self.assertEqual(len(q['pairs']),2)
            reply['request_id']=q['request_id']
            unexpected=dict(reply['decisions'][0],later_id='unknown')
            reply['decisions'].append(unexpected)
            j.start_run(db,'fixture','fixture',1)
            send=Mock(return_value=dict(status='completed',raw=json.dumps(reply),provider_response_id='fixture'))
            row=j.submit(db,'fixture',q,send=send)
            self.assertEqual(row['status'],'VALIDATION_FAILED')
            before=list(db.iterdump())
            inspected=part.inspect_receipt(db,q['request_id'])
            self.assertEqual([x['status'] for x in inspected['pairs']],['SOURCE_BOUND','MISSING'])
            self.assertEqual(inspected['unbound_responses'],[dict(index=1,reason='UNKNOWN_PAIR')])
            self.assertEqual(inspected['authority'],'NONE')
            self.assertEqual(before,list(db.iterdump()))

    def test_evidence_diagnostic_quarantines_ambiguous_and_unbound_responses(self):
        for failure,expected in (('duplicate','DUPLICATE'),('wrong_quote','INVALID_EVIDENCE')):
            with self.subTest(failure=failure),closing(fixture()) as db:
                q,reply=proposal(db)
                if failure=='duplicate':
                    reply['decisions'].append(copy.deepcopy(reply['decisions'][0]))
                else:
                    reply['decisions'][0]['evidence'][0]['quote']+=' invented'
                j.start_run(db,'fixture','fixture',1)
                send=Mock(return_value=dict(status='completed',raw=json.dumps(reply),provider_response_id='fixture'))
                row=j.submit(db,'fixture',q,send=send)
                self.assertEqual(row['status'],'VALIDATION_FAILED')
                inspected=part.inspect_receipt(db,q['request_id'])
                self.assertEqual(inspected['pairs'][0]['status'],expected)
                self.assertEqual(j._get(db,q['request_id']),row)
if __name__=='__main__':unittest.main()
