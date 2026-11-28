"""Isolated Analyze acceptance using exact archived provider receipts."""
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import zipfile

import pytest

from replay_teammate_quality_actual import verify
import semantic_app_run as app
import semantic_product_decisions as decisions
import semantic_product_reader as reader
import semantic_product_store as product
import semantic_product_supplement as supplement
from test_semantic_app_run import fixture


def persist_real_preview(output, prior, baseline):
    def save(db, replay_root, sha):
        target = output / product.AREA
        target.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(target)) as copy:
            db.backup(copy)
        original = reader._original(replay_root, db, sha)
        path = output / original.relative_to(replay_root)
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(original, path)
        return sha

    result = []
    verify(prior, baseline, app_preview=lambda db, root, sha: result.append(save(db, root, sha)))
    return result[0]


@pytest.fixture
def real_preview(tmp_path, monkeypatch):
    source = os.getenv('BANKAI_APP_REPLAY_ARCHIVE')
    if not source:
        pytest.skip('Local genuine provider archive and historical baseline required')
    archive = Path(source)
    h = persist_real_preview(tmp_path, archive / 'BankAI_AI_Teammate_Quality_Resume_Result_20261126_231636_846.zip',
                             archive / 'Codex_Handoff_20261127/historical-replay' / product.AREA)
    monkeypatch.setenv('BANKAI_LOCAL_SOURCE_REVIEWER', 'Offline acceptance operator')
    monkeypatch.delenv('BANKAI_OWNER_APPROVED_APP_REQUEST', raising=False)
    return tmp_path, h, archive


def review_first(root, h):
    before = app.inspect(root, h)
    assert before['reason'] == 'QUALITY_REVIEW' and before['used'] == before['cap'] == 5
    packet = app.source_review_packet(root, h, before['ticket'])
    assert {'SUPPORTED', 'WITHHOLD'} <= {v['verdict'] for v in packet['targets']}
    assert all(source['quote'] for v in packet['targets'] for source in v['sources'])
    with pytest.raises(ValueError, match='confirmation'):
        app.apply_source_review(root, h, before['ticket'], packet['receipt_sha'], 'Trial note')
    with pytest.raises(ValueError, match='hash differs'):
        app.apply_source_review(root, h, before['ticket'], '0' * 64, 'Trial note', confirmed=True)
    return app.apply_source_review(
        root, h, before['ticket'], packet['receipt_sha'],
        'Isolated replay of previously checked launch and WIM plans. General value claim withheld.',
        confirmed=True,
    )


def stage_saved_continuation(root, h, archive, available):
    with zipfile.ZipFile(archive / 'BankAI_AI_Teammate_Continuation_Quality_Result_20261127_004435_441.zip') as saved:
        group, quality = json.loads(saved.read('journal.json'))[-2:]
        link = json.loads(saved.read('quality_links.json'))[-1]
        grant, = json.loads(saved.read('continuation_grants.json'))

    # The current planner may use a newer contract. An already authorized and
    # dispatched historical group must instead retain its exact archived grant.
    # Only run ownership is adapted to the disposable App fixture.
    with closing(product.open_product(root / product.AREA)) as db:
        q = json.loads(group['request'])
        assert decisions.fresh_request(db, q) == q
        assert decisions.wire_for(q, json.loads(group['wire'])['model']) == json.loads(group['wire'])
        current = decisions.next_quality_group(db, h)
        assert available['request_id'] == current['request_id']
        assert set(current['fact_ids']) == set(q['fact_ids'])
        assert grant['document_id'] == h and grant['prior_cap'] == available['cap'] == available['used'] == 5
        assert grant['extra_calls'] == 2 and grant['group_request'] == group['request_id']
        assert json.loads(grant['group_payload']) == q
        with product.store.transaction(db):
            product.store._put(db, 'product_continuation_grant', dict(grant, run_id=available['run_id']))
        state = app.snapshot(db, h)
        assert state['request_id'] == group['request_id'] and state['used'] == 5 and state['cap'] == 7

        # Import recorded failure and exact provider bytes. No reviewed state is seeded.
        with product.store.transaction(db):
            product.store._put(db, 'semantic_proposal', dict(group, run_id=state['run_id'],
                                                           status='VALIDATION_FAILED', error='Unknown candidate alias'))
            for fact in q['fact_ids']:
                product.store._put(db, 'semantic_proposal_fact', dict(request_id=q['request_id'], fact_id=fact))
        decisions.recover_packet_aliases(db, q['request_id'], h)
        request = json.loads(quality['request'])
        assert decisions.fresh_request(db, request) == request
        assert decisions.wire_for(request, json.loads(quality['wire'])['model']) == json.loads(quality['wire'])
        with product.store.transaction(db):
            product.store._put(db, 'semantic_proposal', dict(quality, run_id=state['run_id'],
                                                           status='RECEIVED', error=None))
            product.store._put(db, 'product_quality_link', link)
        assert decisions.check_proposal(db, quality['request_id'])['status'] == 'VALIDATION_FAILED'
    return group, quality


