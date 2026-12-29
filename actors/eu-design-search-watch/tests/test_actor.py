"""End-to-end runs of all modes against the fake register."""

from __future__ import annotations

import httpx

from .conftest import RunActor
from .fake_euipo import FakeEuipo, design, product


def lamps(count: int) -> list[dict]:
    return [design(n, registrationDate=f"2024-02-{n:02d}") for n in range(1, count + 1)]


async def test_search_returns_newest_first(run_actor: RunActor) -> None:
    fake = FakeEuipo([*lamps(15), design(90, **product("Chairs", "06.01"))])
    result = await run_actor(fake, productTerms=["table lamp"], maxResults=12)
    assert result.exit_code == 0
    assert len(result.rows) == 12
    assert result.rows[0]["registrationDate"] == "2024-02-15"
    assert result.rows[0]["productTerms"] == ["Table lamps"]
    assert result.rows[0]["matchedTerms"] == ["table lamp"]
    assert result.charges == {"design-result": 12}
    assert result.summary["queries"] == [
        {"term": "table lamp", "totalMatches": 15, "found": 12, "hasMore": True}
    ]


async def test_paging_reads_all_pages(run_actor: RunActor) -> None:
    fake = FakeEuipo([design(n) for n in range(1, 251)])
    result = await run_actor(fake, locarnoClasses=["26"], maxResults=1000)
    assert len({row["designNumber"] for row in result.rows}) == 250
    assert len(fake.queries) == 3


async def test_no_private_data_in_output(run_actor: RunActor) -> None:
    result = await run_actor(FakeEuipo(lamps(1)), productTerms=["lamp"], includeDetails=True)
    assert "Private Person" not in str(result.rows)
    assert result.rows[0]["viewCount"] == 2
    assert result.rows[0]["renewalStatus"] == "RENEWAL_PERIOD_TO_START"


async def test_search_merges_terms(run_actor: RunActor) -> None:
    result = await run_actor(FakeEuipo(lamps(2)), productTerms=["lamp", "table"])
    assert len(result.rows) == 2
    assert result.rows[0]["matchedTerms"] == ["lamp", "table"]


async def test_batch_groups_by_term_and_charges_once(run_actor: RunActor) -> None:
    fake = FakeEuipo([*lamps(3), design(90, **product("Chairs", "06.01"))])
    result = await run_actor(
        fake, mode="batch", productTerms=["lamp", "table", "chair", "unicorn"], maxResultsPerTerm=2
    )
    assert [row["matchedTerms"] for row in result.rows] == [
        ["lamp"],
        ["lamp"],
        ["table"],
        ["table"],
        ["chair"],
    ]
    assert result.charges == {"design-result": 3}
    assert [q["totalMatches"] for q in result.summary["queries"]] == [3, 3, 1, 0]


async def test_images_are_stored_and_charged(run_actor: RunActor) -> None:
    result = await run_actor(FakeEuipo(lamps(2)), productTerms=["lamp"], includeImages=True)
    assert all(row["thumbnailUrl"] for row in result.rows)
    assert result.charges == {"design-result": 2, "thumbnail": 2}


async def test_spending_limit_stops_run(run_actor: RunActor) -> None:
    # Local test mode prices the result event and Apify's dataset item event at 1 USD each.
    result = await run_actor(FakeEuipo(lamps(9)), budget=8, productTerms=["lamp"])
    assert result.exit_code == 0
    assert len(result.rows) == 4
    assert result.charges == {"design-result": 4}
    assert result.summary["stoppedBySpendingLimit"] is True
    assert "spending limit" in result.message


async def test_restarted_run_does_not_repeat(run_actor: RunActor) -> None:
    fake = FakeEuipo(lamps(5))
    partial = await run_actor(fake, budget=4, productTerms=["lamp"])
    assert len(partial.rows) == 2
    result = await run_actor(fake, keep_run=True, productTerms=["lamp"])
    numbers = [row["designNumber"] for row in result.rows]
    assert len(numbers) == len(set(numbers)) == 5
    # The local charging log adds up both runs.
    assert result.charges == {"design-result": 5}


async def test_portfolio(run_actor: RunActor) -> None:
    fake = FakeEuipo(
        [
            design(1, expiryDate="2090-01-01"),
            design(2, expiryDate="2080-01-01"),
            design(3, expiryDate="2010-01-01", status="EXPIRED"),
            design(4, applicants=[{"office": "EM", "identifier": "7", "name": "Other"}]),
        ]
    )
    current = await run_actor(fake, mode="portfolio", applicantNames=["example lighting"])
    assert [row["expiryDate"] for row in current.rows] == ["2080-01-01", "2090-01-01"]
    assert current.rows[0]["renewalStatus"]
    everything = await run_actor(fake, mode="portfolio", applicantIds=["1001"], includeExpired=True)
    assert len(everything.rows) == 3
    assert everything.rows[0]["daysUntilExpiry"] < 0
    assert everything.summary["statusCounts"]["EXPIRED"] == 1


