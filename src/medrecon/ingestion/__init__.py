from __future__ import annotations

from .base import SourceAdapter
from .clinical_note import ClinicalNoteAdapter
from .fhir_r4 import FHIRR4Adapter

__all__ = ["ClinicalNoteAdapter", "FHIRR4Adapter", "SourceAdapter"]
