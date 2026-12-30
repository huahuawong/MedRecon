from __future__ import annotations

import logging
import re
import urllib.error
import urllib.parse
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable, Optional

from ..models import NormalizedMedication, RawMedicationRecord, RxNormConcept
from .external_apis import JsonDiskCache, fetch_json
from .sig_parser import parse_sig

_LOGGER = logging.getLogger(__name__)
_NETWORK_ERRORS = (OSError, urllib.error.URLError, ValueError, KeyError, TypeError)

_CLEAN_RE = re.compile(r"[^a-z0-9\s]+")
_STRIP_STRENGTH_RE = re.compile(
    r"\b\d+(?:\.\d+)?\s*(?:mg|mcg|g|ml|units?|iu|meq)\b|\b(?:tablet|tab|capsule|cap|oral|er|xl|sr)\b",
    re.IGNORECASE,
)

# Curated offline RxNorm + RxClass catalog for deterministic reconciliation & tests.
_CATALOG: list[tuple[list[str], RxNormConcept]] = [
    (
        ["metoprolol succinate", "toprol xl", "toprol-xl", "metoprolol er", "866427"],
        RxNormConcept(
            rxcui="866427",
            name="Metoprolol Succinate ER",
            ingredient="metoprolol",
            ingredient_rxcui="6918",
            drug_class="beta_blocker",
            atc_code="C07AB02",
            formulation="succinate_er",
        ),
    ),
    (
        ["metoprolol tartrate", "lopressor", "metoprolol ir", "866924"],
        RxNormConcept(
            rxcui="866924",
            name="Metoprolol Tartrate",
            ingredient="metoprolol",
            ingredient_rxcui="6918",
            drug_class="beta_blocker",
            atc_code="C07AB02",
            formulation="tartrate_ir",
        ),
    ),
    (
        ["metoprolol", "6918"],
        RxNormConcept(
            rxcui="6918",
            name="Metoprolol",
            ingredient="metoprolol",
            ingredient_rxcui="6918",
            drug_class="beta_blocker",
            atc_code="C07AB02",
            formulation="unspecified",
        ),
    ),
    (
        ["carvedilol", "coreg", "20352"],
        RxNormConcept(
            rxcui="20352",
            name="Carvedilol",
            ingredient="carvedilol",
            ingredient_rxcui="20352",
            drug_class="beta_blocker",
            atc_code="C07AG02",
        ),
    ),
    (
        ["lisinopril", "prinivil", "zestril", "29046", "314076"],
        RxNormConcept(
            rxcui="29046",
            name="Lisinopril",
            ingredient="lisinopril",
            ingredient_rxcui="29046",
            drug_class="ace_inhibitor",
            atc_code="C09AA03",
        ),
    ),
    (
        ["enalapril", "vasotec", "3827"],
        RxNormConcept(
            rxcui="3827",
            name="Enalapril",
            ingredient="enalapril",
            ingredient_rxcui="3827",
            drug_class="ace_inhibitor",
            atc_code="C09AA02",
        ),
    ),
    (
        ["losartan", "cozaar", "52175"],
        RxNormConcept(
            rxcui="52175",
            name="Losartan",
            ingredient="losartan",
            ingredient_rxcui="52175",
            drug_class="arb",
            atc_code="C09CA01",
        ),
    ),
    (
        ["furosemide", "lasix", "4603", "310429"],
        RxNormConcept(
            rxcui="4603",
            name="Furosemide",
            ingredient="furosemide",
            ingredient_rxcui="4603",
            drug_class="loop_diuretic",
            atc_code="C03CA01",
        ),
    ),
    (
        ["spironolactone", "aldactone", "9997"],
        RxNormConcept(
            rxcui="9997",
            name="Spironolactone",
            ingredient="spironolactone",
            ingredient_rxcui="9997",
            drug_class="mra_diuretic",
            atc_code="C03DA01",
        ),
    ),
    (
        ["atorvastatin", "lipitor", "83367", "617314"],
        RxNormConcept(
            rxcui="83367",
            name="Atorvastatin",
            ingredient="atorvastatin",
            ingredient_rxcui="83367",
            drug_class="statin",
            atc_code="C10AA05",
        ),
    ),
    (
        ["rosuvastatin", "crestor", "301542"],
        RxNormConcept(
            rxcui="301542",
            name="Rosuvastatin",
            ingredient="rosuvastatin",
            ingredient_rxcui="301542",
            drug_class="statin",
            atc_code="C10AA07",
        ),
    ),
    (
        ["simvastatin", "zocor", "36567"],
        RxNormConcept(
            rxcui="36567",
            name="Simvastatin",
            ingredient="simvastatin",
            ingredient_rxcui="36567",
            drug_class="statin",
            atc_code="C10AA01",
        ),
    ),
    (
        ["omeprazole", "prilosec", "7646"],
        RxNormConcept(
            rxcui="7646",
            name="Omeprazole",
            ingredient="omeprazole",
            ingredient_rxcui="7646",
            drug_class="proton_pump_inhibitor",
            atc_code="A02BC01",
        ),
    ),
    (
        ["pantoprazole", "protonix", "40790"],
        RxNormConcept(
            rxcui="40790",
            name="Pantoprazole",
            ingredient="pantoprazole",
            ingredient_rxcui="40790",
            drug_class="proton_pump_inhibitor",
            atc_code="A02BC02",
        ),
    ),
    (
        ["apixaban", "eliquis", "1364430"],
        RxNormConcept(
            rxcui="1364430",
            name="Apixaban",
            ingredient="apixaban",
            ingredient_rxcui="1364430",
            drug_class="anticoagulant_doac",
            atc_code="B01AF02",
            is_high_alert=True,
        ),
    ),
    (
        ["rivaroxaban", "xarelto", "1114195"],
        RxNormConcept(
            rxcui="1114195",
            name="Rivaroxaban",
            ingredient="rivaroxaban",
            ingredient_rxcui="1114195",
            drug_class="anticoagulant_doac",
            atc_code="B01AF01",
            is_high_alert=True,
        ),
    ),
    (
        ["warfarin", "coumadin", "11289"],
        RxNormConcept(
            rxcui="11289",
            name="Warfarin",
            ingredient="warfarin",
            ingredient_rxcui="11289",
            drug_class="anticoagulant_vka",
            atc_code="B01AA03",
            is_high_alert=True,
        ),
    ),
    (
        ["aspirin", "asa", "ecotrin", "1191"],
        RxNormConcept(
            rxcui="1191",
            name="Aspirin",
            ingredient="aspirin",
            ingredient_rxcui="1191",
            drug_class="antiplatelet_cox1",
            atc_code="B01AC06",
        ),
    ),
    (
        ["clopidogrel", "plavix", "32968"],
        RxNormConcept(
            rxcui="32968",
            name="Clopidogrel",
            ingredient="clopidogrel",
            ingredient_rxcui="32968",
            drug_class="antiplatelet_p2y12",
            atc_code="B01AC04",
            is_high_alert=True,
        ),
    ),
    (
        ["metformin", "glucophage", "6809", "860975"],
        RxNormConcept(
            rxcui="6809",
            name="Metformin",
            ingredient="metformin",
            ingredient_rxcui="6809",
            drug_class="biguanide",
            atc_code="A10BA02",
        ),
    ),
    (
        ["insulin glargine", "lantus", "basaglar", "274783"],
        RxNormConcept(
            rxcui="274783",
            name="Insulin Glargine",
            ingredient="insulin glargine",
            ingredient_rxcui="274783",
            drug_class="basal_insulin",
            atc_code="A10AE04",
            is_high_alert=True,
        ),
    ),
    (
        ["levothyroxine", "synthroid", "levoxyl", "10582"],
        RxNormConcept(
            rxcui="10582",
            name="Levothyroxine",
            ingredient="levothyroxine",
            ingredient_rxcui="10582",
            drug_class="thyroid_hormone",
            atc_code="H03AA01",
        ),
    ),
    (
        ["amiodarone", "cordarone", "pacerone", "703"],
        RxNormConcept(
            rxcui="703",
            name="Amiodarone",
            ingredient="amiodarone",
            ingredient_rxcui="703",
            drug_class="antiarrhythmic_class_iii",
            atc_code="C01BD01",
            is_high_alert=True,
        ),
    ),
    (
        ["digoxin", "lanoxin", "3407"],
        RxNormConcept(
            rxcui="3407",
            name="Digoxin",
            ingredient="digoxin",
            ingredient_rxcui="3407",
            drug_class="cardiac_glycoside",
            atc_code="C01AA05",
            is_high_alert=True,
        ),
    ),
    (
        ["ibuprofen", "advil", "motrin", "5640"],
        RxNormConcept(
            rxcui="5640",
            name="Ibuprofen",
            ingredient="ibuprofen",
            ingredient_rxcui="5640",
            drug_class="nsaid",
            atc_code="M01AE01",
        ),
    ),
    (
        ["naproxen", "aleve", "naprosyn", "7258"],
        RxNormConcept(
            rxcui="7258",
            name="Naproxen",
            ingredient="naproxen",
            ingredient_rxcui="7258",
            drug_class="nsaid",
            atc_code="M01AE02",
        ),
    ),
]


