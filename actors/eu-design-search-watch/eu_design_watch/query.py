"""Build RSQL filter expressions for the EUIPO Design Search API."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, timedelta

from .errors import InputError
from .settings import ActorInput, Mode

MAX_QUERY_LENGTH = 5_000


def quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _pattern(value: str, *, contains: bool) -> str:
    """Wrap a value in wildcards unless the user already placed some."""
    return quote(f"*{value}*" if contains and "*" not in value else value)


def _any(parts: Iterable[str]) -> str:
    items = list(parts)
    return items[0] if len(items) == 1 else "(" + " or ".join(items) + ")"


def _locarno(values: Iterable[str]) -> str:
    """Match subclasses. The API only accepts the form 06.01, so 06 is spelled out.

    No class has more than 20 numbered subclasses, and 99 is always "miscellaneous".
    """
    wanted: list[str] = []
    for value in values:
        if "." in value:
            wanted.append(value)
        else:
            wanted += [f"{value}.{sub:02d}" for sub in (*range(1, 21), 99)]
    unique = list(dict.fromkeys(wanted))
    if len(unique) == 1:
        return f"locarnoClasses=={unique[0]}"
    return f"locarnoClasses=in=({','.join(unique)})"


def build_query(params: ActorInput, *, term: str | None, today: date) -> str:
    """Return the filter for one product term, or for the other filters alone."""
    parts: list[str] = []
    if term:
        parts.append(f"productIndications=={_pattern(term, contains=not params.exact_terms)}")
    if params.locarno_classes:
        parts.append(_locarno(params.locarno_classes))
    owners = [f"applicants.name=={_pattern(n, contains=True)}" for n in params.applicant_names]
    owners += [f"applicants.identifier=={quote(value)}" for value in params.applicant_ids]
    if owners:
        parts.append(_any(owners))
    if params.registered_from:
        parts.append(f"registrationDate>={params.registered_from.isoformat()}")
    if params.registered_to:
        parts.append(f"registrationDate<={params.registered_to.isoformat()}")
    if params.statuses:
        parts.append(f"status=in=({','.join(params.statuses)})")

    only_current = params.mode is Mode.PORTFOLIO and not params.include_expired
    if params.expiring_within_days or only_current:
        parts.append(f"expiryDate>={today.isoformat()}")
    if params.expiring_within_days:
        until = today + timedelta(days=params.expiring_within_days)
        parts.append(f"expiryDate<={until.isoformat()}")

    query = " and ".join(parts)
    if len(query) > MAX_QUERY_LENGTH:
        raise InputError("Too many filters at once. Shorten the owner or class list")
    return query


def by_numbers(numbers: Iterable[str]) -> str:
    return f"designNumber=in=({','.join(numbers)})"
