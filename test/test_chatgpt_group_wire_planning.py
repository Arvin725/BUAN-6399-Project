"""Regression: capacity is measured on the actual new GROUP wire, not only the batch body."""
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
import pytest
import semantic_product_store as p
import semantic_product_reader as reader
import semantic_product_decisions as decisions
import semantic_reviewed_pair as pair
from semantic_group_plan import V4, journal_request, journal_wire
from semantic_resolution import canonical, RequestCapacityError
from test_candidate_queue_guard import fixture


def registry(tmp_path, db):
    source = tmp_path / 'original.html'
    source.write_text('<p>The bank introduced an AI assistant for operations.</p>', encoding='utf-8')
    h = reader.register(db, tmp_path, source, 'Citi', pair.MODEL, quality_pilot=True)
    n = len(reader._plan(db, h))
    reader.advance(db, tmp_path, h, 'app-common-'+h, n+2, send=fixture, stop_at=n)
    facts = decisions.eligible_document_facts(db, h)
    anchor = p.store.raw_anchors(db, facts[0])[0]
    for i in range(20):
        p.store.add_initiative(db, 'fixture-id-'+str(i), 'Citi', 'Synthetic assistant identity '+str(i), 'AI', actor='fixture', reason='Fixture only', evidence=[anchor])
    db.commit()
    return h, facts


def wire_size(batch):
    return len(canonical(journal_wire(journal_request(batch, V4), pair.MODEL)).encode('utf-8'))


def test_full_group_wire_fallback_before_dispatch(tmp_path):
    with closing(p.open_product(':memory:')) as db:
        h, facts = registry(tmp_path, db)
        full = p.batch.batch_request(db, facts, policy='integration3')
        compact = p.batch.batch_request(db, facts, policy='integration4-compact')
        full_size, compact_size = wire_size(full), wire_size(compact)
        assert compact_size < full_size
        before = list(db.iterdump())
        # The batch body fits, but the complete GROUP wire exceeds this bound.
        with patch.object(pair, 'MAX_WIRE', compact_size):
            chosen = p.batch.batch_request(db, facts, policy='group-auto')
            assert chosen['version'].endswith('-integration4-compact')
            assert wire_size(chosen) <= compact_size
            assert decisions.plan_document(db, h) == [facts]
        assert list(db.iterdump()) == before


def test_all_group_encodings_over_wire_limit_stop_without_losing_candidates(tmp_path):
    with closing(p.open_product(':memory:')) as db:
        h, facts = registry(tmp_path, db)
        before = list(db.iterdump())
        with patch.object(pair, 'MAX_WIRE', 1):
            with pytest.raises(RequestCapacityError):
                decisions.plan_document(db, h)
        assert decisions.eligible_document_facts(db, h) == facts
        assert list(db.iterdump()) == before
