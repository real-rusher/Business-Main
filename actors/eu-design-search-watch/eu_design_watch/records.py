"""Turn EUIPO design records into flat, stable output rows."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, date, datetime
from typing import Any

from .settings import Language

DETAILS_URL = "https://euipo.europa.eu/eSearch/#details/designs/{number}"

# Fields compared between two runs of the same watch.
TRACKED_FIELDS = (
    "status",
    "registrationDate",
    "expiryDate",
    "applicantNames",
    "representativeNames",
    "locarnoClasses",
)


def _names(people: Any) -> list[str]:
    return [p["name"].strip() for p in people or [] if isinstance(p, dict) and p.get("name")]


def _terms(groups: Any, language: Language) -> list[str]:
    """Pick the terms in the wanted language, else English, else the first language."""
    by_language: dict[str, list[str]] = {}
    for group in groups or []:
        terms = by_language.setdefault(group.get("language", ""), [])
        terms += [t for t in group.get("terms") or [] if t]
    for key in (language.value, "en", *by_language):
        if by_language.get(key):
            return by_language[key]
    return []


def _product_terms(design: dict[str, Any], language: Language) -> list[str]:
    terms = _terms(design.get("productIndications"), language)
    if not terms:
        for item in design.get("locarnoClassification") or []:
            terms += _terms(item.get("description"), language)
    return list(dict.fromkeys(terms))


def _locarno(design: dict[str, Any]) -> list[str]:
    classes = design.get("locarnoClasses")
    if not classes:
        classes = [i.get("classNumber") for i in design.get("locarnoClassification") or []]
    return sorted({value for value in classes if value})


def _days_until(value: str | None, today: date) -> int | None:
    try:
        return (date.fromisoformat(value) - today).days if value else None
    except ValueError:
        return None


def to_row(
    design: dict[str, Any],
    *,
    language: Language,
    today: date,
    matched_terms: Iterable[str] = (),
    change: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build an output row. Designers and contact data are left out on purpose."""
    number = design["designNumber"]
    expiry = design.get("expiryDate")
    views = design.get("views")
    applicants = [p for p in design.get("applicants") or [] if isinstance(p, dict)]
    change = change or {}
    return {
        "designNumber": number,
        "productTerms": _product_terms(design, language),
        "locarnoClasses": _locarno(design),
        "verbalElement": design.get("verbalElement"),
        "applicantNames": _names(applicants),
        "applicantIds": [str(p["identifier"]) for p in applicants if p.get("identifier")],
        "representativeNames": _names(design.get("representatives")),
        "status": design.get("status"),
        "statusDate": design.get("statusDate"),
        "applicationDate": design.get("applicationDate"),
        "registrationDate": design.get("registrationDate"),
        "expiryDate": expiry,
        "daysUntilExpiry": _days_until(expiry, today),
        "renewalStatus": design.get("renewalStatus"),
        "representationType": design.get("designRepresentationMeans"),
        "viewCount": len(views) if views is not None else None,
        "thumbnailUrl": None,
        "officialUrl": DETAILS_URL.format(number=number),
        "matchedTerms": list(matched_terms),
        "changeType": change.get("type"),
        "changedFields": change.get("fields", []),
        "previousValues": change.get("previous"),
        "retrievedAt": datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
    }


def snapshot(design: dict[str, Any]) -> dict[str, Any]:
    """Return only the values that decide whether a design has changed."""
    return {
        "status": design.get("status"),
        "registrationDate": design.get("registrationDate"),
        "expiryDate": design.get("expiryDate"),
        "applicantNames": sorted(_names(design.get("applicants"))),
        "representativeNames": sorted(_names(design.get("representatives"))),
        "locarnoClasses": _locarno(design),
    }


def compare(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any] | None:
    fields = [name for name in TRACKED_FIELDS if old.get(name) != new.get(name)]
    if not fields:
        return None
    return {"type": "changed", "fields": fields, "previous": {n: old.get(n) for n in fields}}
