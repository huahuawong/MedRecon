from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from ..models import RawMedicationRecord, SourceRole


class SourceAdapter(ABC):
    """Abstract adapter converting a source payload into RawMedicationRecord items."""

    @abstractmethod
    def parse(
        self,
        payload: Any,
        *,
        patient_id: str,
        role: SourceRole,
        source_id: str,
    ) -> list[RawMedicationRecord]:
        """Parse an input payload into normalized-ready raw medication records."""
