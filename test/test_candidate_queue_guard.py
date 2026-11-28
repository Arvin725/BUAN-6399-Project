"""Offline regression of the installation guard on native reader/group/review.
All responses and approvals in this file are synthetic engineering fixtures.
"""
import hashlib,json,tempfile,unittest
from pathlib import Path
from contextlib import closing
from unittest.mock import patch
import semantic_product_store as p
import semantic_product_reader as reader
import semantic_product_decisions as d
import semantic_product_quality as quality
from semantic_product_continuation import apply_verified_review
from semantic_resolution import canonical
from candidate_queue_guard import candidate_state


def fixture(wire, *, new_details=False):
    data=json.loads(wire['input'])
    if 'blocks' in data:
        blocks=[]
        for b in data['blocks']:
            text=b['text'];claims=[]
            if 'AI assistant' in text:
                detail=dict(kind='CAPABILITY',modality='OBSERVED',statement=text,**{k:None for k in ('event_when','measurement_start','measurement_end','observation_when','measurement_basis','cumulative_since','period_grain','population','metric','metric_definition','unit','value')})
                claims=[dict(scope='AI',initiative='Example assistant',feature=None,reason='Synthetic test',claim_quote=text,scope_quotes=['AI assistant'],detail=detail)]
            blocks.append(dict(slot=b['slot'],disposition='KEEP' if claims else 'EXCLUDE',basis=text,reason='Synthetic test',claims=claims))
        result=dict(blocks=blocks)
    elif 'targets' in data:
        result=dict(request_id=data['request_id'],verdicts=[dict(target=t['target'],status='SUPPORTED' if new_details else 'CONFIRM_HOLD',reason='Synthetic test',anchors=list(dict.fromkeys(a for m in t['members'] for a in m['anchors']))) for t in data['targets']])
    elif new_details:
        packets=data['packets']; first=packets[0]; first_ref=next(x for x in first['refs'].values() if data['refs'][x]['type']=='anchor')
        initiatives=[dict(identity='local:I1',owner_fact=first['alias'],name='Example assistant',scope='AI',reason='Synthetic test',support=[dict(ref=first_ref,quote=None)],closest_registry_id=None,distinction_reason='Registry empty')]
        groups=[]
        for i,packet in enumerate(packets):
            ref=next(x for x in packet['refs'].values() if data['refs'][x]['type']=='anchor'); text=data['refs'][ref]['text']
            m=dict(fact=packet['alias'],reason='Synthetic test',support=[dict(ref=ref,quote=None)],classification_correction=None,claim=[dict(ref=ref,quote=text)])
            raw=packet['fact']['payload']; detail={k:raw[k] for k in ('kind','modality','statement')}
            groups.append(dict(group=f'G{i}',members=[m],initiative_id='local:I1',feature=None,detail=detail))
        result=dict(request_id=data['request_id'],initiatives=initiatives,new_groups=groups,existing_groups=[],held=[])
    else:
        held=[]
        for packet in data['packets']:
            ref=next(x for x in packet['refs'].values() if data['refs'][x]['type']=='anchor')
            held.append(dict(member=dict(fact=packet['alias'],reason='Synthetic test',support=[dict(ref=ref,quote=None)],classification_correction=None),status='DEFER'))
        result=dict(request_id=data['request_id'],initiatives=[],new_groups=[],existing_groups=[],held=held)
    return dict(status='completed',provider_response_id='fixture_'+hashlib.sha256(canonical(wire).encode()).hexdigest(),reported_model='fixture',raw=json.dumps(result),usage=dict(input_tokens=0,output_tokens=0,total_tokens=0))


class QueueGuard(unittest.TestCase):
    def _native_before_after_and_equal_count_wrong_ids(self, new_details):
        send=lambda wire:fixture(wire,new_details=new_details)
        with tempfile.TemporaryDirectory() as tmp, closing(p.open_product(':memory:')) as db:
            root=Path(tmp);source=root/'synthetic.html';source.write_text(''.join(f'<p>The bank introduced an AI assistant for process number {i}.</p>' for i in range(6)),encoding='utf-8')
            h=reader.register(db,root,source,'Citi','gpt-6-luna',quality_pilot=True);run='fixture-run';n=len(reader._plan(db,h))
            reader.advance(db,root,h,run,n+2,send=send,stop_at=n)
            ids={x for group in d.plan_document(db,h) for x in group};self.assertEqual(len(ids),6)
            q=d.next_quality_group(db,h);self.assertEqual(d.submit(db,run,q,send=send)['status'],'PENDING_REVIEW')
            k=quality.prepare(db,q['request_id']);qr=d.submit(db,run,k,send=send);self.assertEqual(qr['status'],'QUALITY_PENDING_REVIEW')
            active=set(q['fact_ids']);self.assertEqual(len(active),4)
            spec=dict(all_ids=ids,previously_applied=[],reviewing=active)
            # The original count guard conflated four already-journaled facts with two fresh facts.
            self.assertEqual(sum(map(len,d.plan_document(db,h))),2)
            self.assertEqual(candidate_state(db,h,q['request_id'],**spec),dict(total=6,resolved=0,unresolved=6,in_review=4,plannable=2))
            wrong=(active-{next(iter(active))})|{next(iter(ids-active))}
            with self.assertRaisesRegex(ValueError,'Active group candidate identity changed'):
                candidate_state(db,h,q['request_id'],**dict(spec,reviewing=wrong))
            bad_ids=(ids-{next(iter(ids))})|{'not-an-original-candidate'}
            with self.assertRaisesRegex(ValueError,'candidate identity inventory changed|frozen candidate inventory'):
                candidate_state(db,h,q['request_id'],**dict(spec,all_ids=bad_ids))
            with patch.object(d,'plan_document',return_value=[list(active)[:2]]):
                with self.assertRaisesRegex(ValueError,'Plannable candidate identity inventory changed'):
                    candidate_state(db,h,q['request_id'],**spec)
            # Test-only origin override; no real receipt is modified or generated.
            original=d._response
            def origin(row):
                req,raw,o=original(row);return req,raw,'PROVIDER' if req['stage'] in ('EVENT_GROUP','EVENT_QUALITY') else o
            with patch.object(d,'_response',side_effect=origin):
                apply_verified_review(db,h,run,k['request_id'],hashlib.sha256(qr['receipt'].encode()).hexdigest(),'SYNTHETIC QUEUE TEST')
            self.assertEqual(candidate_state(db,h,q['request_id'],applied=True,**spec),dict(total=6,resolved=4,unresolved=2,in_review=0,plannable=2))
            self.assertEqual(d._get(db,k['request_id'])['receipt'],qr['receipt']);self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())
            self.assertFalse(db.in_transaction)
            self.assertEqual(p.product_metrics(db)['details'],4 if new_details else 0)

    def test_native_hold_and_equal_count_wrong_ids(self):
        self._native_before_after_and_equal_count_wrong_ids(False)

    def test_native_four_new_details_and_equal_count_wrong_ids(self):
        self._native_before_after_and_equal_count_wrong_ids(True)
