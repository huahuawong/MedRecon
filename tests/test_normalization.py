from __future__ import annotations

import unittest

from medrecon.ingestion import ClinicalNoteAdapter
from medrecon.models import MedicationStatus, Provenance, RawMedicationRecord, SourceRole, SourceType
from medrecon.normalization import RxNormResolver, parse_sig


class TestNormalization(unittest.TestCase):
    def test_sig_parser_handles_common_abbreviations(self) -> None:
        sig = parse_sig("50 mg PO BID PRN")
        self.assertEqual(sig.dose_value, 50.0)
        self.assertEqual(sig.dose_unit, "mg")
        self.assertEqual(sig.route, "oral")
        self.assertEqual(sig.frequency_code, "BID")
        self.assertEqual(sig.frequency_per_day, 2.0)
        self.assertTrue(sig.prn)
        self.assertEqual(sig.daily_dose(), 100.0)

    def test_rxnorm_distinguishes_metoprolol_salts(self) -> None:
        resolver = RxNormResolver()
        succ, _ = resolver.lookup_concept("Toprol XL 50 mg")
        tart, _ = resolver.lookup_concept("Metoprolol tartrate 50 mg")
        self.assertIsNotNone(succ)
        self.assertIsNotNone(tart)
        assert succ is not None and tart is not None
        self.assertEqual(succ.ingredient, "metoprolol")
        self.assertEqual(tart.ingredient, "metoprolol")
        self.assertEqual(succ.formulation, "succinate_er")
        self.assertEqual(tart.formulation, "tartrate_ir")

    def test_brand_and_rxcui_resolve_to_same_ingredient(self) -> None:
        resolver = RxNormResolver()
        raw_brand = RawMedicationRecord(
            record_id="r1",
            patient_id="p1",
            role=SourceRole.BASELINE,
            drug_text="Lipitor 40 mg",
            sig_text="40 mg PO QHS",
            provenance=Provenance(SourceType.CLINICAL_NOTE, "note-1"),
        )
        raw_generic = RawMedicationRecord(
            record_id="r2",
            patient_id="p1",
            role=SourceRole.TARGET,
            drug_text="Atorvastatin",
            sig_text="40 mg PO QHS",
            rxcui_hint="83367",
            provenance=Provenance(SourceType.FHIR_MEDICATION_REQUEST, "ehr-1"),
        )
        n1 = resolver.resolve(raw_brand)
        n2 = resolver.resolve(raw_generic)
        self.assertEqual(n1.canonical_ingredient, "atorvastatin")
        self.assertEqual(n2.canonical_ingredient, "atorvastatin")
        self.assertEqual(n2.normalization_confidence, 1.0)

    def test_clinical_note_adapter_extracts_status_and_provenance(self) -> None:
        note = "Medications:\n- [HOLD] Lisinopril 20 mg PO QD\n- Apixaban 5 mg PO BID"
        adapter = ClinicalNoteAdapter()
        records = adapter.parse(note, patient_id="p1", role=SourceRole.TARGET, source_id="dc-note")
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0].status, MedicationStatus.ON_HOLD)
        self.assertEqual(records[0].drug_text, "Lisinopril")
        self.assertEqual(records[1].status, MedicationStatus.ACTIVE)
        self.assertIn("Apixaban 5 mg PO BID", records[1].provenance.excerpt or "")


if __name__ == "__main__":
    unittest.main()
