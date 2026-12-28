"""Write result rows, charge for them and stop at the user's spending limit."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from itertools import groupby
from typing import Any

from apify import Actor

logger = logging.getLogger(f"apify.{__name__}")

EVENT_DESIGN = "design-result"
EVENT_CHANGE = "watch-change"
EVENT_THUMBNAIL = "thumbnail"
PROGRESS_KEY = "PROGRESS"


@dataclass
class Item:
    """One design to deliver. Free items repeat a design that was already charged."""

    design: dict[str, Any]
    terms: list[str] = field(default_factory=list)
    change: dict[str, Any] | None = None
    free: bool = False

    @property
    def number(self) -> str:
        return str(self.design["designNumber"])

    @property
    def key(self) -> str:
        return f"{self.number}|{self.terms[0]}" if self.free else self.number


def affordable(event: str) -> int | None:
    """Return how many more events fit the spending limit. None means no limit."""
    return Actor.get_charging_manager().calculate_max_event_charge_count_within_limit(event)


async def push(entries: list[tuple[Item, dict[str, Any]]], event: str) -> int:
    """Store the rows in order and return how many were delivered."""
    delivered = 0
    for free, group in groupby(entries, key=lambda entry: entry[0].free):
        rows = [row for _, row in group]
        if free:
            await Actor.push_data(rows)
            delivered += len(rows)
            continue
        # The same calculation the SDK uses, so that the count below is what was really stored.
        limit = Actor.get_charging_manager().compute_push_data_limit(
            items_count=len(rows), event_name=event, is_default_dataset=True
        )
        allowed = rows[:limit]
        if allowed:
            await Actor.push_data(allowed, charged_event_name=event)
            delivered += len(allowed)
        if len(allowed) < len(rows):
            break
    return delivered


async def charge_thumbnails(count: int) -> None:
    if count:
        await Actor.charge(EVENT_THUMBNAIL, count=count)


class Progress:
    """Keys delivered in this run, so that a restarted run does not repeat or re-charge them."""

    def __init__(self, keys: Iterable[str] = ()) -> None:
        self.keys = set(keys)

    @classmethod
    async def load(cls) -> Progress:
        return cls(await Actor.get_value(PROGRESS_KEY) or [])

    async def add(self, keys: Iterable[str]) -> None:
        self.keys.update(keys)
        await Actor.set_value(PROGRESS_KEY, sorted(self.keys))
