from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from ..models import ClinicianAction, ReconciliationReport

RXNORM_SYSTEM = "http://www.nlm.nih.gov/research/umls/rxnorm"


def export_bpmh_fhir_bundle(report: ReconciliationReport) -> dict[str, Any]:
    """Export proposed BPMH entries to an HL7 FHIR R4 Bundle (List + MedicationStatement)."""
    timestamp = datetime.now(timezone.utc).isoformat()
    entries: list[dict[str, Any]] = []
    list_items: list[dict[str, Any]] = []

    for entry in report.proposed_bpmh:
        if entry.proposed_action == ClinicianAction.DISCONTINUE:
            status = "stopped"
        else:
            status = entry.medication.raw.status.value

        stmt_id = f"medstmt-{entry.entry_id}"
        med = entry.medication

        coding: list[dict[str, str]] = []
        if med.concept is not None:
            coding.append(
                {
                    "system": RXNORM_SYSTEM,
                    "code": med.concept.rxcui,
                    "display": med.concept.name,
                }
            )

        stmt: dict[str, Any] = {
            "resourceType": "MedicationStatement",
            "id": stmt_id,
            "status": status,
            "subject": {"reference": f"Patient/{report.patient_id}"},
            "dateAsserted": timestamp,
            "medicationCodeableConcept": {
                "text": med.display_name,
                **({"coding": coding} if coding else {}),
            },
            "dosage": [{"text": med.sig.raw_sig or med.display_name}],
            "note": [
                {
                    "text": (
                        f"ProposedAction={entry.proposed_action.value}; "
                        f"Notes={entry.notes}"
                    )
                }
            ],
        }
        entries.append({"resource": stmt})
        list_items.append({"item": {"reference": f"MedicationStatement/{stmt_id}"}})

    med_list_resource: dict[str, Any] = {
        "resourceType": "List",
        "id": f"bpmh-{report.patient_id}-{report.encounter_id}",
        "status": "current",
        "mode": "working",
        "title": f"Reconciled Medication List ({report.transition_type})",
        "code": {
            "coding": [
                {
                    "system": "http://loinc.org",
                    "code": "10160-0",
                    "display": "History of Medication use Narrative",
                }
            ]
        },
        "subject": {"reference": f"Patient/{report.patient_id}"},
        "date": timestamp,
        "entry": list_items,
    }

    entries.insert(0, {"resource": med_list_resource})
    return {
        "resourceType": "Bundle",
        "type": "collection",
        "timestamp": timestamp,
        "entry": entries,
    }