def test_actual_receipts_recover_and_require_source_review(real_preview):
    root, h, archive = real_preview
    available = review_first(root, h)
    assert available['reason'] == 'CONTINUATION_AVAILABLE'
    group, quality = stage_saved_continuation(root, h, archive, available)
    failed = app.inspect(root, h)
    assert failed['reason'] == 'QUALITY_RECOVERY'
    recovered = app.recover_receipt(root, h, failed['ticket'])
    assert recovered['reason'] == 'QUALITY_REVIEW' and recovered['used'] == recovered['cap'] == 7
    packet = app.source_review_packet(root, h, recovered['ticket'])
    reviewed = app.apply_source_review(root, h, recovered['ticket'], packet['receipt_sha'],
                                       'Original replay confirms the supported capabilities and retains the hold.',
                                       confirmed=True)
    assert reviewed['reason'] == 'SUPPLEMENT_PREPARE' and reviewed['used'] == 7
    planned = app.prepare_supplement(root, h, reviewed['ticket'])
    assert planned['reason'] == 'SUPPLEMENT_AVAILABLE'
    assert planned['request_id'] == reviewed['request_id'] and planned['used'] == planned['cap'] == 7
    with closing(product.open_product(root / product.AREA)) as db:
        assert product.product_metrics(db)['details'] == 44
        assert decisions._get(db, quality['request_id'])['receipt'] == quality['receipt']
        assert decisions._get(db, group['request_id'])['receipt'] == group['receipt']
        assert not db.execute('PRAGMA foreign_key_check').fetchall()


def test_supplement_has_own_limit_and_owner_spending_gate(real_preview, monkeypatch):
    root, h, _ = real_preview
    initial = review_first(root, h)
    with closing(product.open_product(root / product.AREA)) as db:
        blocks = reader._source(db, h)['blocks']
        packet = supplement.prepare(db, h, [blocks[0]['id']])
    pending = app.inspect(root, h)
    assert pending['reason'] == 'SUPPLEMENT_AVAILABLE'
    with pytest.raises(ValueError, match='Stale'):
        app.authorize_next_group(root, h, initial['ticket'], confirmed=True)
    with pytest.raises(ValueError, match='Explicit'):
        app.authorize_supplement(root, h, pending['ticket'])
    reserved = app.authorize_supplement(root, h, pending['ticket'], confirmed=True)
    assert reserved['stage'] == 'SUPPLEMENT_READ'
    assert reserved['request_id'] == packet['request_id'] and reserved['used'] == 5 and reserved['cap'] == 6
    monkeypatch.setattr(reader, 'prepare_workspace', lambda *_: None)  # historical replay has no App workspace copy
    with pytest.raises(ValueError, match='Project Owner'):
        app.execute(root, h, reserved['ticket'], confirmed=True)
    calls=[]

    def fake(wire):
        calls.append(wire)
        return fixture(wire)

    saved = app.execute(root, h, reserved['ticket'], confirmed=True, send=fake)
    assert saved['new_attempts'] == len(calls) == 1
    assert saved['next']['reason'] == 'CONTINUATION_AVAILABLE' and saved['next']['used'] == 6
    with closing(product.open_product(root / product.AREA)) as db:
        assert decisions._get(db, packet['request_id'])['status'] == 'SUPPLEMENT_APPLIED'
        assert product.product_metrics(db)['details'] == 41
