from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any

from medrecon.models import MedicationStatus, Provenance, RawMedicationRecord, SourceRole
from medrecon.normalization import DailyMedClient, OpenFDALabelClient, RxNormResolver
from medrecon.reconciliation import ReconciliationEngine, SafetyEngine


class TestExternalAPIs(unittest.TestCase):
    def test_rxnav_and_rxclass_remote_resolution_with_disk_cache(self) -> None:
        calls: list[str] = []

        def fake_http(url: str, timeout_s: float) -> dict[str, Any]:
            calls.append(url)
            if "/rxcui.json?" in url:
                return {"idGroup": {"rxnormId": ["202433"]}}
            if "/related.json?tty=IN" in url:
                return {
                    "relatedGroup": {
                        "conceptGroup": [
                            {"conceptProperties": [{"rxcui": "141928", "name": "celecoxib"}]}
                        ]
                    }
                }
            if "/rxclass/class/byRxcui.json?" in url:
                return {
                    "rxclassDrugInfoList": {
                        "rxclassDrugInfo": [
                            {
                                "rxclassMinConceptItem": {
                                    "classType": "EPC",
                                    "classId": "N0000175722",
                                    "className": "Nonsteroidal Anti-inflammatory Drug",
                                }
                            },
                            {
                                "rxclassMinConceptItem": {
                                    "classType": "ATC1-4",
                                    "classId": "M01AH01",
                                    "className": "Coxibs",
                                }
                            },
                        ]
                    }
                }
            raise AssertionError(f"Unexpected URL: {url}")

        with tempfile.TemporaryDirectory() as tmpdir:
            cache_path = Path(tmpdir) / "rxnorm_cache.json"
            resolver = RxNormResolver(enable_remote=True, cache_path=cache_path, http_get=fake_http)

            concept, conf = resolver.lookup_concept("Celebrex 200 mg oral capsule")
            self.assertIsNotNone(concept)
            assert concept is not None
            self.assertEqual(concept.ingredient, "celecoxib")
            self.assertEqual(concept.ingredient_rxcui, "141928")
            self.assertEqual(concept.drug_class, "nsaid")
            self.assertEqual(concept.atc_code, "M01AH01")
            self.assertEqual(conf, 0.80)
            self.assertEqual(len(calls), 3)

            # Second resolver loading the same disk cache should make zero HTTP calls
            resolver2 = RxNormResolver(enable_remote=True, cache_path=cache_path, http_get=fake_http)
            concept2, _ = resolver2.lookup_concept("Celebrex 200 mg")
            self.assertIsNotNone(concept2)
            assert concept2 is not None
            self.assertEqual(concept2.drug_class, "nsaid")
            self.assertEqual(len(calls), 3)

            # Verify RxClass-resolved NSAID triggers class-level DDI with local DOAC
            engine = ReconciliationEngine(resolver=resolver2)
            records = [
                RawMedicationRecord(
                    record_id="t1",
                    patient_id="pt-1",
                    role=SourceRole.TARGET,
                    drug_text="Apixaban 5 mg BID",
                    sig_text="5 mg PO BID",
                    status=MedicationStatus.ACTIVE,
                    provenance=Provenance(source_id="target", source_type="fhir", resource_id="1"),
                ),
                RawMedicationRecord(
                    record_id="t2",
                    patient_id="pt-1",
                    role=SourceRole.TARGET,
                    drug_text="Celebrex 200 mg",
                    sig_text="200 mg PO QD",
                    status=MedicationStatus.ACTIVE,
                    provenance=Provenance(source_id="target", source_type="fhir", resource_id="2"),
                ),
            ]
            report = engine.reconcile(records, patient_id="pt-1")
            ddi_alerts = [a for a in report.safety_alerts if a.rule_id == "high_priority_ddi"]
            self.assertEqual(len(ddi_alerts), 1)
            self.assertEqual(set(ddi_alerts[0].involved_ingredients), {"apixaban", "celecoxib"})

    def test_openfda_label_client_and_safety_rule_deduplication(self) -> None:
        def fake_http(url: str, timeout_s: float) -> dict[str, Any]:
            if "metformin" in url:
                return {
                    "results": [
                        {
                            "set_id": "fda-set-1",
                            "openfda": {
                                "generic_name": ["METFORMIN HYDROCHLORIDE"],
                                "brand_name": ["GLUCOPHAGE"],
                                "rxcui": ["6809"],
                                "pharm_class_epc": ["Biguanide [EPC]"],
                            },
                            "drug_interactions": [
                                "Carbonic anhydrase inhibitors such as topiramate may increase the risk of lactic acidosis."
                            ],
                        }
                    ]
                }
            return {"results": []}

        client = OpenFDALabelClient(http_get=fake_http)
        label = client.fetch_label("metformin")
        self.assertIsNotNone(label)
        assert label is not None
        self.assertEqual(label.rxcuis, ["6809"])
        self.assertEqual(label.pharm_classes_epc, ["Biguanide [EPC]"])

        safety_engine = SafetyEngine(enable_remote_openfda=True, openfda_client=client)
        engine = ReconciliationEngine(safety_engine=safety_engine)
        records = [
            RawMedicationRecord(
                record_id="t1",
                patient_id="pt-2",
                role=SourceRole.TARGET,
                drug_text="Metformin 500 mg BID",
                sig_text="500 mg PO BID",
                status=MedicationStatus.ACTIVE,
                provenance=Provenance(source_id="target", source_type="fhir", resource_id="1"),
            ),
            RawMedicationRecord(
                record_id="t2",
                patient_id="pt-2",
                role=SourceRole.TARGET,
                drug_text="Topiramate 50 mg QD",
                sig_text="50 mg PO QD",
                status=MedicationStatus.ACTIVE,
                provenance=Provenance(source_id="target", source_type="fhir", resource_id="2"),
            ),
        ]
        report = engine.reconcile(records, patient_id="pt-2")
        openfda_alerts = [a for a in report.safety_alerts if a.rule_id == "openfda_label_ddi"]
        self.assertEqual(len(openfda_alerts), 1)
        self.assertIn("lactic acidosis", openfda_alerts[0].description)

    def test_dailymed_client_lookup_by_rxcui_and_name(self) -> None:
        def fake_http(url: str, timeout_s: float) -> dict[str, Any]:
            return {
                "data": [
                    {
                        "setid": "abc-123-def",
                        "title": "ELIQUIS (APIXABAN) TABLET, FILM COATED",
                        "published_date": "2025-01-15",
                        "spl_version": 12,
                    }
                ]
            }

        client = DailyMedClient(http_get=fake_http)
        spl_rxcui = client.fetch_spl_by_rxcui("1364430")
        self.assertIsNotNone(spl_rxcui)
        assert spl_rxcui is not None
        self.assertEqual(spl_rxcui.setid, "abc-123-def")
        self.assertEqual(spl_rxcui.spl_version, 12)

        spl_name = client.fetch_spl_by_drug_name("apixaban")
        self.assertIsNotNone(spl_name)
        assert spl_name is not None
        self.assertIn("APIXABAN", spl_name.title)


if __name__ == "__main__":
    unittest.main()
