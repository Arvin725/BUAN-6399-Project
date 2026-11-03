"""Offline UI contract tests; no Streamlit installation or OpenAI key needed."""
from __future__ import annotations

import ast
import unittest
from pathlib import Path
from types import SimpleNamespace

SCRIPT = Path(__file__).resolve().parents[1] / "demo" / "research_workbench.py"


def load_pure_functions():
    parsed = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    functions = [n for n in parsed.body if isinstance(n, ast.FunctionDef)
                 and n.name in {"safe_featured", "export_report"}]
    names = {n.name for n in functions}
    if names != {"safe_featured", "export_report"}:
        raise AssertionError("Missing expected UI data-contract functions")
    selected = ast.Module(body=functions, type_ignores=[])
    ns = {"TYPE_LABEL": {"ADOPTION":"採用與使用"}}
    exec(compile(selected, str(SCRIPT), "exec"), ns)
    return ns


def value(name):
    return SimpleNamespace(value=name)


def e(eid, initiative, attribution, evidence_type="ADOPTION", support="EXACT"):
    return SimpleNamespace(
        evidence_id=eid, initiative_id=initiative, evidence_type=value(evidence_type),
        source_support_status=value(support), product_attribution_status=value(attribution),
        verbatim_quote="Example documented quote", document_id="d", source_locator="p. 3",
    )


class UIContractTests(unittest.TestCase):
    def setUp(self):
        self.ns=load_pure_functions()

    def test_featured_rejects_generic_kpi_and_missing_source(self):
        batch = SimpleNamespace(evidence=[
            e("good","init","SUPPORTED"),
            e("generic",None,"NOT_CHECKED"),
            e("ambiguous","init","AMBIGUOUS"),
            e("unverified","init","SUPPORTED",support="NOT_FOUND"),
            e("context","init","SUPPORTED",evidence_type="CONTEXT"),
            e("blocked","init","SUPPORTED"),
        ])
        selected=self.ns["safe_featured"](batch,{"blocked_ids":["blocked"]})
        self.assertEqual([x.evidence_id for x in selected],["good"])

    def test_report_labels_unapproved_and_contains_source(self):
        batch = SimpleNamespace(
            documents=[SimpleNamespace(document_id="d",filename="New_Bank.pdf",publication_date=None,
                                       parser_status=value("PARTIAL"))],
            initiatives=[SimpleNamespace(initiative_id="init",canonical_name="New Assistant")],
            evidence=[e("good","init","SUPPORTED"),e("generic",None,"NOT_CHECKED")],
        )
        report=self.ns["export_report"](batch,{"blocked_ids":[]})
        self.assertIn("AI 初步分析",report)
        self.assertIn("New_Bank.pdf",report)
        self.assertIn("Example documented quote",report)
        self.assertIn("p. 3",report)
        self.assertIn("未確認",report)
        self.assertIn("人工",report)
        self.assertEqual(report.count("Example documented quote"),1)

    def test_navigation_is_user_facing(self):
        content=SCRIPT.read_text(encoding="utf-8")
        tree=ast.parse(content)
        nav=next(x.value for x in tree.body if isinstance(x,ast.Assign)
                 and any(isinstance(n,ast.Name) and n.id=="NAV" for n in x.targets))
        self.assertEqual(ast.literal_eval(nav),["工作台","研究資料庫","跨文件比較","研究統計"])
        self.assertNotIn('st.json(',content)
        self.assertNotIn('add_review(',content)
        self.assertIn('start_worker(',content)
        self.assertIn('historical_candidates(',content)
        self.assertIn('approved_dataset(',content)


if __name__ == "__main__":
    unittest.main()
