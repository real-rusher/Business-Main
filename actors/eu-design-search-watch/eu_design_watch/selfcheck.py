"""Checks against the EUIPO sandbox for behaviour the API documentation leaves open.

Runs instead of a normal job when EUIPO_ENVIRONMENT=sandbox and EUIPO_SELF_CHECK=true.
Both are set by the publisher. The report contains counts and field names, no credentials.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from .client import DesignSearchClient
from .errors import ActorError
from .query import by_numbers, quote

SORT = "registrationDate:desc"
CORE = "designNumber,status,statusDate,renewalStatus,verbalElement,productIndications,views"
NO_RECORDS = "*!(records,decisions,appeals)"


async def run_checks(client: DesignSearchClient) -> dict[str, Any]:
    report: dict[str, Any] = {}

    async def check(name: str, action: Callable[[], Awaitable[Any]]) -> None:
        try:
            report[name] = {"ok": True, "result": await action()}
        except ActorError as error:
            report[name] = {"ok": False, "error": str(error)}

    async def count(query: str) -> int:
        page = await client.search_page(query, size=10)
        return int(page["totalElements"])

    sample = await client.search_page("status==REGISTERED_AND_FULLY_PUBLISHED", size=10, sort=SORT)
    if not sample["designs"]:
        return {"sample": {"ok": False, "error": "The sandbox returned no designs"}}
    first = sample["designs"][0]
    number = first["designNumber"]
    report["sample"] = {
        "ok": True,
        "total": sample["totalElements"],
        "searchFields": sorted({key for design in sample["designs"] for key in design}),
    }

    report["sampleDates"] = [design.get("registrationDate") for design in sample["designs"]]

    # The detail record is tried for several designs and in reduced forms.
    detail: dict[str, Any] = {}
    for design in sample["designs"][:4]:
        candidate = design["designNumber"]
        for label, fields in (("full", None), ("noRecords", NO_RECORDS), ("core", CORE)):

            async def fetch(candidate: str = candidate, fields: str | None = fields) -> list[str]:
                nonlocal detail
                found = await client.design(candidate, fields=fields, attempts=1)
                detail = detail or found
                return sorted(found)

            await check(f"detail.{candidate}.{label}", fetch)

    number = detail.get("designNumber", number)
    first = next((d for d in sample["designs"] if d["designNumber"] == number), first)
    report["indicationLanguages"] = [
        group.get("language") for group in detail.get("productIndications") or []
    ]
    # Without a detail record, the class descriptions of the search result are used.
    indications = detail.get("productIndications") or [
        group
        for item in first.get("locarnoClassification") or []
        for group in item.get("description") or []
    ]
    report["terms"] = indications[:5]
    for group in indications[:3]:
        language, term = group.get("language"), group["terms"][0]
        own = f"designNumber=={number} and productIndications=="

        async def exact(own: str = own, term: str = term) -> int:
            return await count(own + quote(term))

        async def upper(own: str = own, term: str = term) -> int:
            return await count(own + quote(term.upper()))

        async def wildcard(own: str = own, term: str = term) -> int:
            return await count(own + quote(f"*{term[1:-1]}*"))

        # Each of these should find exactly the sample design.
        await check(f"term.exact.{language}", exact)
        await check(f"term.upperCase.{language}", upper)
        await check(f"term.quotedWildcard.{language}", wildcard)

    if first.get("locarnoClasses"):
        main_class = first["locarnoClasses"][0][:2]
        subclasses = ",".join(f"{main_class}.{sub:02d}" for sub in (*range(1, 21), 99))
        await check("locarno.mainClass", lambda: count(f"locarnoClasses=in=({subclasses})"))
    if first["applicants"][0].get("name"):
        owner = first["applicants"][0]["name"]
        await check("owner.wildcard", lambda: count(f"applicants.name=={quote(f'*{owner}*')}"))

    numbers = [design["designNumber"] for design in sample["designs"]]
    await check("numbers.in", lambda: count(by_numbers(numbers)))

    async def deep_page() -> int:
        last = min(int(sample["totalPages"]) - 1, 499)
        page = await client.search_page(
            "status==REGISTERED_AND_FULLY_PUBLISHED", page=last, size=10, sort="designNumber:asc"
        )
        return len(page["designs"])

    async def image() -> str:
        content, content_type = await client.thumbnail(number)
        return f"{content_type}, {len(content)} bytes"

    await check("paging.row5000", deep_page)
    await check("thumbnail", image)
    report["rateLimit"] = client.rate_limit
    return report
