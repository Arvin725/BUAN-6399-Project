"""Offline compiler regression against a real exported group receipt.
No database writes, approval, or provider dispatch. Run with two export paths.
"""
import argparse, copy, json, zipfile
from semantic_group_plan import compile_plan, resolve_packet_aliases
from semantic_product_quality import _targets


def reject(fn):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError('Invalid candidate reference accepted')


def verify(result, prior):
    with zipfile.ZipFile(result) as z, zipfile.ZipFile(prior) as old:
        assert z.testzip() is None and old.testzip() is None
        journal=json.loads(z.read('journal.json'))
        earlier=json.loads(old.read('journal.json'))
        fields=('request_id','request','wire','wire_sha','receipt','provider_id','run_id')
        assert all(all(a[k]==b[k] for k in fields) for a,b in zip(earlier,journal))
        for file in ('cards.json','dispositions.json'):
            assert json.loads(z.read(file))==json.loads(old.read(file))
        for derivative in json.loads(z.read('group_derivatives.json')):
            row=next(r for r in journal if r['request_id']==derivative['request_id'])
            q=json.loads(row['request']); raw=json.loads(json.loads(row['receipt'])['provider']['raw'])
            assert compile_plan(q['batch'],q['group'],raw)==json.loads(derivative['compiled'])
        row=journal[-1]; q=json.loads(row['request']); raw=json.loads(json.loads(row['receipt'])['provider']['raw'])
        original=copy.deepcopy(raw)
        projection,changes=resolve_packet_aliases(q['group'],raw)
        assert raw==original and changes
        compiled=compile_plan(q['batch'],q['group'],raw)
        targets=_targets(q['group'],projection)
        assert {d['fact_id'] for d in compiled['decisions']}==set(q['fact_ids'])
        assert sum(len(t['members']) for t in targets.values())==len(q['fact_ids'])
        assert compile_plan(q['batch'],q['group'],projection)==compiled
        bad=copy.deepcopy(raw);bad['held'][0]['member']['fact']='unknown_candidate_id'
        reject(lambda:compile_plan(q['batch'],q['group'],bad))
        bad=copy.deepcopy(raw);bad['held'][0]['member']['fact']=bad['new_groups'][0]['members'][0]['fact']
        reject(lambda:compile_plan(q['batch'],q['group'],bad))
        print('PASS: original receipts unchanged, prior derivative identical, exact ID projection, complete quality targets, unknown and duplicate rejected. Compiler-only; no database or provider verification.')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('result');p.add_argument('prior');a=p.parse_args();verify(a.result,a.prior)