_RXCLASS_TO_DRUG_CLASS: list[tuple[str, str]] = [
    ("proton pump inhibitor", "ppi"),
    ("hmg coa reductase", "statin"),
    ("hmg-coa reductase", "statin"),
    ("beta blocking", "beta_blocker"),
    ("beta-adrenergic blocker", "beta_blocker"),
    ("ace inhibitor", "ace_inhibitor"),
    ("angiotensin converting enzyme", "ace_inhibitor"),
    ("angiotensin ii receptor", "arb"),
    ("angiotensin 2 receptor", "arb"),
    ("nonsteroidal anti-inflammatory", "nsaid"),
    ("antiinflammatory and antirheumatic products, non-steroids", "nsaid"),
    ("loop diuretic", "loop_diuretic"),
    ("high-ceiling diuretic", "loop_diuretic"),
    ("aldosterone antagonist", "mra_diuretic"),
    ("vitamin k antagonist", "anticoagulant_vka"),
    ("direct factor xa inhibitor", "anticoagulant_doac"),
    ("direct thrombin inhibitor", "anticoagulant_doac"),
    ("platelet aggregation inhibitor", "antiplatelet_p2y12"),
    ("selective serotonin reuptake", "ssri"),
]


def _map_rxclass_name(class_name: str) -> tuple[str, bool]:
    """Map an RxClass name to MedRecon's canonical taxonomy, returning (drug_class, is_canonical)."""
    lowered = class_name.lower()
    for needle, mapped in _RXCLASS_TO_DRUG_CLASS:
        if needle in lowered:
            return mapped, True
    slug = re.sub(r"[^a-z0-9]+", "_", lowered).strip("_")
    return (slug, False) if slug else ("unknown", False)


