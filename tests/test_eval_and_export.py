from __future__ import annotations

import json
import unittest
from pathlib import Path

from medrecon.cli import main as cli_main
from medrecon.eval import evaluate_directory, load_and_reconcile_case
from medrecon.export import export_bpmh_fhir_bundle

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "data" / "fixtures"


class TestEvalAndExport(unittest.TestCase):
    def test_benchmark_fixtures_achieve_perfect_recall(self) -> None:
        results = evaluate_directory(FIXTURES_DIR)
        self.assertGreaterEqual(len(results), 2)
        for res in results:
            self.assertEqual(res.missing_expected, [], f"Missing in {res.case_id}: {res.missing_expected}")
            self.assertEqual(res.unexpected_found, [], f"Unexpected in {res.case_id}: {res.unexpected_found}")
            self.assertEqual(res.missing_safety_rules, [], f"Missing safety rules in {res.case_id}")
            self.assertEqual(res.omission_recall, 1.0)
            self.assertEqual(res.f1, 1.0)

    def test_fhir_r4_export_structure(self) -> None:
        case_data = json.loads((FIXTURES_DIR / "discharge_chf_case.json").read_text(encoding="utf-8"))
        report = load_and_reconcile_case(case_data)
        bundle = export_bpmh_fhir_bundle(report)
        self.assertEqual(bundle["resourceType"], "Bundle")
        self.assertEqual(bundle["type"], "collection")
        resources = [e["resource"] for e in bundle["entry"]]
        self.assertEqual(resources[0]["resourceType"], "List")
        stmt_count = sum(1 for r in resources if r["resourceType"] == "MedicationStatement")
        self.assertEqual(stmt_count, len(report.proposed_bpmh))

    def test_cli_eval_exits_zero(self) -> None:
        exit_code = cli_main(["eval", "--fixtures-dir", str(FIXTURES_DIR)])
        self.assertEqual(exit_code, 0)


if __name__ == "__main__":
    unittest.main()
