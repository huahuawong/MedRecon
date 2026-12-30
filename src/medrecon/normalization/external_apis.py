from __future__ import annotations

import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

_LOGGER = logging.getLogger(__name__)
_NETWORK_ERRORS = (OSError, urllib.error.URLError, ValueError, KeyError, TypeError)


def fetch_json(url: str, timeout_s: float = 4.0) -> dict[str, Any]:
    """Fetch JSON over HTTPS using the standard library."""
    req = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": "MedRecon/0.1.0"},
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        return json.loads(resp.read().decode("utf-8"))


class JsonDiskCache:
    """Lightweight JSON-backed key-value cache with safe fallback."""

    def __init__(self, cache_path: Optional[Path] = None) -> None:
        self.cache_path = cache_path
        self._data: dict[str, Any] = {}
        if cache_path is not None and cache_path.exists():
            try:
                loaded = json.loads(cache_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self._data = loaded
            except (OSError, ValueError) as exc:
                _LOGGER.debug("Failed to read cache %s: %s", cache_path, exc)
                self._data = {}

    def get(self, key: str) -> Any:
        return self._data.get(key)

    def __contains__(self, key: str) -> bool:
        return key in self._data

    def set(self, key: str, value: Any) -> None:
        self._data[key] = value
        if self.cache_path is not None:
            try:
                self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                self.cache_path.write_text(json.dumps(self._data, indent=2), encoding="utf-8")
            except OSError as exc:
                _LOGGER.debug("Failed to write cache %s: %s", self.cache_path, exc)


@dataclass
class FDADrugLabel:
    """Subset of structured fields extracted from an OpenFDA drug label."""

    query_name: str
    generic_names: list[str] = field(default_factory=list)
    brand_names: list[str] = field(default_factory=list)
    rxcuis: list[str] = field(default_factory=list)
    pharm_classes_epc: list[str] = field(default_factory=list)
    drug_interactions: list[str] = field(default_factory=list)
    boxed_warning: list[str] = field(default_factory=list)
    contraindications: list[str] = field(default_factory=list)
    set_id: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "query_name": self.query_name,
            "generic_names": self.generic_names,
            "brand_names": self.brand_names,
            "rxcuis": self.rxcuis,
            "pharm_classes_epc": self.pharm_classes_epc,
            "drug_interactions": self.drug_interactions,
            "boxed_warning": self.boxed_warning,
            "contraindications": self.contraindications,
            "set_id": self.set_id,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> FDADrugLabel:
        return cls(
            query_name=data["query_name"],
            generic_names=list(data.get("generic_names", [])),
            brand_names=list(data.get("brand_names", [])),
            rxcuis=list(data.get("rxcuis", [])),
            pharm_classes_epc=list(data.get("pharm_classes_epc", [])),
            drug_interactions=list(data.get("drug_interactions", [])),
            boxed_warning=list(data.get("boxed_warning", [])),
            contraindications=list(data.get("contraindications", [])),
            set_id=data.get("set_id"),
        )


@dataclass
class DailyMedSPL:
    """Structured Product Labeling (SPL) metadata from NLM DailyMed."""

    setid: str
    title: str
    published_date: Optional[str] = None
    spl_version: Optional[int] = None
    rxcui: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "setid": self.setid,
            "title": self.title,
            "published_date": self.published_date,
            "spl_version": self.spl_version,
            "rxcui": self.rxcui,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DailyMedSPL:
        return cls(
            setid=data["setid"],
            title=data["title"],
            published_date=data.get("published_date"),
            spl_version=data.get("spl_version"),
            rxcui=data.get("rxcui"),
        )


def _extract_snippet(text: str, term: str, window: int = 120) -> Optional[str]:
    match = re.search(rf"\b{re.escape(term)}\b", text, re.IGNORECASE)
    if not match:
        return None
    start = max(0, match.start() - window)
    end = min(len(text), match.end() + window)
    snippet = " ".join(text[start:end].split())
    if start > 0:
        snippet = "..." + snippet
    if end < len(text):
        snippet = snippet + "..."
    return snippet


class OpenFDALabelClient:
    """Client for the OpenFDA Drug Labeling API (https://api.fda.gov/drug/label.json)."""

    BASE_URL = "https://api.fda.gov/drug/label.json"

    def __init__(
        self,
        *,
        timeout_s: float = 4.0,
        api_key: Optional[str] = None,
        cache_path: Optional[Path] = None,
        http_get: Optional[Callable[[str, float], dict[str, Any]]] = None,
    ) -> None:
        self.timeout_s = timeout_s
        self.api_key = api_key
        self._cache = JsonDiskCache(cache_path)
        self._http_get = http_get or fetch_json

    def fetch_label(self, drug_name: str) -> Optional[FDADrugLabel]:
        key = drug_name.strip().lower()
        if not key:
            return None
        if key in self._cache:
            cached = self._cache.get(key)
            return FDADrugLabel.from_dict(cached) if cached is not None else None

        escaped = key.replace('"', "")
        search_expr = f'openfda.generic_name:"{escaped}"+openfda.brand_name:"{escaped}"'
        params: dict[str, str] = {"search": search_expr, "limit": "1"}
        if self.api_key:
            params["api_key"] = self.api_key
        url = f"{self.BASE_URL}?{urllib.parse.urlencode(params, safe=':+')}"

        try:
            payload = self._http_get(url, self.timeout_s)
            results = payload.get("results") or []
            if not results:
                self._cache.set(key, None)
                return None
            item = results[0]
            openfda = item.get("openfda") or {}
            label = FDADrugLabel(
                query_name=key,
                generic_names=list(openfda.get("generic_name") or []),
                brand_names=list(openfda.get("brand_name") or []),
                rxcuis=[str(x) for x in (openfda.get("rxcui") or [])],
                pharm_classes_epc=list(openfda.get("pharm_class_epc") or []),
                drug_interactions=list(item.get("drug_interactions") or []),
                boxed_warning=list(item.get("boxed_warning") or []),
                contraindications=list(item.get("contraindications") or []),
                set_id=item.get("set_id"),
            )
            self._cache.set(key, label.to_dict())
            return label
        except _NETWORK_ERRORS as exc:
            _LOGGER.debug("OpenFDA lookup failed for %s: %s", key, exc)
            self._cache.set(key, None)
            return None

    def check_pair_interaction(
        self,
        ingredient_a: str,
        ingredient_b: str,
    ) -> Optional[str]:
        """Check if either drug's FDA label mentions the other ingredient in interaction/warning text."""
        for source_drug, target_drug in ((ingredient_a, ingredient_b), (ingredient_b, ingredient_a)):
            label = self.fetch_label(source_drug)
            if label is None:
                continue
            sections = label.drug_interactions + label.contraindications + label.boxed_warning
            for section in sections:
                snippet = _extract_snippet(section, target_drug)
                if snippet:
                    return f"OpenFDA label for {source_drug} mentions {target_drug}: {snippet}"
        return None


class DailyMedClient:
    """Client for the NLM DailyMed REST v2 API."""

    BASE_URL = "https://dailymed.nlm.nih.gov/dailymed/services/v2"

    def __init__(
        self,
        *,
        timeout_s: float = 4.0,
        cache_path: Optional[Path] = None,
        http_get: Optional[Callable[[str, float], dict[str, Any]]] = None,
    ) -> None:
        self.timeout_s = timeout_s
        self._cache = JsonDiskCache(cache_path)
        self._http_get = http_get or fetch_json

    def fetch_spl_by_rxcui(self, rxcui: str) -> Optional[DailyMedSPL]:
        clean = rxcui.strip()
        if not clean:
            return None
        cache_key = f"rxcui:{clean}"
        return self._fetch_first_spl(
            cache_key,
            f"{self.BASE_URL}/spls.json?{urllib.parse.urlencode({'rxcui': clean, 'pagesize': '1'})}",
            rxcui=clean,
        )

    def fetch_spl_by_drug_name(self, drug_name: str) -> Optional[DailyMedSPL]:
        clean = drug_name.strip().lower()
        if not clean:
            return None
        cache_key = f"name:{clean}"
        return self._fetch_first_spl(
            cache_key,
            f"{self.BASE_URL}/spls.json?{urllib.parse.urlencode({'drug_name': clean, 'pagesize': '1'})}",
        )

    def _fetch_first_spl(
        self,
        cache_key: str,
        url: str,
        *,
        rxcui: Optional[str] = None,
    ) -> Optional[DailyMedSPL]:
        if cache_key in self._cache:
            cached = self._cache.get(cache_key)
            return DailyMedSPL.from_dict(cached) if cached is not None else None
        try:
            payload = self._http_get(url, self.timeout_s)
            entries = payload.get("data") or []
            if not entries:
                self._cache.set(cache_key, None)
                return None
            first = entries[0]
            spl = DailyMedSPL(
                setid=str(first["setid"]),
                title=str(first.get("title") or ""),
                published_date=first.get("published_date"),
                spl_version=first.get("spl_version"),
                rxcui=rxcui,
            )
            self._cache.set(cache_key, spl.to_dict())
            return spl
        except _NETWORK_ERRORS as exc:
            _LOGGER.debug("DailyMed lookup failed for %s: %s", cache_key, exc)
            self._cache.set(cache_key, None)
            return None
