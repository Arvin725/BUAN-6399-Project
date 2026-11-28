from pathlib import Path
from unittest.mock import MagicMock,patch
from contextlib import closing
import sqlite3,shutil,os
import pytest
import research_archive as archive
import semantic_document_ui as ui
import semantic_product_preview as view
import semantic_product_store as product
import semantic_product_reader as reader
from product_release_audit import research_crosswalk


def test_primary_routes_ignore_stale_preview_or_legacy_state(tmp_path):
    st=MagicMock();st.session_state={'research_lane_product_overview':'reviewed_timeline','bankai_analysis_route':'legacy'}
    st.radio.side_effect=AssertionError('No historical route selector')
    from ui_pages import render_page
    with patch('ui_pages._r5_header'),patch.object(archive,'load',side_effect=AssertionError('No archive fallback')),patch.object(view,'project',side_effect=AssertionError('No preview fallback')),patch.object(view,'render_dashboard') as dash,patch.object(view,'render') as result,patch.object(ui,'render_library') as library,patch.object(ui,'render_common') as analyze:
        for page in ('overview','results','library','analyze'):render_page(st,'en',None,tmp_path,None,page)
        dash.assert_not_called();assert result.call_count==2
        result.assert_called_with(st,'en',tmp_path,canonical=True);library.assert_called_once_with(st,'en',tmp_path);analyze.assert_called_once_with(st,'en',tmp_path)
    from ui_pages import MAIN_PAGES, PAGES, go
    assert MAIN_PAGES==('results','analyze','library')
    assert PAGES['results']==('研究洞察','Research Insights')
    go(st,'overview');assert st.session_state['m4_nav']=='results'


def test_no_registry_no_paid_fallback(tmp_path):
    with patch.object(reader,'advance',side_effect=AssertionError('No dispatch')):
        with pytest.raises(ValueError,match='not installed'):ui.register_common(tmp_path,'new.txt',b'new','Citi')
        assert not (tmp_path/product.AREA).exists()


def test_registration_uses_shared_reader_and_preserves_actual_baseline(tmp_path):
    if 'BANKAI_REVIEW_BASELINE' not in os.environ:pytest.skip('Actual baseline required')
    base=Path(os.environ['BANKAI_REVIEW_BASELINE']);root=tmp_path
    # Copy only frozen DB and workspace; historical originals not modified.
    path=root/product.AREA;path.parent.mkdir(parents=True)
    with closing(sqlite3.connect((base/product.AREA).as_uri()+'?mode=ro',uri=True)) as src,closing(sqlite3.connect(path)) as dst:src.backup(dst)
    shutil.copytree(base/product.documents.AREA,root/product.documents.AREA)
    for p in base.glob('output\\semantic_review\\documents\\*.zip'):shutil.copy2(p,root/p.name)
    # Backslash-path aliases from the Windows snapshot exist at root on Linux.
    with closing(sqlite3.connect(product.documents.database(root))) as ws:
        for artifact, in ws.execute('SELECT artifact FROM document'):
            from semantic_product_store import relative_artifact
            orig=relative_artifact(base,artifact);target=root/artifact.replace(chr(92),'/')
            if not target.exists():target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(orig,target)
    before=view.registry_project(root)
    with closing(sqlite3.connect(path)) as db:
        prior_counts=[db.execute('SELECT COUNT(*) FROM '+table).fetchone()[0]
                      for table in ('semantic_run','semantic_proposal','product_quality_pilot')]
    raw=b'Example engineering test only. A bank is evaluating a new assistant. This is not evidence of a real bank initiative.'
    with patch.object(reader,'advance',side_effect=AssertionError('No dispatch')):
        out=ui.register_common(root,'intake_test.txt',raw,'Citi');assert out['status']=='PLAN_SAVED' and out['paid_calls']==0
        assert out['plan']['planned_read_calls']>=1
        again=ui.register_common(root,'intake_test.txt',raw,'Citi');assert again['status']=='ALREADY_IMPORTED'
        with pytest.raises(ValueError,match='different registered bank'):ui.register_common(root,'intake_test.txt',raw,'Wells_Fargo')
    after=view.registry_project(root)
    assert view.counts(after)==dict(view.counts(before),analyzed=view.counts(before)['analyzed']+1)
    row=next(x for x in after['catalog'] if x['document']==out['document_sha']);assert row['accepted_details']==0 and not row['reading']['reading_complete']
    with closing(sqlite3.connect(path)) as db:
        assert db.execute('SELECT COUNT(*) FROM semantic_run').fetchone()[0]==prior_counts[0]
        assert db.execute('SELECT COUNT(*) FROM semantic_proposal').fetchone()[0]==prior_counts[1]
        assert db.execute('SELECT COUNT(*) FROM product_quality_pilot').fetchone()[0]==prior_counts[2]+1
        assert not db.execute('PRAGMA foreign_key_check').fetchall()


def test_crosswalk_preserves_all_research_rows_and_no_approval():
    if 'BANKAI_REVIEW_BASELINE' not in os.environ:pytest.skip('Actual baseline required')
    root=Path(os.environ['BANKAI_REVIEW_BASELINE'])
    with closing(sqlite3.connect((root/product.AREA).as_uri()+'?mode=ro',uri=True)) as db:
        result=research_crosswalk(db,root)
    assert result['origin_leads']==78 and result['exploratory_rows']==22 and result['prior_formal_rows']==0
    assert result['exact_candidate_matches']==74 and result['exact_accepted_matches']==2
    assert all(r['matches'] for r in result['rows'] if r['exploratory_coded'])


def test_verified_original_rejects_changed_or_outside_file(tmp_path):
    import hashlib,zipfile
    raw=b'actual original fixture';h=hashlib.sha256(raw).hexdigest();f=tmp_path/'example.txt';f.write_bytes(raw)
    row=dict(path='example.txt',document=h,name='example.txt')
    assert ui.verified_original(tmp_path,row)==('example.txt',raw)
    f.write_bytes(b'changed')
    with pytest.raises(ValueError,match='hash differs'):ui.verified_original(tmp_path,row)
    with pytest.raises(ValueError,match='unavailable'):ui.verified_original(tmp_path,dict(row,path='../outside.txt'))
    with zipfile.ZipFile(tmp_path/'source.zip','w') as z:z.writestr('original.txt',raw)
    assert ui.verified_original(tmp_path,dict(row,path='source.zip'))==('example.txt',raw)
