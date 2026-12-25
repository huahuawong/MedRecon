from __future__ import annotations

from collections import defaultdict
from typing import Optional

from ..models import (
    BPMHEntry,
    ClinicianAction,
    Discrepancy,
    DiscrepancyType,
    MedicationStatus,
    NormalizedMedication,
    RawMedicationRecord,
    ReconciliationReport,
    Severity,
    SourceRole,
)
from ..normalization import RxNormResolver
from .safety import SafetyEngine

_CHRONIC_HIGH_RISK_CLASSES = {
    "anticoagulant_doac",
    "anticoagulant_vka",
    "antiplatelet_cox1",
    "antiplatelet_p2y12",
    "basal_insulin",
    "antiarrhythmic_class_iii",
    "cardiac_glycoside",
    "beta_blocker",
    "ace_inhibitor",
    "arb",
    "loop_diuretic",
}


class ReconciliationEngine:
    """Deterministic care-transition medication reconciliation engine.

    Compares `baseline` records (home BPMH, outpatient EHR, pharmacy dispenses) against
    `target` records (discharge orders, intake list, etc.) to produce auditable
    discrepancies, clinical safety alerts, and a proposed BPMH.
    """

    def __init__(
        self,
        resolver: Optional[RxNormResolver] = None,
        safety_engine: Optional[SafetyEngine] = None,
    ) -> None:
        self.resolver = resolver or RxNormResolver()
        self.safety_engine = safety_engine or SafetyEngine()

    def reconcile(
        self,
        raw_records: list[RawMedicationRecord],
        *,
        patient_id: str,
        encounter_id: str = "enc-unknown",
        transition_type: str = "discharge",
    ) -> ReconciliationReport:
        normalized = [self.resolver.resolve(r) for r in raw_records]
        baseline = [m for m in normalized if m.raw.role == SourceRole.BASELINE]
        target = [m for m in normalized if m.raw.role == SourceRole.TARGET]

        baseline_by_ing = self._group_by_ingredient(baseline)
        target_by_ing = self._group_by_ingredient(target)
        all_ingredients = sorted(set(baseline_by_ing.keys()) | set(target_by_ing.keys()))

        discrepancies: list[Discrepancy] = []
        proposed_bpmh: list[BPMHEntry] = []
        disc_counter = 1
        entry_counter = 1

        for ing in all_ingredients:
            b_list = baseline_by_ing.get(ing, [])
            t_list = target_by_ing.get(ing, [])
            b_rep = self._select_representative(b_list)
            t_rep = self._select_representative(t_list)

            item_discrepancies = self._compare_ingredient(
                ing, b_list, t_list, b_rep, t_rep, start_index=disc_counter
            )
            disc_counter += len(item_discrepancies)
            discrepancies.extend(item_discrepancies)

            bpmh_entry = self._build_bpmh_entry(
                entry_id=f"bpmh-{entry_counter}",
                b_rep=b_rep,
                t_rep=t_rep,
                discrepancies=item_discrepancies,
            )
            if bpmh_entry is not None:
                entry_counter += 1
                proposed_bpmh.append(bpmh_entry)

        dup_discrepancies = self._detect_class_duplications(target, start_index=disc_counter)
        discrepancies.extend(dup_discrepancies)

        safety_alerts = self.safety_engine.run(target, discrepancies)

        summary_text = self._build_summary(
            patient_id=patient_id,
            transition_type=transition_type,
            baseline_count=len(baseline),
            target_count=len(target),
            discrepancies=discrepancies,
            safety_alerts=safety_alerts,
        )

        return ReconciliationReport(
            patient_id=patient_id,
            encounter_id=encounter_id,
            transition_type=transition_type,
            baseline_count=len(baseline),
            target_count=len(target),
            discrepancies=discrepancies,
            safety_alerts=safety_alerts,
            proposed_bpmh=proposed_bpmh,
            summary_text=summary_text,
        )

    @staticmethod
    def _group_by_ingredient(
        meds: list[NormalizedMedication],
    ) -> dict[str, list[NormalizedMedication]]:
        grouped: dict[str, list[NormalizedMedication]] = defaultdict(list)
        for med in meds:
            grouped[med.canonical_ingredient].append(med)
        return grouped

    @staticmethod
    def _select_representative(
        meds: list[NormalizedMedication],
    ) -> Optional[NormalizedMedication]:
        if not meds:
            return None
        return sorted(
            meds,
            key=lambda m: (
                m.raw.status == MedicationStatus.ACTIVE,
                m.normalization_confidence,
                m.raw.provenance.recorded_at or "",
            ),
            reverse=True,
        )[0]

    def _compare_ingredient(
        self,
        ingredient: str,
        b_list: list[NormalizedMedication],
        t_list: list[NormalizedMedication],
        b_rep: Optional[NormalizedMedication],
        t_rep: Optional[NormalizedMedication],
        *,
        start_index: int,
    ) -> list[Discrepancy]:
        found: list[Discrepancy] = []
        idx = start_index

        b_active = b_rep is not None and b_rep.raw.status == MedicationStatus.ACTIVE
        t_active = t_rep is not None and t_rep.raw.status == MedicationStatus.ACTIVE

        if b_active and t_rep is None:
            severity = self._omission_severity(b_rep)
            found.append(
                Discrepancy(
                    discrepancy_id=f"disc-{idx}",
                    discrepancy_type=DiscrepancyType.OMISSION,
                    severity=severity,
                    ingredient=ingredient,
                    summary=f"{b_rep.display_name} present in baseline ({self._sig_summary(b_rep)}) but omitted from target orders.",
                    rationale=self._cite_sources(b_list, []),
                    baseline_meds=b_list,
                    target_meds=[],
                    recommended_action=ClinicianAction.CLARIFY,
                )
            )
            return found

        if b_rep is None and t_active:
            severity = Severity.HIGH if (t_rep.concept and t_rep.concept.is_high_alert) else Severity.LOW
            found.append(
                Discrepancy(
                    discrepancy_id=f"disc-{idx}",
                    discrepancy_type=DiscrepancyType.COMMISSION,
                    severity=severity,
                    ingredient=ingredient,
                    summary=f"New target medication {t_rep.display_name} ({self._sig_summary(t_rep)}) not found in baseline.",
                    rationale=self._cite_sources([], t_list),
                    baseline_meds=[],
                    target_meds=t_list,
                    recommended_action=(
                        ClinicianAction.KEEP
                        if not (t_rep.concept and t_rep.concept.is_high_alert)
                        else ClinicianAction.CLARIFY
                    ),
                )
            )
            return found

        if b_rep is None or t_rep is None:
            return found

        if b_rep.raw.status != t_rep.raw.status:
            found.append(
                Discrepancy(
                    discrepancy_id=f"disc-{idx}",
                    discrepancy_type=DiscrepancyType.STATUS_CONFLICT,
                    severity=Severity.HIGH if b_rep.raw.status == MedicationStatus.STOPPED else Severity.MODERATE,
                    ingredient=ingredient,
                    summary=(
                        f"{t_rep.display_name} status differs: baseline='{b_rep.raw.status.value}' "
                        f"vs target='{t_rep.raw.status.value}'."
                    ),
                    rationale=self._cite_sources(b_list, t_list),
                    baseline_meds=b_list,
                    target_meds=t_list,
                    recommended_action=ClinicianAction.CLARIFY,
                )
            )
            idx += 1

        if not (b_active and t_active):
            return found

        b_form = b_rep.concept.formulation if b_rep.concept else None
        t_form = t_rep.concept.formulation if t_rep.concept else None
        if b_form and t_form and b_form != "unspecified" and t_form != "unspecified" and b_form != t_form:
            found.append(
                Discrepancy(
                    discrepancy_id=f"disc-{idx}",
                    discrepancy_type=DiscrepancyType.FORMULATION_MISMATCH,
                    severity=Severity.HIGH,
                    ingredient=ingredient,
                    summary=(
                        f"Formulation mismatch for {ingredient}: baseline '{b_rep.display_name}' ({b_form}) "
                        f"vs target '{t_rep.display_name}' ({t_form})."
                    ),
                    rationale=self._cite_sources(b_list, t_list),
                    baseline_meds=b_list,
                    target_meds=t_list,
                    recommended_action=ClinicianAction.MODIFY,
                )
            )
            idx += 1

        if (
            b_rep.sig.dose_value is not None
            and t_rep.sig.dose_value is not None
            and (
                abs(b_rep.sig.dose_value - t_rep.sig.dose_value) > 1e-6
                or b_rep.sig.dose_unit != t_rep.sig.dose_unit
            )
        ):
            found.append(
                Discrepancy(
                    discrepancy_id=f"disc-{idx}",
                    discrepancy_type=DiscrepancyType.DOSE_MISMATCH,
                    severity=Severity.HIGH,
                    ingredient=ingredient,
                    summary=(
                        f"Dose mismatch for {t_rep.display_name}: baseline {b_rep.sig.dose_value:g} {b_rep.sig.dose_unit or ''} "
                        f"vs target {t_rep.sig.dose_value:g} {t_rep.sig.dose_unit or ''}."
                    ),
                    rationale=self._cite_sources(b_list, t_list),
                    baseline_meds=b_list,
                    target_meds=t_list,
                    recommended_action=ClinicianAction.CLARIFY,
                )
            )
            idx += 1

        if (
            b_rep.sig.frequency_per_day is not None
            and t_rep.sig.frequency_per_day is not None
            and abs(b_rep.sig.frequency_per_day - t_rep.sig.frequency_per_day) > 1e-6
        ):
            found.append(
                Discrepancy(
                    discrepancy_id=f"disc-{idx}",
                    discrepancy_type=DiscrepancyType.FREQUENCY_MISMATCH,
                    severity=Severity.MODERATE,
                    ingredient=ingredient,
                    summary=(
                        f"Frequency mismatch for {t_rep.display_name}: baseline {b_rep.sig.frequency_code or b_rep.sig.frequency_per_day} "
                        f"vs target {t_rep.sig.frequency_code or t_rep.sig.frequency_per_day}."
                    ),
                    rationale=self._cite_sources(b_list, t_list),
                    baseline_meds=b_list,
                    target_meds=t_list,
                    recommended_action=ClinicianAction.CLARIFY,
                )
            )
            idx += 1

        if b_rep.sig.route and t_rep.sig.route and b_rep.sig.route != t_rep.sig.route:
            found.append(
                Discrepancy(
                    discrepancy_id=f"disc-{idx}",
                    discrepancy_type=DiscrepancyType.ROUTE_MISMATCH,
                    severity=Severity.MODERATE,
                    ingredient=ingredient,
                    summary=f"Route mismatch for {t_rep.display_name}: baseline '{b_rep.sig.route}' vs target '{t_rep.sig.route}'.",
                    rationale=self._cite_sources(b_list, t_list),
                    baseline_meds=b_list,
                    target_meds=t_list,
                    recommended_action=ClinicianAction.CLARIFY,
                )
            )

        return found

    def _detect_class_duplications(
        self,
        target: list[NormalizedMedication],
        *,
        start_index: int,
    ) -> list[Discrepancy]:
        by_class: dict[str, dict[str, NormalizedMedication]] = defaultdict(dict)
        for med in target:
            if med.raw.status != MedicationStatus.ACTIVE or med.concept is None:
                continue
            dclass = med.concept.drug_class
            if dclass and dclass != "unknown":
                by_class[dclass][med.canonical_ingredient] = med

        dups: list[Discrepancy] = []
        idx = start_index
        for dclass, ing_map in sorted(by_class.items()):
            if len(ing_map) < 2:
                continue
            meds = list(ing_map.values())
            names = ", ".join(m.display_name for m in meds)
            dups.append(
                Discrepancy(
                    discrepancy_id=f"disc-{idx}",
                    discrepancy_type=DiscrepancyType.THERAPEUTIC_DUPLICATION,
                    severity=Severity.HIGH,
                    ingredient="+".join(sorted(ing_map.keys())),
                    summary=f"Duplicate active therapy in class '{dclass}': {names}.",
                    rationale=self._cite_sources([], meds),
                    baseline_meds=[],
                    target_meds=meds,
                    recommended_action=ClinicianAction.DISCONTINUE,
                )
            )
            idx += 1
        return dups

    @staticmethod
    def _build_bpmh_entry(
        *,
        entry_id: str,
        b_rep: Optional[NormalizedMedication],
        t_rep: Optional[NormalizedMedication],
        discrepancies: list[Discrepancy],
    ) -> Optional[BPMHEntry]:
        chosen = t_rep or b_rep
        if chosen is None:
            return None

        roles: list[SourceRole] = []
        if b_rep is not None:
            roles.append(SourceRole.BASELINE)
        if t_rep is not None:
            roles.append(SourceRole.TARGET)

        if not discrepancies:
            action = ClinicianAction.KEEP if chosen.raw.status == MedicationStatus.ACTIVE else ClinicianAction.DISCONTINUE
            notes = "Matched cleanly across baseline and target." if (b_rep and t_rep) else "No conflict detected."
        else:
            action = discrepancies[0].recommended_action
            notes = "; ".join(d.summary for d in discrepancies)

        return BPMHEntry(
            entry_id=entry_id,
            medication=chosen,
            proposed_action=action,
            source_roles=roles,
            notes=notes,
            discrepancy_ids=[d.discrepancy_id for d in discrepancies],
        )

    @staticmethod
    def _omission_severity(med: NormalizedMedication) -> Severity:
        if med.concept is not None and (
            med.concept.is_high_alert or med.concept.drug_class in _CHRONIC_HIGH_RISK_CLASSES
        ):
            return Severity.HIGH
        return Severity.MODERATE

    @staticmethod
    def _sig_summary(med: NormalizedMedication) -> str:
        parts = []
        if med.sig.dose_value is not None:
            parts.append(f"{med.sig.dose_value:g} {med.sig.dose_unit or ''}".strip())
        if med.sig.route:
            parts.append(med.sig.route)
        if med.sig.frequency_code:
            parts.append(med.sig.frequency_code)
        return " ".join(parts) or med.sig.raw_sig or "unspecified sig"

    @staticmethod
    def _cite_sources(
        b_list: list[NormalizedMedication],
        t_list: list[NormalizedMedication],
    ) -> str:
        citations: list[str] = []
        for label, group in (("Baseline", b_list), ("Target", t_list)):
            for m in group:
                prov = m.raw.provenance
                citations.append(
                    f"{label}[{prov.source_id}/{prov.resource_id}]: \"{prov.excerpt or m.raw.drug_text}\""
                )
        return " | ".join(citations)

    @staticmethod
    def _build_summary(
        *,
        patient_id: str,
        transition_type: str,
        baseline_count: int,
        target_count: int,
        discrepancies: list[Discrepancy],
        safety_alerts: list,
    ) -> str:
        high_count = sum(1 for d in discrepancies if d.severity == Severity.HIGH)
        return (
            f"Patient {patient_id} ({transition_type} reconciliation): "
            f"evaluated {baseline_count} baseline and {target_count} target medication records; "
            f"found {len(discrepancies)} discrepancies ({high_count} high-severity) "
            f"and {len(safety_alerts)} clinical safety alerts."
        )
