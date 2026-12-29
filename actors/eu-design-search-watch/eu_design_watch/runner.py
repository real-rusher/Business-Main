"""Run one search, batch, watch or portfolio job."""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from datetime import UTC, date, datetime
from typing import Any

from apify import Actor

from .client import MAX_PAGE_SIZE, DesignSearchClient
from .delivery import (
    EVENT_CHANGE,
    EVENT_DESIGN,
    EVENT_THUMBNAIL,
    Item,
    Progress,
    affordable,
    charge_thumbnails,
    push,
)
from .errors import InputError, QuotaError, RegisterError
from .query import build_query, by_numbers
from .records import compare, product_terms, snapshot, to_row
from .settings import ActorInput, Environment, Language, Mode
from .watch import WatchState

logger = logging.getLogger(f"apify.{__name__}")

CHUNK_SIZE = 25
WATCH_SCAN_LIMIT = 5_000
WATCH_STORE = "eu-design-watch-state"
SORT_NEWEST = "registrationDate:desc"
SORT_EXPIRY = "expiryDate:asc"
SORT_NUMBER = "designNumber:asc"
NOTICE = (
    "Independent tool, not affiliated with or endorsed by EUIPO. Results cover registered EU "
    "designs only, are not legal advice and do not show that a design is free to use."
)


