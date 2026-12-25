from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from pathlib import Path
from typing import Optional

from .eval import evaluate_directory, load_and_reconcile_case
from .export import export_bpmh_fhir_bundle


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="medrecon",
        description="MedRecon: Care-transition medication reconciliation CLI.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    rec_parser = sub.add_parser("reconcile", help="Reconcile a JSON transition case file.")
    rec_parser.add_argument("--case", required=True, help="Path to case JSON file.")
    rec_parser.add_argument(
        "--export-fhir",
        default=None,
        help="Optional output path for the reconciled HL7 FHIR R4 Bundle.",
    )

    eval_parser = sub.add_parser("eval", help="Run benchmark evaluation across fixture cases.")
    eval_parser.add_argument(
        "--fixtures-dir",
        default="data/fixtures",
        help="Directory containing fixture JSON files.",
    )

    args = parser.parse_args(argv)

    if args.command == "reconcile":
        case_data = json.loads(Path(args.case).read_text(encoding="utf-8"))
        report = load_and_reconcile_case(case_data)
        print(json.dumps(report.to_dict(), indent=2))
        if args.export_fhir:
            bundle = export_bpmh_fhir_bundle(report)
            Path(args.export_fhir).write_text(json.dumps(bundle, indent=2), encoding="utf-8")
        return 0

    if args.command == "eval":
        results = evaluate_directory(args.fixtures_dir)
        payload = [asdict(r) for r in results]
        print(json.dumps(payload, indent=2))
        failed = any(r.missing_expected or r.missing_safety_rules for r in results)
        return 1 if failed else 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