async def test_watch_lifecycle(run_actor: RunActor) -> None:
    fake = FakeEuipo(lamps(3))
    watch = {
        "mode": "watch",
        "watchName": "Lamps DE",
        "productTerms": ["lamp"],
        "statuses": ["REGISTERED_AND_FULLY_PUBLISHED"],
    }
    first = await run_actor(fake, **watch)
    assert first.rows == [] and first.charges == {}
    assert first.summary["watch"]["tracked"] == 3
    assert "starting point" in first.message

    quiet = await run_actor(fake, **watch)
    assert quiet.rows == [] and quiet.charges == {}

    fake.designs.append(design(50, registrationDate="2024-05-01"))
    fake.designs[0] = fake.designs[0] | {"expiryDate": "2034-01-10"}
    # This one drops out of the status filter and must still be reported.
    fake.designs[1] = fake.designs[1] | {"status": "SURRENDERED"}
    third = await run_actor(fake, **watch, includeDetails=True)
    changes = {row["designNumber"][:9]: row for row in third.rows}
    assert changes["000000050"]["changeType"] == "new"
    assert changes["000000001"]["changedFields"] == ["expiryDate"]
    assert changes["000000001"]["previousValues"] == {"expiryDate": "2029-01-10"}
    assert changes["000000002"]["changedFields"] == ["status"]
    assert third.charges == {"watch-change": 3}
    assert third.message == "1 new and 2 changed designs"

    again = await run_actor(fake, **watch)
    assert again.rows == []


async def test_watch_reports_undelivered_designs_next_time(run_actor: RunActor) -> None:
    fake = FakeEuipo(lamps(1))
    watch = {"mode": "watch", "watchName": "w", "productTerms": ["lamp"]}
    await run_actor(fake, **watch)
    fake.designs += [design(n) for n in range(20, 25)]
    second = await run_actor(fake, **watch, budget=4)
    assert len(second.rows) == 2 and second.summary["watch"]["leftForNextRun"] == 3
    third = await run_actor(fake, **watch)
    assert len(third.rows) == 3
    assert not {r["designNumber"] for r in second.rows} & {r["designNumber"] for r in third.rows}


async def test_watch_ignores_order_and_missing_answers(run_actor: RunActor) -> None:
    people = [
        {"office": "EM", "identifier": "1", "name": "A"},
        {"office": "EM", "identifier": "2", "name": "B"},
    ]
    fake = FakeEuipo([design(1, applicants=people), design(2)])
    watch = {"mode": "watch", "watchName": "w", "locarnoClasses": ["26-05"]}
    await run_actor(fake, **watch)
    fake.designs = [design(1, applicants=people[::-1])]
    result = await run_actor(fake, **watch)
    assert result.rows == []
    assert result.summary["watch"]["tracked"] == 2


async def test_watch_filters_must_stay_the_same(run_actor: RunActor) -> None:
    fake = FakeEuipo(lamps(2))
    base = {"mode": "watch", "watchName": "w"}
    await run_actor(fake, **base, productTerms=["lamp"])
    changed = await run_actor(fake, **base, productTerms=["table"])
    assert changed.exit_code != 0 and "Reset watch" in changed.message
    reset = await run_actor(fake, **base, productTerms=["table"], resetWatch=True)
    assert reset.exit_code == 0


async def test_watch_can_report_existing(run_actor: RunActor) -> None:
    result = await run_actor(
        FakeEuipo(lamps(2)),
        mode="watch",
        watchName="w",
        productTerms=["lamp"],
        reportExisting=True,
    )
    assert [row["changeType"] for row in result.rows] == ["new", "new"]


async def test_too_broad_watch_fails_early(run_actor: RunActor, monkeypatch) -> None:
    monkeypatch.setattr("eu_design_watch.runner.WATCH_SCAN_LIMIT", 10)
    fake = FakeEuipo([design(n) for n in range(1, 30)])
    result = await run_actor(fake, mode="watch", watchName="w", locarnoClasses=["26"])
    assert result.exit_code != 0 and "narrow" in result.message
    assert len(fake.queries) == 1


async def test_failures_have_clear_messages(run_actor: RunActor, monkeypatch) -> None:
    empty = await run_actor(FakeEuipo([]))
    assert empty.exit_code != 0 and "at least one filter" in empty.message

    blocked = FakeEuipo([])
    blocked.failures = [httpx.Response(302, headers={"location": "https://euipo.europa.eu/error"})]
    result = await run_actor(blocked, productTerms=["lamp"])
    assert result.exit_code != 0 and "server address" in result.message

    monkeypatch.delenv("EUIPO_CLIENT_SECRET")
    missing = await run_actor(FakeEuipo([]), productTerms=["lamp"])
    assert "not configured" in missing.message


async def test_faulty_detail_record_does_not_stop_the_run(run_actor: RunActor) -> None:
    fake = FakeEuipo(lamps(2))
    fake.broken_details = {"000000002-0001"}
    result = await run_actor(fake, productTerms=["lamp"], includeDetails=True)
    assert result.exit_code == 0
    assert [row["viewCount"] for row in result.rows] == [None, 2]


async def test_missing_translation_falls_back_to_english(run_actor: RunActor) -> None:
    fake = FakeEuipo([*lamps(1), design(90, **product("Lamp glasses", "26.07"))])
    result = await run_actor(fake, productTerms=["lamp"], language="de")
    terms = {row["designNumber"]: row["productTerms"] for row in result.rows}
    assert terms == {"000000001-0001": ["Tischleuchten"], "000000090-0001": ["Lamp glasses"]}