class Runner:
    def __init__(
        self,
        params: ActorInput,
        environment: Environment,
        client: DesignSearchClient,
        *,
        today: date | None = None,
    ) -> None:
        self.params = params
        self.environment = environment
        self.client = client
        self.today = today or datetime.now(UTC).date()
        self.delivered = 0
        self.stopped_by_budget = False
        self.queries: list[dict[str, Any]] = []
        self.extra: dict[str, Any] = {}
        self._status_counts: Counter[str] = Counter()

    async def run(self) -> dict[str, Any]:
        if self.params.mode is Mode.WATCH:
            await self._run_watch()
        else:
            await self._run_search()
        return self.summary()

    def summary(self) -> dict[str, Any]:
        return {
            "mode": self.params.mode.value,
            "delivered": self.delivered,
            "stoppedBySpendingLimit": self.stopped_by_budget,
            "queries": self.queries,
            "statusCounts": dict(self._status_counts),
            **self.extra,
            "environment": self.environment.name,
            "finishedAt": datetime.now(UTC).isoformat(timespec="seconds"),
            "notice": NOTICE,
        }

    # Search, batch and portfolio

    async def _run_search(self) -> None:
        progress = await Progress.load()
        items = await self._collect()
        pending = [item for item in items if item.key not in progress.keys]
        for start in range(0, len(pending), CHUNK_SIZE):
            sent = await self._deliver(pending[start : start + CHUNK_SIZE], EVENT_DESIGN)
            await progress.add(item.key for item in sent)
            if self.stopped_by_budget:
                return

    async def _collect(self) -> list[Item]:
        """Run one query per product term and merge repeated designs."""
        params = self.params
        batch = params.mode is Mode.BATCH
        limit = params.max_results_per_term if batch else params.max_results
        sort = SORT_EXPIRY if params.mode is Mode.PORTFOLIO else SORT_NEWEST
        first: dict[str, Item] = {}
        items: list[Item] = []
        terms: list[str | None] = [*params.product_terms] or [None]
        for term in terms:
            total = found = 0
            seen: set[str] = set()
            query = build_query(params, term=term, today=self.today)
            async for matches, designs in self.client.search(query, limit=limit, sort=sort):
                total = matches
                for design in designs:
                    number = design["designNumber"]
                    if number in seen:
                        continue
                    seen.add(number)
                    found += 1
                    known = first.get(number)
                    if known is None:
                        first[number] = Item(design, [term] if term else [])
                        items.append(first[number])
                    elif batch and term:
                        items.append(Item(design, [term], free=True))
                    elif term:
                        known.terms.append(term)
            self.queries.append(
                {"term": term, "totalMatches": total, "found": found, "hasMore": total > found}
            )
            logger.info("%s: %d matches in the register", term or "All filters", total)
        if batch:
            return items
        if len(params.product_terms) > 1:
            key = "expiryDate" if params.mode is Mode.PORTFOLIO else "registrationDate"
            items.sort(
                key=lambda item: item.design.get(key) or "", reverse=key == "registrationDate"
            )
        return items[:limit]

    # Watch

    async def _run_watch(self) -> None:
        params = self.params
        store = await Actor.open_key_value_store(name=WATCH_STORE)
        state = await WatchState.load(store, params, sandbox=self.environment.is_sandbox)
        matches = await self._scan()

        if state.is_new and not params.report_existing:
            state.designs = {number: snapshot(item.design) for number, item in matches.items()}
            await state.save()
            self.extra["watch"] = self._watch_info(state, new=0, changed=0, pending=0, first=True)
            return

        first = state.is_new
        candidates: list[Item] = []
        for number, item in matches.items():
            old = state.designs.get(number)
            item.change = {"type": "new"} if old is None else compare(old, snapshot(item.design))
            if item.change:
                candidates.append(item)
        for item in await self._left_filter(state, matches):
            item.change = compare(state.designs[item.number], snapshot(item.design))
            if item.change:
                candidates.append(item)

        candidates.sort(key=lambda item: item.design.get("registrationDate") or "", reverse=True)
        selected = candidates[: params.max_results]
        sent: list[Item] = []
        for start in range(0, len(selected), CHUNK_SIZE):
            # Taken before details are merged in, so that both runs compare the same source.
            chunk = selected[start : start + CHUNK_SIZE]
            snapshots = {item.number: snapshot(item.design) for item in chunk}
            chunk = await self._deliver(chunk, EVENT_CHANGE)
            # Only delivered designs count as seen. The rest is reported by the next run.
            for item in chunk:
                state.designs[item.number] = snapshots[item.number]
            await state.save()
            sent += chunk
            if self.stopped_by_budget:
                break
        if not selected:
            await state.save()
        kinds = Counter(item.change["type"] for item in sent if item.change)
        self.extra["watch"] = self._watch_info(
            state,
            new=kinds["new"],
            changed=kinds["changed"],
            pending=len(candidates) - len(sent),
            first=first,
        )

    def _watch_info(
        self, state: WatchState, *, new: int, changed: int, pending: int, first: bool
    ) -> dict[str, Any]:
        return {
            "name": self.params.watch_name,
            "firstRun": first,
            "tracked": len(state.designs),
            "new": new,
            "changed": changed,
            "leftForNextRun": pending,
        }

    async def _scan(self) -> dict[str, Item]:
        """Read every current match. A watch over a partial list would miss changes."""
        matches: dict[str, Item] = {}
        terms: list[str | None] = [*self.params.product_terms] or [None]
        for term in terms:
            query = build_query(self.params, term=term, today=self.today)
            total = 0
            async for total, designs in self.client.search(
                query, limit=WATCH_SCAN_LIMIT + 1, sort=SORT_NUMBER
            ):
                if total > WATCH_SCAN_LIMIT:
                    raise _too_broad(total)
                for design in designs:
                    item = matches.setdefault(design["designNumber"], Item(design))
                    if term and term not in item.terms:
                        item.terms.append(term)
            self.queries.append(
                {"term": term, "totalMatches": total, "found": total, "hasMore": False}
            )
            if len(matches) > WATCH_SCAN_LIMIT:
                raise _too_broad(len(matches))
        return matches

    async def _left_filter(self, state: WatchState, matches: dict[str, Item]) -> list[Item]:
        """Look up known designs that no longer match, for example after a status change."""
        missing = sorted(set(state.designs) - set(matches))
        items: list[Item] = []
        for start in range(0, len(missing), MAX_PAGE_SIZE):
            query = by_numbers(missing[start : start + MAX_PAGE_SIZE])
            payload = await self.client.search_page(query, sort=SORT_NUMBER)
            items += [Item(design) for design in payload["designs"]]
        return [item for item in items if item.number in state.designs]

    # Shared

    async def _deliver(self, items: list[Item], event: str) -> list[Item]:
        """Complete, store and charge one chunk. Returns the delivered items."""
        limit = affordable(event)
        if limit == 0:
            self.stopped_by_budget = True
            return []
        rows = await asyncio.gather(*(self._complete(item) for item in items))
        await self._add_english_terms(rows)
        entries = list(zip(items, rows, strict=True))
        if self.params.include_images:
            await self._add_images(entries if limit is None else entries[:limit])
        count = await push(entries, event)
        images = sum(1 for _, row in entries[:count] if row["thumbnailUrl"])
        await charge_thumbnails(images)
        self.delivered += count
        self._status_counts.update(row["status"] or "UNKNOWN" for _, row in entries[:count])
        self.stopped_by_budget = count < len(entries)
        await Actor.set_status_message(f"{self.delivered} designs delivered so far")
        return items[:count]

    async def _complete(self, item: Item) -> dict[str, Any]:
        design = item.design
        if self.params.needs_details and not item.free:
            try:
                item.design = design = {**design, **await self.client.design(item.number)}
            except QuotaError:
                raise
            except RegisterError:
                # One faulty record in the register must not cost the user the whole run.
                logger.warning("No detail record for %s, using the search result", item.number)
        return to_row(
            design,
            language=self.params.language,
            today=self.today,
            matched_terms=item.terms,
            change=item.change,
        )

    async def _add_english_terms(self, rows: list[dict[str, Any]]) -> None:
        """EUIPO sends no product names at all when a design has none in the asked language."""
        missing = {row["designNumber"]: row for row in rows if not row["productTerms"]}
        if not missing or self.params.language is Language.EN:
            return
        query = by_numbers(list(missing))
        payload = await self.client.search_page(query, language=Language.EN)
        for design in payload["designs"]:
            if row := missing.get(design["designNumber"]):
                row["productTerms"] = product_terms(design, Language.EN)

    async def _add_images(self, entries: list[tuple[Item, dict[str, Any]]]) -> None:
        budget = affordable(EVENT_THUMBNAIL)
        wanted = [entry for entry in entries if not entry[0].free]
        if budget is not None:
            wanted = wanted[:budget]
        urls = await asyncio.gather(*(self._store_image(item.number) for item, _ in wanted))
        for (_, row), url in zip(wanted, urls, strict=True):
            row["thumbnailUrl"] = url

    async def _store_image(self, number: str) -> str | None:
        try:
            content, content_type = await self.client.thumbnail(number)
        except QuotaError:
            raise
        except RegisterError as error:
            logger.info("No preview image for %s: %s", number, error)
            return None
        store = await Actor.open_key_value_store()
        key = f"thumbnail-{number}"
        await store.set_value(key, content, content_type=content_type)
        return await store.get_public_url(key)


def _too_broad(total: int) -> InputError:
    return InputError(
        f"This watch matches {total:,} designs, the maximum is {WATCH_SCAN_LIMIT:,}. "
        "Add a Locarno class, an owner or a registration date to narrow it down"
    )
