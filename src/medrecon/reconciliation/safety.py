from __future__ import annotations

from abc import ABC, abstractmethod
from collections import defaultdict

from ..models import Discrepancy, MedicationStatus, NormalizedMedication, SafetyAlert, Severity


class SafetyRule(ABC):
    """Pluggable clinical safety rule evaluated against normalized medication lists."""

    rule_id: str

    @abstractmethod
    def evaluate(
        self,
        medications: list[NormalizedMedication],
        discrepancies: list[Discrepancy],
    ) -> list[SafetyAlert]:
        """Return zero or more clinical safety alerts."""


class TherapeuticDuplicationRule(SafetyRule):
    """Flags active medications sharing the same pharmacologic drug_class."""

    rule_id = "therapeutic_duplication"

    def evaluate(
        self,
        medications: list[NormalizedMedication],
        discrepancies: list[Discrepancy],
    ) -> list[SafetyAlert]:
        by_class: dict[str, dict[str, NormalizedMedication]] = defaultdict(dict)
        for med in medications:
            if med.raw.status != MedicationStatus.ACTIVE or med.concept is None:
                continue
            drug_class = med.concept.drug_class
            if not drug_class or drug_class == "unknown":
                continue
            by_class[drug_class][med.canonical_ingredient] = med

        alerts: list[SafetyAlert] = []
        for drug_class, ing_map in sorted(by_class.items()):
            if len(ing_map) < 2:
                continue
            ingredients = sorted(ing_map.keys())
            evidence = [
                f"{m.display_name} ({m.raw.provenance.source_id}:{m.raw.provenance.resource_id})"
                for m in ing_map.values()
            ]
            alerts.append(
                SafetyAlert(
                    alert_id=f"dup-{drug_class}",
                    rule_id=self.rule_id,
                    severity=Severity.HIGH,
                    title=f"Therapeutic duplication in class '{drug_class}'",
                    description=(
                        f"Multiple active medications detected in class '{drug_class}': "
                        f"{', '.join(ingredients)}."
                    ),
                    involved_ingredients=ingredients,
                    evidence=evidence,
                )
            )
        return alerts


_DDI_PAIRS: list[tuple[str, str, Severity, str]] = [
    (
        "warfarin",
        "aspirin",
        Severity.HIGH,
        "Concurrent warfarin and aspirin substantially increases major bleeding risk.",
    ),
    (
        "warfarin",
        "ibuprofen",
        Severity.HIGH,
        "Concurrent warfarin and NSAID (ibuprofen) increases GI and systemic bleeding risk.",
    ),
    (
        "warfarin",
        "naproxen",
        Severity.HIGH,
        "Concurrent warfarin and NSAID (naproxen) increases GI and systemic bleeding risk.",
    ),
    (
        "apixaban",
        "ibuprofen",
        Severity.HIGH,
        "Concurrent DOAC (apixaban) and NSAID increases bleeding risk.",
    ),
    (
        "rivaroxaban",
        "ibuprofen",
        Severity.HIGH,
        "Concurrent DOAC (rivaroxaban) and NSAID increases bleeding risk.",
    ),
    (
        "clopidogrel",
        "omeprazole",
        Severity.MODERATE,
        "Omeprazole inhibits CYP2C19 activation of clopidogrel; consider pantoprazole if PPI needed.",
    ),
    (
        "lisinopril",
        "spironolactone",
        Severity.MODERATE,
        "Concurrent ACE inhibitor and MRA increases hyperkalemia risk; monitor serum potassium.",
    ),
    (
        "amiodarone",
        "digoxin",
        Severity.HIGH,
        "Amiodarone increases serum digoxin levels; consider ~50% digoxin dose reduction and monitoring.",
    ),
]


class DrugDrugInteractionRule(SafetyRule):
    """Deterministic lookup against curated high-priority drug-drug interactions."""

    rule_id = "high_priority_ddi"

    def evaluate(
        self,
        medications: list[NormalizedMedication],
        discrepancies: list[Discrepancy],
    ) -> list[SafetyAlert]:
        active_by_ing: dict[str, NormalizedMedication] = {}
        for med in medications:
            if med.raw.status == MedicationStatus.ACTIVE:
                active_by_ing[med.canonical_ingredient] = med

        alerts: list[SafetyAlert] = []
        for idx, (drug_a, drug_b, severity, message) in enumerate(_DDI_PAIRS, start=1):
            if drug_a in active_by_ing and drug_b in active_by_ing:
                med_a = active_by_ing[drug_a]
                med_b = active_by_ing[drug_b]
                alerts.append(
                    SafetyAlert(
                        alert_id=f"ddi-{idx}",
                        rule_id=self.rule_id,
                        severity=severity,
                        title=f"Drug-Drug Interaction: {drug_a} + {drug_b}",
                        description=message,
                        involved_ingredients=[drug_a, drug_b],
                        evidence=[
                            f"{med_a.display_name} ({med_a.raw.provenance.source_id})",
                            f"{med_b.display_name} ({med_b.raw.provenance.source_id})",
                        ],
                    )
                )
        return alerts


class HighAlertDiscrepancyRule(SafetyRule):
    """Highlights discrepancies involving ISMP high-alert medications."""

    rule_id = "high_alert_medication"

    def evaluate(
        self,
        medications: list[NormalizedMedication],
        discrepancies: list[Discrepancy],
    ) -> list[SafetyAlert]:
        alerts: list[SafetyAlert] = []
        for disc in discrepancies:
            involved = disc.baseline_meds + disc.target_meds
            if any(m.concept and m.concept.is_high_alert for m in involved):
                alerts.append(
                    SafetyAlert(
                        alert_id=f"high-alert-{disc.discrepancy_id}",
                        rule_id=self.rule_id,
                        severity=Severity.HIGH,
                        title=f"High-alert medication discrepancy: {disc.ingredient}",
                        description=(
                            f"Discrepancy ({disc.discrepancy_type.value}) involves a high-alert "
                            f"medication ({disc.ingredient}): {disc.summary}"
                        ),
                        involved_ingredients=[disc.ingredient],
                        evidence=[disc.rationale],
                    )
                )
        return alerts


class SafetyEngine:
    """Runs registered clinical safety rules against reconciled medication state."""

    def __init__(self, rules: list[SafetyRule] | None = None) -> None:
        self.rules: list[SafetyRule] = rules if rules is not None else [
            TherapeuticDuplicationRule(),
            DrugDrugInteractionRule(),
            HighAlertDiscrepancyRule(),
        ]

    def run(
        self,
        target_meds: list[NormalizedMedication],
        discrepancies: list[Discrepancy],
    ) -> list[SafetyAlert]:
        alerts: list[SafetyAlert] = []
        for rule in self.rules:
            alerts.extend(rule.evaluate(target_meds, discrepancies))
        return alerts
