from __future__ import annotations

from typing import Any, Optional

from ..models import MedicationStatus, Provenance, RawMedicationRecord, SourceRole, SourceType
from .base import SourceAdapter

RXNORM_SYSTEM = "http://www.nlm.nih.gov/research/umls/rxnorm"

_STATUS_MAP = {
    "active": MedicationStatus.ACTIVE,
    "completed": MedicationStatus.COMPLETED,
    "stopped": MedicationStatus.STOPPED,
    "cancelled": MedicationStatus.STOPPED,
    "entered-in-error": MedicationStatus.STOPPED,
    "on-hold": MedicationStatus.ON_HOLD,
    "intended": MedicationStatus.ACTIVE,
}

_RESOURCE_SOURCE_TYPE = {
    "MedicationRequest": SourceType.FHIR_MEDICATION_REQUEST,
    "MedicationStatement": SourceType.FHIR_MEDICATION_STATEMENT,
    "MedicationDispense": SourceType.FHIR_MEDICATION_DISPENSE,
}


class FHIRR4Adapter(SourceAdapter):
    """Parses HL7 FHIR R4 Bundles or resource lists into RawMedicationRecord objects."""

    def parse(
        self,
        payload: dict[str, Any] | list[dict[str, Any]],
        *,
        patient_id: str,
        role: SourceRole,
        source_id: str,
    ) -> list[RawMedicationRecord]:
        resources = self._extract_resources(payload)
        records: list[RawMedicationRecord] = []

        for idx, res in enumerate(resources):
            rtype = res.get("resourceType")
            if rtype not in _RESOURCE_SOURCE_TYPE:
                continue

            drug_text, rxcui = self._extract_medication_concept(res)
            if not drug_text:
                continue

            dosage_list = res.get("dosageInstruction") or res.get("dosage") or []
            dosage = dosage_list[0] if isinstance(dosage_list, list) and dosage_list else {}
            sig_text, dose_val, dose_unit, route, freq_per_day = self._extract_dosage(dosage)

            raw_status = str(res.get("status", "active")).lower()
            status = _STATUS_MAP.get(raw_status, MedicationStatus.UNKNOWN)
            res_id = str(res.get("id") or f"{rtype.lower()}-{idx + 1}")
            recorded_at = (
                res.get("authoredOn")
                or res.get("effectiveDateTime")
                or res.get("whenHandedOver")
                or res.get("dateAsserted")
            )
            notes = res.get("note") or []
            intent_note = notes[0].get("text") if notes and isinstance(notes[0], dict) else None

            records.append(
                RawMedicationRecord(
                    record_id=f"{source_id}:{res_id}",
                    patient_id=patient_id,
                    role=role,
                    drug_text=drug_text,
                    sig_text=sig_text,
                    status=status,
                    rxcui_hint=rxcui,
                    dose_value=dose_val,
                    dose_unit=dose_unit,
                    route=route,
                    frequency_per_day=freq_per_day,
                    intent_note=intent_note,
                    provenance=Provenance(
                        source_type=_RESOURCE_SOURCE_TYPE[rtype],
                        source_id=source_id,
                        resource_id=res_id,
                        recorded_at=recorded_at,
                        excerpt=f"{drug_text} | {sig_text}".strip(" |"),
                    ),
                )
            )
        return records

    @staticmethod
    def _extract_resources(payload: dict[str, Any] | list[dict[str, Any]]) -> list[dict[str, Any]]:
        if isinstance(payload, list):
            return payload
        if payload.get("resourceType") == "Bundle":
            entries = payload.get("entry") or []
            return [e["resource"] for e in entries if isinstance(e, dict) and "resource" in e]
        if "resourceType" in payload:
            return [payload]
        return []

    @staticmethod
    def _extract_medication_concept(res: dict[str, Any]) -> tuple[str, Optional[str]]:
        concept = res.get("medicationCodeableConcept") or {}
        if not concept and isinstance(res.get("medicationReference"), dict):
            display = res["medicationReference"].get("display", "")
            return display, None

        text = concept.get("text") or ""
        rxcui: Optional[str] = None
        for coding in concept.get("coding") or []:
            if not isinstance(coding, dict):
                continue
            system = str(coding.get("system", "")).lower()
            if "rxnorm" in system or system == RXNORM_SYSTEM:
                rxcui = str(coding.get("code")) if coding.get("code") else rxcui
            if not text and coding.get("display"):
                text = str(coding["display"])
        return text.strip(), rxcui

    @staticmethod
    def _extract_dosage(
        dosage: dict[str, Any],
    ) -> tuple[str, Optional[float], Optional[str], Optional[str], Optional[float]]:
        sig_text = str(dosage.get("text") or "").strip()
        dose_val: Optional[float] = None
        dose_unit: Optional[str] = None

        dose_and_rate = dosage.get("doseAndRate") or []
        if dose_and_rate and isinstance(dose_and_rate[0], dict):
            qty = dose_and_rate[0].get("doseQuantity") or {}
            if qty.get("value") is not None:
                dose_val = float(qty["value"])
            if qty.get("unit"):
                dose_unit = str(qty["unit"]).lower()

        route: Optional[str] = None
        route_obj = dosage.get("route") or {}
        if isinstance(route_obj, dict):
            route = route_obj.get("text")
            if not route and route_obj.get("coding"):
                route = route_obj["coding"][0].get("display")
            if route:
                route = str(route).lower()

        freq_per_day: Optional[float] = None
        repeat = (dosage.get("timing") or {}).get("repeat") or {}
        freq = repeat.get("frequency")
        period = repeat.get("period")
        period_unit = repeat.get("periodUnit")
        if freq and period and period_unit == "d":
            freq_per_day = round(float(freq) / float(period), 4)
        elif freq and period and period_unit == "h":
            freq_per_day = round((24.0 / float(period)) * float(freq), 4)

        return sig_text, dose_val, dose_unit, route, freq_per_day
