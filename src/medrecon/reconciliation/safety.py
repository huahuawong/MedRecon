from __future__ import annotations

import json
from abc import ABC, abstractmethod
from collections import defaultdict
from pathlib import Path
from typing import Any, Optional

from ..models import Discrepancy, MedicationStatus, NormalizedMedication, SafetyAlert, Severity
from ..normalization.external_apis import OpenFDALabelClient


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


_DEFAULT_DDI_RULES_PATH = Path(__file__).with_name("ddi_rules.json")


class DrugDrugInteractionRule(SafetyRule):
    """Deterministic lookup against externalized class-level and ingredient-level DDI rules."""

    rule_id = "high_priority_ddi"

    def __init__(self, rules_path: Optional[Path] = None) -> None:
        path = rules_path or _DEFAULT_DDI_RULES_PATH
        with path.open("r", encoding="utf-8") as f:
            data: dict[str, Any] = json.load(f)
        self.class_interactions: list[dict[str, str]] = data.get("class_interactions", [])
        self.ingredient_interactions: list[dict[str, str]] = data.get("ingredient_interactions", [])

    def evaluate(
        self,
        medications: list[NormalizedMedication],
        discrepancies: list[Discrepancy],
    ) -> list[SafetyAlert]:
        active_by_ing: dict[str, NormalizedMedication] = {}
        active_by_class: dict[str, list[NormalizedMedication]] = defaultdict(list)
        for med in medications:
            if med.raw.status != MedicationStatus.ACTIVE:
                continue
            active_by_ing[med.canonical_ingredient] = med
            if med.concept is not None and med.concept.drug_class and med.concept.drug_class != "unknown":
                active_by_class[med.concept.drug_class].append(med)

        alerts: list[SafetyAlert] = []
        seen_pairs: set[tuple[str, str]] = set()
        alert_idx = 1

        for rule in self.class_interactions:
            class_a = rule["class_a"]
            class_b = rule["class_b"]
            for med_a in active_by_class.get(class_a, []):
                for med_b in active_by_class.get(class_b, []):
                    ing_a, ing_b = med_a.canonical_ingredient, med_b.canonical_ingredient
                    pair_key = (min(ing_a, ing_b), max(ing_a, ing_b))
                    if pair_key in seen_pairs:
                        continue
                    seen_pairs.add(pair_key)
                    alerts.append(
                        SafetyAlert(
                            alert_id=f"ddi-{alert_idx}",
                            rule_id=self.rule_id,
                            severity=Severity(rule["severity"]),
                            title=f"Drug-Drug Interaction: {ing_a} + {ing_b}",
                            description=rule["description"],
                            involved_ingredients=[ing_a, ing_b],
                            evidence=[
                                f"{med_a.display_name} ({med_a.raw.provenance.source_id})",
                                f"{med_b.display_name} ({med_b.raw.provenance.source_id})",
                            ],
                        )
                    )
                    alert_idx += 1

        for rule in self.ingredient_interactions:
            drug_a = rule["drug_a"]
            drug_b = rule["drug_b"]
            if drug_a in active_by_ing and drug_b in active_by_ing:
                pair_key = (min(drug_a, drug_b), max(drug_a, drug_b))
                if pair_key in seen_pairs:
                    continue
                seen_pairs.add(pair_key)
                med_a = active_by_ing[drug_a]
                med_b = active_by_ing[drug_b]
                alerts.append(
                    SafetyAlert(
                        alert_id=f"ddi-{alert_idx}",
                        rule_id=self.rule_id,
                        severity=Severity(rule["severity"]),
                        title=f"Drug-Drug Interaction: {drug_a} + {drug_b}",
                        description=rule["description"],
                        involved_ingredients=[drug_a, drug_b],
                        evidence=[
                            f"{med_a.display_name} ({med_a.raw.provenance.source_id})",
                            f"{med_b.display_name} ({med_b.raw.provenance.source_id})",
                        ],
                    )
                )
                alert_idx += 1
        return alerts


class OpenFDADrugInteractionRule(SafetyRule):
    """Optional live lookup against OpenFDA drug labels for interactions not in local rules."""

    rule_id = "openfda_label_ddi"

    def __init__(self, client: Optional[OpenFDALabelClient] = None) -> None:
        self.client = client or OpenFDALabelClient()

    def evaluate(
        self,
        medications: list[NormalizedMedication],
        discrepancies: list[Discrepancy],
    ) -> list[SafetyAlert]:
        active_by_ing: dict[str, NormalizedMedication] = {}
        for med in medications:
            if med.raw.status == MedicationStatus.ACTIVE:
                active_by_ing[med.canonical_ingredient] = med

        ingredients = sorted(active_by_ing.keys())
        alerts: list[SafetyAlert] = []
        idx = 1
        for i, ing_a in enumerate(ingredients):
            for ing_b in ingredients[i + 1 :]:
                evidence_msg = self.client.check_pair_interaction(ing_a, ing_b)
                if not evidence_msg:
                    continue
                med_a = active_by_ing[ing_a]
                med_b = active_by_ing[ing_b]
                alerts.append(
                    SafetyAlert(
                        alert_id=f"openfda-ddi-{idx}",
                        rule_id=self.rule_id,
                        severity=Severity.MODERATE,
                        title=f"FDA Label Interaction Notice: {ing_a} + {ing_b}",
                        description=evidence_msg,
                        involved_ingredients=[ing_a, ing_b],
                        evidence=[
                            f"{med_a.display_name} ({med_a.raw.provenance.source_id})",
                            f"{med_b.display_name} ({med_b.raw.provenance.source_id})",
                        ],
                    )
                )
                idx += 1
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

    def __init__(
        self,
        rules: Optional[list[SafetyRule]] = None,
        *,
        enable_remote_openfda: bool = False,
        openfda_client: Optional[OpenFDALabelClient] = None,
    ) -> None:
        if rules is not None:
            self.rules: list[SafetyRule] = rules
        else:
            self.rules = [
                TherapeuticDuplicationRule(),
                DrugDrugInteractionRule(),
                HighAlertDiscrepancyRule(),
            ]
            if enable_remote_openfda:
                self.rules.append(OpenFDADrugInteractionRule(client=openfda_client))

    def run(
        self,
        target_meds: list[NormalizedMedication],
        discrepancies: list[Discrepancy],
    ) -> list[SafetyAlert]:
        alerts: list[SafetyAlert] = []
        seen_ddi_pairs: set[tuple[str, str]] = set()
        for rule in self.rules:
            for alert in rule.evaluate(target_meds, discrepancies):
                if alert.rule_id in {"high_priority_ddi", "openfda_label_ddi"} and len(alert.involved_ingredients) == 2:
                    pair = (min(alert.involved_ingredients), max(alert.involved_ingredients))
                    if pair in seen_ddi_pairs:
                        continue
                    seen_ddi_pairs.add(pair)
                alerts.append(alert)
        return alerts
