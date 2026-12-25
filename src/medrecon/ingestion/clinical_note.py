from __future__ import annotations

import re
from typing import Callable, Optional

from ..models import MedicationStatus, Provenance, RawMedicationRecord, SourceRole, SourceType
from .base import SourceAdapter

_LINE_PREFIX_RE = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")
_STATUS_HINT_RE = re.compile(
    r"\[?\b(?P<tag>HOLD|HELD|STOP|STOPPED|DISCONTINUE|DISCONTINUED|DC|NEW|MODIFIED|CONTINUE|RESUME)\b\]?:?\s*",
    re.IGNORECASE,
)
_DOSE_SPLIT_RE = re.compile(
    r"^(?P<drug>.+?)\s+(?=(?:\d+(?:\.\d+)?\s*(?:mg|mcg|g|ml|units?|iu|meq)\b))",
    re.IGNORECASE,
)

NoteExtractorFn = Callable[[str], list[dict[str, str]]]


class ClinicalNoteAdapter(SourceAdapter):
    """Parses unstructured medication lists from discharge summaries or intake notes.

    Supports an optional LLM-backed extractor callback while providing a deterministic
    regex/line parser fallback with exact provenance excerpts.
    """

    def __init__(self, llm_extractor: Optional[NoteExtractorFn] = None) -> None:
        self._llm_extractor = llm_extractor

    def parse(
        self,
        payload: str,
        *,
        patient_id: str,
        role: SourceRole,
        source_id: str,
        recorded_at: Optional[str] = None,
    ) -> list[RawMedicationRecord]:
        if self._llm_extractor is not None:
            return self._from_custom_extractor(
                payload, patient_id=patient_id, role=role, source_id=source_id, recorded_at=recorded_at
            )

        records: list[RawMedicationRecord] = []
        for idx, raw_line in enumerate(payload.splitlines(), start=1):
            cleaned = _LINE_PREFIX_RE.sub("", raw_line).strip()
            if not cleaned or cleaned.endswith(":"):
                continue

            status, intent_note, body = self._extract_status_tag(cleaned)
            drug_text, sig_text = self._split_drug_and_sig(body)
            if not drug_text:
                continue

            records.append(
                RawMedicationRecord(
                    record_id=f"{source_id}:line-{idx}",
                    patient_id=patient_id,
                    role=role,
                    drug_text=drug_text,
                    sig_text=sig_text,
                    status=status,
                    intent_note=intent_note,
                    provenance=Provenance(
                        source_type=SourceType.CLINICAL_NOTE,
                        source_id=source_id,
                        resource_id=f"line-{idx}",
                        recorded_at=recorded_at,
                        excerpt=raw_line.strip(),
                    ),
                )
            )
        return records

    def _from_custom_extractor(
        self,
        payload: str,
        *,
        patient_id: str,
        role: SourceRole,
        source_id: str,
        recorded_at: Optional[str],
    ) -> list[RawMedicationRecord]:
        assert self._llm_extractor is not None
        items = self._llm_extractor(payload)
        records: list[RawMedicationRecord] = []
        for idx, item in enumerate(items, start=1):
            excerpt = item.get("excerpt") or item.get("drug_text", "")
            if excerpt and excerpt.lower() not in payload.lower():
                continue
            raw_status = item.get("status", "active").lower()
            status = (
                MedicationStatus(raw_status)
                if raw_status in MedicationStatus._value2member_map_
                else MedicationStatus.ACTIVE
            )
            records.append(
                RawMedicationRecord(
                    record_id=f"{source_id}:nlp-{idx}",
                    patient_id=patient_id,
                    role=role,
                    drug_text=item["drug_text"],
                    sig_text=item.get("sig_text", ""),
                    status=status,
                    intent_note=item.get("intent_note"),
                    provenance=Provenance(
                        source_type=SourceType.CLINICAL_NOTE,
                        source_id=source_id,
                        resource_id=f"nlp-{idx}",
                        recorded_at=recorded_at,
                        excerpt=excerpt,
                    ),
                )
            )
        return records

    @staticmethod
    def _extract_status_tag(text: str) -> tuple[MedicationStatus, Optional[str], str]:
        match = _STATUS_HINT_RE.search(text)
        if not match:
            return MedicationStatus.ACTIVE, None, text
        tag = match.group("tag").upper()
        cleaned = (text[: match.start()] + text[match.end() :]).strip(" -–—")
        if tag in {"HOLD", "HELD"}:
            return MedicationStatus.ON_HOLD, f"Tagged {tag} in note", cleaned
        if tag in {"STOP", "STOPPED", "DISCONTINUE", "DISCONTINUED", "DC"}:
            return MedicationStatus.STOPPED, f"Tagged {tag} in note", cleaned
        return MedicationStatus.ACTIVE, f"Tagged {tag} in note", cleaned

    @staticmethod
    def _split_drug_and_sig(text: str) -> tuple[str, str]:
        match = _DOSE_SPLIT_RE.match(text)
        if match:
            drug = match.group("drug").strip(" ,;-")
            sig = text[match.end() :].strip()
            return drug, sig
        parts = [p.strip() for p in text.split(" - ", 1)]
        if len(parts) == 2:
            return parts[0], parts[1]
        return text.strip(), ""