class RxNormResolver:
    """Resolves medication names/RxCUIs to canonical RxNormConcept objects.

    Uses a deterministic local dictionary first, with optional live NLM RxNav + RxClass API lookup.
    """

    RXNAV_BASE = "https://rxnav.nlm.nih.gov/REST"

    def __init__(
        self,
        *,
        enable_remote: bool = False,
        timeout_s: float = 3.0,
        cache_path: Optional[Path] = None,
        http_get: Optional[Callable[[str, float], dict[str, Any]]] = None,
    ) -> None:
        self.enable_remote = enable_remote
        self.timeout_s = timeout_s
        self._http_get = http_get or fetch_json
        self._by_rxcui: dict[str, RxNormConcept] = {}
        self._by_alias: list[tuple[str, RxNormConcept]] = []
        self._remote_cache = JsonDiskCache(cache_path)

        for aliases, concept in _CATALOG:
            self._by_rxcui[concept.rxcui] = concept
            for alias in aliases:
                if alias.isdigit():
                    self._by_rxcui[alias] = concept
                else:
                    self._by_alias.append((alias.lower(), concept))

        self._by_alias.sort(key=lambda pair: len(pair[0]), reverse=True)

    def resolve(self, raw: RawMedicationRecord) -> NormalizedMedication:
        concept, confidence = self.lookup_concept(raw.drug_text, rxcui_hint=raw.rxcui_hint)
        sig = parse_sig(raw.sig_text or raw.drug_text, raw=raw)
        return NormalizedMedication(
            raw=raw,
            concept=concept,
            sig=sig,
            normalization_confidence=confidence,
        )

    def lookup_concept(
        self, drug_text: str, rxcui_hint: Optional[str] = None
    ) -> tuple[Optional[RxNormConcept], float]:
        if rxcui_hint and rxcui_hint in self._by_rxcui:
            return self._by_rxcui[rxcui_hint], 1.0

        normalized = _CLEAN_RE.sub(" ", drug_text.lower()).strip()
        for alias, concept in self._by_alias:
            if re.search(rf"\b{re.escape(alias)}\b", normalized):
                return concept, 0.95

        stripped = _STRIP_STRENGTH_RE.sub(" ", normalized)
        stripped = " ".join(stripped.split())
        for alias, concept in self._by_alias:
            if alias == stripped or re.search(rf"\b{re.escape(alias)}\b", stripped):
                return concept, 0.85

        if self.enable_remote and stripped:
            remote_concept = self._lookup_rxnav(stripped)
            if remote_concept is not None:
                return remote_concept, 0.80

        return None, 0.30

    def _lookup_rxnav(self, drug_name: str) -> Optional[RxNormConcept]:
        if drug_name in self._remote_cache:
            cached = self._remote_cache.get(drug_name)
            return RxNormConcept(**cached) if cached is not None else None
        try:
            query = urllib.parse.urlencode({"name": drug_name})
            url = f"{self.RXNAV_BASE}/rxcui.json?{query}"
            data = self._http_get(url, self.timeout_s)
            ids = (data.get("idGroup") or {}).get("rxnormId") or []
            if not ids:
                self._remote_cache.set(drug_name, None)
                return None
            rxcui = str(ids[0])
            ingredient, ingredient_rxcui = self._lookup_rxnav_ingredient(rxcui, fallback=drug_name)
            drug_class, atc_code = self._lookup_rxclass(ingredient_rxcui)

            concept = RxNormConcept(
                rxcui=rxcui,
                name=drug_name.title(),
                ingredient=ingredient,
                ingredient_rxcui=ingredient_rxcui,
                drug_class=drug_class,
                atc_code=atc_code,
            )
            self._remote_cache.set(drug_name, asdict(concept))
            return concept
        except _NETWORK_ERRORS as exc:
            _LOGGER.debug("RxNav lookup failed for %s: %s", drug_name, exc)
            self._remote_cache.set(drug_name, None)
            return None

    def _lookup_rxnav_ingredient(self, rxcui: str, *, fallback: str) -> tuple[str, str]:
        try:
            url = f"{self.RXNAV_BASE}/rxcui/{rxcui}/related.json?tty=IN"
            data = self._http_get(url, self.timeout_s)
            groups = (data.get("relatedGroup") or {}).get("conceptGroup") or []
            for group in groups:
                props = group.get("conceptProperties") or []
                if props:
                    return str(props[0]["name"]).lower(), str(props[0]["rxcui"])
        except _NETWORK_ERRORS as exc:
            _LOGGER.debug("RxNav ingredient lookup failed for %s: %s", rxcui, exc)
        return fallback.lower(), rxcui

    def _lookup_rxclass(self, rxcui: str) -> tuple[str, Optional[str]]:
        try:
            url = f"{self.RXNAV_BASE}/rxclass/class/byRxcui.json?rxcui={rxcui}"
            data = self._http_get(url, self.timeout_s)
            infos = (data.get("rxclassDrugInfoList") or {}).get("rxclassDrugInfo") or []
            atc_code: Optional[str] = None
            preferred_class: Optional[str] = None
            preferred_is_canonical = False
            for info in infos:
                item = info.get("rxclassMinConceptItem") or {}
                class_type = str(item.get("classType") or "").upper()
                class_name = str(item.get("className") or "")
                class_id = str(item.get("classId") or "")
                if class_type == "ATC1-4" and class_id and atc_code is None:
                    atc_code = class_id
                if class_name:
                    mapped, is_canonical = _map_rxclass_name(class_name)
                    if mapped != "unknown":
                        if is_canonical and (not preferred_is_canonical or class_type == "EPC"):
                            preferred_class = mapped
                            preferred_is_canonical = True
                        elif not preferred_is_canonical and preferred_class is None:
                            preferred_class = mapped
            return preferred_class or "unknown", atc_code
        except _NETWORK_ERRORS as exc:
            _LOGGER.debug("RxClass lookup failed for %s: %s", rxcui, exc)
            return "unknown", None
