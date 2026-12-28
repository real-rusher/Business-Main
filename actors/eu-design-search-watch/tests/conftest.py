from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from apify import Configuration
from apify._actor import _ActorType
from crawlee import service_locator

from eu_design_watch import client, delivery, runner
from eu_design_watch import main as entry

from .fake_euipo import FakeEuipo


@dataclass
class Result:
    rows: list[dict[str, Any]]
    summary: dict[str, Any] | None
    charges: dict[str, int]
    exit_code: int
    message: str


RunActor = Callable[..., Awaitable[Result]]


@pytest.fixture
def run_actor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> RunActor:
    """Run the whole Actor against the fake register, with test-mode billing on local storage."""
    monkeypatch.setenv("EUIPO_CLIENT_ID", "test-id")
    monkeypatch.setenv("EUIPO_CLIENT_SECRET", "test-secret")
    monkeypatch.setenv("ACTOR_TEST_PAY_PER_EVENT", "true")
    monkeypatch.setenv("APIFY_LOCAL_STORAGE_DIR", str(tmp_path))
    monkeypatch.setenv("CRAWLEE_STORAGE_DIR", str(tmp_path))

    async def no_wait(_: float) -> None:
        return None

    init = client.DesignSearchClient.__init__

    def fast_init(self: Any, *args: Any, **kwargs: Any) -> None:
        init(self, *args, **kwargs | {"min_interval": 0.0, "sleep": no_wait})

    monkeypatch.setattr(client.DesignSearchClient, "__init__", fast_init)

    async def run(
        fake: FakeEuipo, budget: float | None = None, keep_run: bool = False, **values: Any
    ) -> Result:
        if budget is None:
            monkeypatch.delenv("ACTOR_MAX_TOTAL_CHARGE_USD", raising=False)
        else:
            monkeypatch.setenv("ACTOR_MAX_TOTAL_CHARGE_USD", str(budget))
        default = tmp_path / "key_value_stores" / "default"
        if not keep_run:
            for folder in (default, tmp_path / "datasets" / "default"):
                for file in folder.glob("*"):
                    file.unlink()
        default.mkdir(parents=True, exist_ok=True)
        (default / "INPUT.json").write_text(json.dumps(values))

        service_locator.storage_instance_manager.clear_cache()
        service_locator._configuration = None
        service_locator._event_manager = None
        service_locator._storage_client = None
        actor = _ActorType(configuration=Configuration(), exit_process=False)
        messages: list[str] = []
        charges: dict[str, int] = {}

        async def status(text: str, **_: Any) -> None:
            messages.append(text)

        monkeypatch.setattr(actor, "set_status_message", status)
        for module in (delivery, runner, entry):
            monkeypatch.setattr(module, "Actor", actor)
        real_exit = actor.fail

        async def fail(**kwargs: Any) -> None:
            messages.append(kwargs["status_message"])
            await real_exit(**kwargs)

        monkeypatch.setattr(actor, "fail", fail)

        await entry.main(transport=fake.transport)

        for event in (delivery.EVENT_DESIGN, delivery.EVENT_CHANGE, delivery.EVENT_THUMBNAIL):
            charges[event] = actor._charging_manager_implementation._charged_event_counts.get(
                event, 0
            )
        rows = [
            json.loads(file.read_text())
            for file in sorted((tmp_path / "datasets" / "default").glob("0*.json"))
        ]
        summary = default / "SUMMARY.json"
        if not summary.exists():
            summary = default / "SUMMARY"
        return Result(
            rows,
            json.loads(summary.read_text()) if summary.exists() else None,
            {k: v for k, v in charges.items() if v},
            actor.exit_code,
            messages[-1] if messages else "",
        )

    return run
