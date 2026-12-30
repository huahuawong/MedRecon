from __future__ import annotations

import unittest

from medrecon.models import (
    DiscrepancyType,
    MedicationStatus,
    Provenance,
    RawMedicationRecord,
    Severity,
    SourceRole,
    SourceType,
)
from medrecon.reconciliation import ReconciliationEngine


def _rec(
    rid: str,
    role: SourceRole,
    drug: str,
    sig: str,
    *,
    status: MedicationStatus = MedicationStatus.ACTIVE,
) -> RawMedicationRecord:
    return RawMedicationRecord(
        record_id=rid,
        patient_id="pt-test",
        role=role,
        drug_text=drug,
        sig_text=sig,
        status=status,
        provenance=Provenance(
            source_type=SourceType.FHIR_MEDICATION_STATEMENT,
            source_id=f"{role.value}-src",
            resource_id=rid,
            excerpt=f"{drug} {sig}",
        ),
    )


class TestReconciliationEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = ReconciliationEngine()

    def test_clean_brand_to_generic_match_produces_no_discrepancies(self) -> None:
        records = [
            _rec("b1", SourceRole.BASELINE, "Lipitor", "40 mg PO QHS"),
            _rec("t1", SourceRole.TARGET, "Atorvastatin", "40 mg PO nightly"),
        ]
        report = self.engine.reconcile(records, patient_id="pt-test")
        self.assertEqual(report.discrepancies, [])
        self.assertEqual(len(report.proposed_bpmh), 1)

    def test_detects_high_severity_omission_and_formulation_mismatch(self) -> None:
        records = [
            _rec("b1", SourceRole.BASELINE, "Toprol XL", "50 mg PO QD"),
            _rec("b2", SourceRole.BASELINE, "Eliquis", "5 mg PO BID"),
            _rec("t1", SourceRole.TARGET, "Metoprolol tartrate", "50 mg PO QD"),
        ]
        report = self.engine.reconcile(records, patient_id="pt-test")
        types = {d.discrepancy_type for d in report.discrepancies}
        self.assertIn(DiscrepancyType.FORMULATION_MISMATCH, types)
        self.assertIn(DiscrepancyType.OMISSION, types)
        omission = next(d for d in report.discrepancies if d.discrepancy_type == DiscrepancyType.OMISSION)
        self.assertEqual(omission.severity, Severity.HIGH)
        self.assertEqual(omission.ingredient, "apixaban")

    def test_detects_therapeutic_duplication_and_ddi(self) -> None:
        records = [
            _rec("b1", SourceRole.BASELINE, "Coumadin", "5 mg PO QD"),
            _rec("t1", SourceRole.TARGET, "Warfarin", "5 mg PO QD"),
            _rec("t2", SourceRole.TARGET, "Aspirin", "81 mg PO QD"),
            _rec("t3", SourceRole.TARGET, "Omeprazole", "20 mg PO QD"),
            _rec("t4", SourceRole.TARGET, "Pantoprazole", "40 mg PO QD"),
        ]
        report = self.engine.reconcile(records, patient_id="pt-test")
        disc_types = {d.discrepancy_type for d in report.discrepancies}
        alert_rules = {a.rule_id for a in report.safety_alerts}
        self.assertIn(DiscrepancyType.THERAPEUTIC_DUPLICATION, disc_types)
        self.assertIn("therapeutic_duplication", alert_rules)
        self.assertIn("high_priority_ddi", alert_rules)

    def test_detects_status_conflict_when_stopped_med_reordered(self) -> None:
        records = [
            _rec("b1", SourceRole.BASELINE, "Lisinopril", "20 mg PO QD", status=MedicationStatus.STOPPED),
            _rec("t1", SourceRole.TARGET, "Lisinopril", "20 mg PO QD", status=MedicationStatus.ACTIVE),
        ]
        report = self.engine.reconcile(records, patient_id="pt-test")
        self.assertEqual(len(report.discrepancies), 1)
        self.assertEqual(report.discrepancies[0].discrepancy_type, DiscrepancyType.STATUS_CONFLICT)
        self.assertEqual(report.discrepancies[0].severity, Severity.HIGH)

    def test_class_level_ddi_rule_covers_unlisted_doac_nsaid_pair(self) -> None:
        records = [
            _rec("t1", SourceRole.TARGET, "Rivaroxaban", "20 mg PO QD"),
            _rec("t2", SourceRole.TARGET, "Naproxen", "500 mg PO BID"),
        ]
        report = self.engine.reconcile(records, patient_id="pt-test")
        ddi_alerts = [a for a in report.safety_alerts if a.rule_id == "high_priority_ddi"]
        self.assertEqual(len(ddi_alerts), 1)
        self.assertEqual(ddi_alerts[0].severity, Severity.HIGH)
        self.assertEqual(set(ddi_alerts[0].involved_ingredients), {"rivaroxaban", "naproxen"})


if __name__ == "__main__":
    unittest.main()
