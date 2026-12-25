from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..ingestion import ClinicalNoteAdapter, FHIRR4Adapter
from ..models import RawMedicationRecord, ReconciliationReport, SourceRole
from ..reconciliation import ReconciliationEngine


@dataclass
class CaseEvalResult:
    case_id: str
    precision: float
    recall: float
    f1: float
    omission_recall: float
    missing_expected: list[tuple[str, str]]
    unexpected_found: list[tuple[str, str]]
    missing_safety_rules: list[str]


def load_and_reconcile_case(
    case_data: dict[str, Any],
    engine: ReconciliationEngine | None = None,
) -> ReconciliationReport:
    """Ingest baseline & target sources from a fixture dict and run reconciliation."""
    engine = engine or ReconciliationEngine()
    fhir_adapter = FHIRR4Adapter()
    note_adapter = ClinicalNoteAdapter()

    patient_id = case_data["patient_id"]
    records: list[RawMedicationRecord] = []

    if case_data.get("baseline_fhir"):
        records.extend(
            fhir_adapter.parse(
                case_data["baseline_fhir"],
                patient_id=patient_id,
                role=SourceRole.BASELINE,
                source_id="baseline-ehr",
            )
        )
    if case_data.get("baseline_note"):
        records.extend(
            note_adapter.parse(
                case_data["baseline_note"],
                patient_id=patient_id,
                role=SourceRole.BASELINE,
                source_id="baseline-note",
            )
        )
    if case_data.get("target_fhir"):
        records.extend(
            fhir_adapter.parse(
                case_data["target_fhir"],
                patient_id=patient_id,
                role=SourceRole.TARGET,
                source_id="target-orders",
            )
        )
    if case_data.get("target_note"):
        records.extend(
            note_adapter.parse(
                case_data["target_note"],
                patient_id=patient_id,
                role=SourceRole.TARGET,
                source_id="target-note",
            )
        )

    return engine.reconcile(
        records,
        patient_id=patient_id,
        encounter_id=case_data.get("encounter_id", "enc-1"),
        transition_type=case_data.get("transition_type", "discharge"),
    )


def evaluate_case(case_data: dict[str, Any], engine: ReconciliationEngine | None = None) -> CaseEvalResult:
    report = load_and_reconcile_case(case_data, engine=engine)
    expected = {(d["type"], d["ingredient"]) for d in case_data.get("expected_discrepancies", [])}
    predicted = {(d.discrepancy_type.value, d.ingredient) for d in report.discrepancies}

    tp = len(expected & predicted)
    precision = tp / len(predicted) if predicted else 1.0
    recall = tp / len(expected) if expected else 1.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0

    expected_omissions = {pair for pair in expected if pair[0] == "omission"}
    predicted_omissions = {pair for pair in predicted if pair[0] == "omission"}
    omission_recall = (
        len(expected_omissions & predicted_omissions) / len(expected_omissions)
        if expected_omissions
        else 1.0
    )

    expected_rules = set(case_data.get("expected_safety_rules", []))
    triggered_rules = {a.rule_id for a in report.safety_alerts}

    return CaseEvalResult(
        case_id=case_data.get("case_id", report.patient_id),
        precision=round(precision, 4),
        recall=round(recall, 4),
        f1=round(f1, 4),
        omission_recall=round(omission_recall, 4),
        missing_expected=sorted(expected - predicted),
        unexpected_found=sorted(predicted - expected),
        missing_safety_rules=sorted(expected_rules - triggered_rules),
    )


def evaluate_directory(fixtures_dir: str | Path) -> list[CaseEvalResult]:
    engine = ReconciliationEngine()
    results: list[CaseEvalResult] = []
    for path in sorted(Path(fixtures_dir).glob("*.json")):
        case_data = json.loads(path.read_text(encoding="utf-8"))
        results.append(evaluate_case(case_data, engine=engine))
    return results
