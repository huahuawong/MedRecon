from __future__ import annotations

from typing import Any, Dict, Optional

from .eval import load_and_reconcile_case
from .export import export_bpmh_fhir_bundle

try:
    from fastapi import FastAPI
    from pydantic import BaseModel

    class TransitionRequest(BaseModel):
        patient_id: str
        encounter_id: str = "enc-1"
        transition_type: str = "discharge"
        baseline_fhir: Optional[Dict[str, Any]] = None
        baseline_note: Optional[str] = None
        target_fhir: Optional[Dict[str, Any]] = None
        target_note: Optional[str] = None

    app = FastAPI(title="MedRecon API", version="0.1.0")

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/reconcile")
    def reconcile(req: TransitionRequest) -> dict[str, Any]:
        report = load_and_reconcile_case(req.model_dump())
        return {
            "report": report.to_dict(),
            "fhir_bundle": export_bpmh_fhir_bundle(report),
        }

except ImportError:
    app = None  # Install optional `api` extra (`pip install -e ".[api]"`) to enable FastAPI.
