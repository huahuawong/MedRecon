# MedRecon

A modular, hybrid **Medication Reconciliation Engine** focused on **care-transition and hospital discharge reconciliation (Option A)**, architected to extend cleanly to **outpatient intake / OCR reconciliation (Option B)** and **polypharmacy / deprescribing review (Option C)**.

## Problem Statement

During hospital discharge and cross-clinic transitions, clinicians must manually compare fragmented EHR medication lists, pharmacy dispense records, and free-text discharge summaries. Manual reconciliation commonly causes:
- **Unintentional omissions** of chronic home medications
- **Unintended commissions** or stale hospital-only orders carried home
- **Dose / frequency / route mismatches** (e.g., *metoprolol succinate* vs. *tartrate*)
- **Therapeutic duplication** across brand/generic equivalents or shared drug classes (e.g., two PPIs or two ACE inhibitors)

**MedRecon** ingests multi-source medication records, normalizes them to canonical concepts (`RxCUI`, pharmacologic class, structured sig), deterministically computes discrepancies and clinical safety alerts with full source provenance, and outputs an auditable **Best Possible Medication History (BPMH)** and HL7 FHIR R4 `List` + `MedicationStatement` bundle.

## Design Principles

1. **Deterministic Core, Pluggable NLP/LLM Extraction**: Comparison, drug equivalence, and safety checks are deterministic and auditable. Free-text extraction supports both rule-based parsing and pluggable LLM extractors constrained by provenance spans.
2. **Extensible Source Adapters**: Add new channels (FHIR R4 bundles, discharge notes, outpatient pill-bottle OCR, pharmacy dispenses) without changing the reconciliation engine.
3. **Rule-Based Safety Plugins**: Safety rules (DDI, therapeutic duplication, high-alert meds, future renal/deprescribing checks) register independently.
4. **Zero Required Runtime Dependencies**: Core pipeline, CLI, evaluation harness, and unit tests run out of the box on Python 3.9+. Optional `api` extras expose FastAPI endpoints.

## Project Structure

```text
MedRecon/
├── docs/
│   └── architecture.md          # Detailed architecture, data flow & extension guide
├── data/
│   └── fixtures/                # Sample discharge transition scenarios (FHIR + notes + gold BPMH)
├── src/medrecon/
│   ├── models.py                # Canonical medication, provenance, discrepancy & BPMH models
│   ├── ingestion/
│   │   ├── base.py              # SourceAdapter interface
│   │   ├── fhir_r4.py           # HL7 FHIR R4 MedicationRequest/Statement/Dispense parser
│   │   └── clinical_note.py     # Free-text discharge/home medication extractor
│   ├── normalization/
│   │   ├── rxnorm.py            # Offline drug dictionary + live NLM RxNav API client
│   │   └── sig_parser.py        # Structured sig normalizer (dose, unit, route, frequency)
│   ├── reconciliation/
│   │   ├── engine.py            # Deterministic discrepancy detector & BPMH builder
│   │   └── safety.py            # Therapeutic duplication, DDI & high-alert rules
│   ├── export/
│   │   └── fhir_r4.py           # Export reconciled BPMH to FHIR R4 Bundle (List + MedicationStatement)
│   ├── eval/
│   │   └── benchmark.py         # Precision/Recall/Omission-rate evaluator over fixture scenarios
│   ├── api.py                   # Optional FastAPI service (graceful fallback if fastapi not installed)
│   └── cli.py                   # CLI to reconcile a case or run evaluation benchmarks
└── tests/                       # Unit & end-to-end tests
```

## Quick Start

Run the test suite (zero external dependencies required):

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

Run reconciliation on a sample discharge transition fixture:

```bash
PYTHONPATH=src python3 -m medrecon.cli reconcile \
  --case data/fixtures/discharge_chf_case.json
```

Run the benchmark evaluation harness across all fixture cases:

```bash
PYTHONPATH=src python3 -m medrecon.cli eval \
  --fixtures-dir data/fixtures
```

Optional API & dev setup (when network is available):

```bash
uv venv && source .venv/bin/activate
uv pip install -e ".[api,dev]"
uvicorn medrecon.api:app --reload
```
