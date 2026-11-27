"""Exact real supplemental request coverage; no API or semantic auto-approval."""
import copy,json,os,zipfile
import pytest
from semantic_product_supplement import audit_source_coverage

@pytest.fixture
def source():
    path=os.environ.get('BANKAI_EVENT_GROUP_RESULT')
    if not path:pytest.skip('Set BANKAI_EVENT_GROUP_RESULT to original result ZIP')
    with zipfile.ZipFile(path) as z:
        q=json.loads(json.loads(z.read('journal.json'))[6]['request'])
        cards=[c for c in json.loads(z.read('cards.json')) if c.get('request_id')==q['request_id']]
    return q,cards

def test_actual_missing_cross_page_estimate(source):
    q,cards=source;a=audit_source_coverage(q,cards)
    assert a['window_chars']==500 and a['covered_chars']==253
    assert len(a['uncovered'])==1
    gap=a['uncovered'][0]
    assert 'a third of the\ntime to qualify' in gap['text']
    assert {p['page'] for p in gap['parts']}=={4,5}
    assert 'faster releases' in gap['text']

def test_no_returned_claims_does_not_mean_read_complete(source):
    q,_=source;a=audit_source_coverage(q,[])
    assert a['covered_chars']==0 and a['uncovered'][0]['text']==q['payload']['blocks'][0]['text']

def test_reject_tampered_evidence(source):
    q,cards=source;cards=copy.deepcopy(cards);cards[0]['joined_evidence'][0]['quote']='changed'
    with pytest.raises(ValueError,match='differs'):audit_source_coverage(q,cards)
