"""Remember which designs a watch has already reported."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from typing import Any, Protocol

from .errors import InputError
from .settings import ActorInput

STATE_VERSION = 1
FILTER_FIELDS = {
    "product_terms",
    "exact_terms",
    "locarno_classes",
    "applicant_names",
    "applicant_ids",
    "registered_from",
    "registered_to",
    "statuses",
    "expiring_within_days",
}


class Store(Protocol):
    async def get_value(self, key: str) -> Any: ...
    async def set_value(self, key: str, value: Any) -> None: ...


def state_key(name: str, *, sandbox: bool) -> str:
    folded = name.casefold()
    slug = re.sub(r"[^a-z0-9]+", "-", folded).strip("-")[:40] or "watch"
    digest = hashlib.sha256(folded.encode()).hexdigest()[:10]
    return f"{'sandbox-' if sandbox else ''}{slug}-{digest}"


def filter_fingerprint(params: ActorInput) -> str:
    values = params.model_dump(mode="json", include=FILTER_FIELDS)
    for key, value in values.items():
        if isinstance(value, list):
            values[key] = sorted(str(item).casefold() for item in value)
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


class WatchState:
    def __init__(self, store: Store, key: str, fingerprint: str) -> None:
        self._store = store
        self._key = key
        self._fingerprint = fingerprint
        self._created_at = _now()
        self.designs: dict[str, dict[str, Any]] = {}
        self.is_new = True

    @classmethod
    async def load(cls, store: Store, params: ActorInput, *, sandbox: bool) -> WatchState:
        assert params.watch_name
        state = cls(
            store, state_key(params.watch_name, sandbox=sandbox), filter_fingerprint(params)
        )
        saved = None if params.reset_watch else await store.get_value(state._key)
        if saved is None:
            return state
        if not isinstance(saved, dict) or saved.get("version") != STATE_VERSION:
            raise InputError(
                f'The saved state of watch "{params.watch_name}" is not readable. '
                'Turn on "Reset watch" once to start over'
            )
        if saved.get("filters") != state._fingerprint:
            raise InputError(
                f'The filters of watch "{params.watch_name}" have changed since its first run. '
                'Use a new watch name, or turn on "Reset watch" once to start over'
            )
        state.designs = saved["designs"]
        state._created_at = saved["createdAt"]
        state.is_new = False
        return state

    async def save(self) -> None:
        await self._store.set_value(
            self._key,
            {
                "version": STATE_VERSION,
                "filters": self._fingerprint,
                "createdAt": self._created_at,
                "updatedAt": _now(),
                "designs": self.designs,
            },
        )


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")
