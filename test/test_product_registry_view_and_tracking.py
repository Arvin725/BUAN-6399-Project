from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch
import pytest
import semantic_product_tracking_audit as audit
import semantic_product_preview as view
import research_archive as archive


def ep(*evidence):return dict(evidence=list(evidence))


def test_report_order_is_not_event_order():
    year=lambda x:dict(report_fiscal_year=x,source_publication_window=None)
    dated=lambda x,y:dict(report_fiscal_year=None,source_publication_window=(x,y))
    assert audit.report_order(ep(year(2023)),ep(year(2025)))=='EARLIER_REPORT_FIRST'
    assert audit.report_order(ep(year(2025)),ep(year(2023)))=='LATER_REPORT_FIRST'
    assert audit.report_order(ep(year(2023)),ep(year(2023)))=='OVERLAPPING_REPORT_WINDOWS'
    assert audit.report_order(ep(year(2023)),ep(dated('2026-03-26','2026-03-26')))=='UNRESOLVED'
    assert audit.report_order(ep(year(2023),year(2025)),ep(year(2024)))=='OVERLAPPING_REPORT_WINDOWS'
    assert audit.report_order(ep(dated('2022-10-24','2022-10-24')),ep(dated('2023-09-18','2023-09-18')))=='EARLIER_REPORT_FIRST'
    assert audit.report_order(ep(),ep(year(2023)))=='UNRESOLVED'


def test_missing_registry_does_not_fallback():
    with TemporaryDirectory() as t,patch.object(view,'project',side_effect=AssertionError('Legacy fallback is not allowed')):
        with pytest.raises(ValueError,match='not installed'):view.registry_project(Path(t))


def test_primary_routes_share_canonical_reader():
    with TemporaryDirectory() as t:
        root=Path(t);db=root/'output/semantic_review/product.sqlite3';db.parent.mkdir(parents=True);db.touch()
        st=MagicMock();st.radio.side_effect=AssertionError('No historical selector on primary pages')
        with patch('ui_pages._r5_header'),patch.object(archive,'load',side_effect=AssertionError('Legacy archive used')),patch.object(view,'render_dashboard') as dash,patch.object(view,'render') as results:
            archive.render(st,'zh',None,root,None,'overview',MagicMock());dash.assert_called_once_with(st,'zh',root,canonical=True)
            archive.render(st,'en',None,root,None,'results',MagicMock());results.assert_called_once_with(st,'en',root,canonical=True)
        with patch('ui_pages._r5_header'),patch.object(view,'render_dashboard',side_effect=ValueError('invalid')),patch.object(archive,'load',side_effect=AssertionError('Legacy fallback')):
            archive.render(st,'zh',None,root,None,'overview',MagicMock());st.error.assert_called_once()
