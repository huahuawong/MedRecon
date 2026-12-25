from __future__ import annotations

import re
from typing import Optional

from ..models import ParsedSig, RawMedicationRecord

_DOSE_RE = re.compile(r"(?P<val>\d+(?:\.\d+)?)\s*(?P<unit>mg|mcg|g|ml|units?|iu|meq)\b", re.IGNORECASE)

_ROUTE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(?:po|p\.o\.|by mouth|orally|oral)\b", re.IGNORECASE), "oral"),
    (re.compile(r"\b(?:iv|intravenous(?:ly)?)\b", re.IGNORECASE), "iv"),
    (re.compile(r"\b(?:sq|sc|subq|subcutaneous(?:ly)?)\b", re.IGNORECASE), "subcutaneous"),
    (re.compile(r"\b(?:im|intramuscular(?:ly)?)\b", re.IGNORECASE), "im"),
    (re.compile(r"\b(?:sl|sublingual(?:ly)?)\b", re.IGNORECASE), "sublingual"),
    (re.compile(r"\b(?:inh|inhal(?:e|ed|ation)|puff(?:s)?)\b", re.IGNORECASE), "inhalation"),
    (re.compile(r"\b(?:top|topical(?:ly)?|apply)\b", re.IGNORECASE), "topical"),
]

_FREQ_PATTERNS: list[tuple[re.Pattern[str], str, float]] = [
    (re.compile(r"\b(?:qid|four times (?:a )?day|4x/day|q6h)\b", re.IGNORECASE), "QID", 4.0),
    (re.compile(r"\b(?:tid|three times (?:a )?day|3x/day|q8h)\b", re.IGNORECASE), "TID", 3.0),
    (re.compile(r"\b(?:bid|twice (?:a )?day|twice daily|2x/day|q12h)\b", re.IGNORECASE), "BID", 2.0),
    (re.compile(r"\b(?:qhs|at bedtime|nightly|every night)\b", re.IGNORECASE), "QHS", 1.0),
    (re.compile(r"\b(?:qd|od|once (?:a )?day|once daily|every day|daily|q24h)\b", re.IGNORECASE), "QD", 1.0),
    (re.compile(r"\b(?:qod|every other day)\b", re.IGNORECASE), "QOD", 0.5),
    (re.compile(r"\b(?:qwk|once weekly|weekly)\b", re.IGNORECASE), "QWK", round(1.0 / 7.0, 4)),
]

_PRN_RE = re.compile(r"\b(?:prn|as needed)\b", re.IGNORECASE)


def parse_sig(sig_text: str, raw: Optional[RawMedicationRecord] = None) -> ParsedSig:
    """Parse free-text sig and merge with any structured fields already present on raw record."""
    text = (sig_text or "").strip()

    dose_val: Optional[float] = raw.dose_value if raw else None
    dose_unit: Optional[str] = raw.dose_unit if raw else None
    if dose_val is None and text:
        dose_match = _DOSE_RE.search(text)
        if dose_match:
            dose_val = float(dose_match.group("val"))
            dose_unit = _normalize_unit(dose_match.group("unit"))
    elif dose_unit:
        dose_unit = _normalize_unit(dose_unit)

    route: Optional[str] = raw.route.lower() if (raw and raw.route) else None
    if route is None and text:
        for pattern, canonical_route in _ROUTE_PATTERNS:
            if pattern.search(text):
                route = canonical_route
                break

    freq_code: Optional[str] = None
    freq_per_day: Optional[float] = raw.frequency_per_day if raw else None
    for pattern, code, per_day in _FREQ_PATTERNS:
        if text and pattern.search(text):
            freq_code = code
            if freq_per_day is None:
                freq_per_day = per_day
            break
    if freq_code is None and freq_per_day is not None:
        freq_code = _freq_code_from_rate(freq_per_day)

    prn = bool(_PRN_RE.search(text)) if text else False

    return ParsedSig(
        raw_sig=text,
        dose_value=dose_val,
        dose_unit=dose_unit,
        route=route,
        frequency_code=freq_code,
        frequency_per_day=freq_per_day,
        prn=prn,
    )


def _normalize_unit(unit: str) -> str:
    lowered = unit.lower().strip()
    if lowered in {"unit", "units"}:
        return "units"
    return lowered


def _freq_code_from_rate(rate: float) -> str:
    if abs(rate - 1.0) < 1e-6:
        return "QD"
    if abs(rate - 2.0) < 1e-6:
        return "BID"
    if abs(rate - 3.0) < 1e-6:
        return "TID"
    if abs(rate - 4.0) < 1e-6:
        return "QID"
    return f"{rate:g}/d"
