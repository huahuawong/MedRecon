from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Optional


class SourceRole(str, Enum):
    """Role of a medication source within a care-transition reconciliation."""

    BASELINE = "baseline"  # Prior-to-admission home list, pharmacy fills, prior EHR meds
    TARGET = "target"  # New orders/list at transition (e.g., discharge orders)


class SourceType(str, Enum):
    FHIR_MEDICATION_REQUEST = "fhir_medication_request"
    FHIR_MEDICATION_STATEMENT = "fhir_medication_statement"
    FHIR_MEDICATION_DISPENSE = "fhir_medication_dispense"
    CLINICAL_NOTE = "clinical_note"
    PATIENT_REPORTED = "patient_reported"
    PHARMACY_FILL = "pharmacy_fill"


class MedicationStatus(str, Enum):
    ACTIVE = "active"
    STOPPED = "stopped"
    COMPLETED = "completed"
    ON_HOLD = "on-hold"
    UNKNOWN = "unknown"


class DiscrepancyType(str, Enum):
    OMISSION = "omission"
    COMMISSION = "commission"
    DOSE_MISMATCH = "dose_mismatch"
    FREQUENCY_MISMATCH = "frequency_mismatch"
    ROUTE_MISMATCH = "route_mismatch"
    FORMULATION_MISMATCH = "formulation_mismatch"
    THERAPEUTIC_DUPLICATION = "therapeutic_duplication"
    STATUS_CONFLICT = "status_conflict"


class Severity(str, Enum):
    HIGH = "high"
    MODERATE = "moderate"
    LOW = "low"


class ClinicianAction(str, Enum):
    PENDING = "pending"
    KEEP = "keep"
    MODIFY = "modify"
    DISCONTINUE = "discontinue"
    CLARIFY = "clarify"


@dataclass(frozen=True)
class Provenance:
    """Exact origin of a medication assertion for clinical auditability."""

    source_type: SourceType
    source_id: str
    resource_id: Optional[str] = None
    recorded_at: Optional[str] = None
    excerpt: Optional[str] = None


@dataclass(frozen=True)
class ParsedSig:
    """Structured dosing instructions parsed from free-text or FHIR dosage."""

    raw_sig: str
    dose_value: Optional[float] = None
    dose_unit: Optional[str] = None
    route: Optional[str] = None
    frequency_code: Optional[str] = None  # e.g., QD, BID, TID, QHS, PRN
    frequency_per_day: Optional[float] = None
    prn: bool = False

    def daily_dose(self) -> Optional[float]:
        if self.dose_value is not None and self.frequency_per_day is not None:
            return round(self.dose_value * self.frequency_per_day, 4)
        return None


@dataclass(frozen=True)
class RxNormConcept:
    """Canonical drug terminology mapping."""

    rxcui: str
    name: str
    ingredient: str
    ingredient_rxcui: str
    drug_class: str
    atc_code: Optional[str] = None
    formulation: Optional[str] = None  # e.g., succinate_er, tartrate_ir
    is_brand: bool = False
    is_high_alert: bool = False


@dataclass
class RawMedicationRecord:
    """Unnormalized medication record produced by an ingestion adapter."""

    record_id: str
    patient_id: str
    role: SourceRole
    drug_text: str
    provenance: Provenance
    sig_text: str = ""
    status: MedicationStatus = MedicationStatus.ACTIVE
    rxcui_hint: Optional[str] = None
    dose_value: Optional[float] = None
    dose_unit: Optional[str] = None
    route: Optional[str] = None
    frequency_per_day: Optional[float] = None
    intent_note: Optional[str] = None


@dataclass
class NormalizedMedication:
    """Medication normalized to canonical RxNorm concept and structured sig."""

    raw: RawMedicationRecord
    concept: Optional[RxNormConcept]
    sig: ParsedSig
    normalization_confidence: float

    @property
    def canonical_ingredient(self) -> str:
        if self.concept is not None:
            return self.concept.ingredient.lower()
        return self.raw.drug_text.strip().lower().split()[0] if self.raw.drug_text.strip() else "unknown"

    @property
    def display_name(self) -> str:
        return self.concept.name if self.concept is not None else self.raw.drug_text


@dataclass
class Discrepancy:
    """Flagged mismatch between baseline and target medication lists."""

    discrepancy_id: str
    discrepancy_type: DiscrepancyType
    severity: Severity
    ingredient: str
    summary: str
    rationale: str
    baseline_meds: list[NormalizedMedication] = field(default_factory=list)
    target_meds: list[NormalizedMedication] = field(default_factory=list)
    recommended_action: ClinicianAction = ClinicianAction.CLARIFY


@dataclass
class SafetyAlert:
    """Rule-based clinical safety warning (DDI, duplicate class, high-alert med)."""

    alert_id: str
    rule_id: str
    severity: Severity
    title: str
    description: str
    involved_ingredients: list[str] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)


@dataclass
class BPMHEntry:
    """Proposed Best Possible Medication History entry for clinician sign-off."""

    entry_id: str
    medication: NormalizedMedication
    proposed_action: ClinicianAction
    source_roles: list[SourceRole]
    notes: str = ""
    discrepancy_ids: list[str] = field(default_factory=list)


@dataclass
class ReconciliationReport:
    """Full reconciliation output for clinician review and downstream FHIR export."""

    patient_id: str
    encounter_id: str
    transition_type: str
    baseline_count: int
    target_count: int
    discrepancies: list[Discrepancy] = field(default_factory=list)
    safety_alerts: list[SafetyAlert] = field(default_factory=list)
    proposed_bpmh: list[BPMHEntry] = field(default_factory=list)
    summary_text: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
