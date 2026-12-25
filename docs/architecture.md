# MedRecon Architecture & Extension Guide

## 1. Pipeline Overview

```text
[Sources: Home EHR / Pharmacy Dispense / Inpatient Orders / Discharge Summary]
        │
        ▼
[1. Ingestion Adapters]  (SourceAdapter -> RawMedicationRecord + Provenance)
        │
        ▼
[2. Normalization]       (RxNorm/RxClass Resolver + Sig Parser -> NormalizedMedication)
        │
        ▼
[3. Reconciliation Engine] (Compare Baseline vs. Target -> Discrepancy + Proposed BPMH)
        │
        ▼
[4. Safety Rule Engine]  (Therapeutic Duplication, DDIs, High-Alert Meds -> SafetyAlert)
        │
        ▼
[5. Output & Audit]      (Clinician Review Decisions -> HL7 FHIR R4 Bundle Export)
```

## 2. Core Design Decisions

- **Baseline vs. Target Abstraction**: Rather than hardcoding "Home vs. Discharge", the engine reconciles a `baseline` list (prior-to-admission home meds + pharmacy dispenses) against a `target` list (new discharge orders / proposed plan). This lets the exact same engine handle:
  - **Option A (Discharge)**: `baseline = Home BPMH + Pharmacy Fills`, `target = Discharge Medication Orders`
  - **Option B (Outpatient Intake)**: `baseline = EHR Active Meds`, `target = Patient-Reported / OCR Pill Bottles`
  - **Option C (Polypharmacy Review)**: `baseline = Longitudinal Active Prescriptions`, `target = Same (Self-Audit for DDIs, Duplicates, Deprescribing)`
- **Provenance First**: Every `RawMedicationRecord` carries `source_type`, `source_id`, `resource_id`, `recorded_at`, and `text_span` / `excerpt`. Every flagged discrepancy cites both sides so clinicians can verify at a glance.
- **Pluggable Terminology (`RxNormResolver`)**: Uses an in-memory local RxNorm/RxClass catalog for deterministic offline operation and testing, with an optional live NLM RxNav REST lookup (`https://rxnav.nlm.nih.gov/REST`) and local JSON cache.

## 3. Extending to Future Options

1. **Adding an LLM Extractor (Option A notes / Option B OCR)**:
   Implement a subclass of `SourceAdapter` in `src/medrecon/ingestion/` that maps unstructured notes or vision-OCR text into `RawMedicationRecord` objects with exact character offsets in `Provenance.excerpt`.
2. **Adding Clinical Safety Rules (Option C Polypharmacy)**:
   Register new `SafetyRule` callables in `src/medrecon/reconciliation/safety.py` (e.g., Beers Criteria checks, renal eGFR dose thresholds, anticholinergic burden scoring).
3. **Connecting Synthea / MIMIC-IV-FHIR**:
   Feed standard HL7 FHIR R4 `Bundle` JSON files directly into `FHIRR4Adapter`.
