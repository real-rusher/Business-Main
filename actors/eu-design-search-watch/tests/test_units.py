"""Input rules, query building and the behaviour of the API client."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import httpx
import pytest

from eu_design_watch.client import DesignSearchClient
from eu_design_watch.errors import ConfigurationError, InputError, QuotaError, RegisterError
from eu_design_watch.query import build_query
from eu_design_watch.records import to_row
from eu_design_watch.selfcheck import run_checks
from eu_design_watch.settings import (
    MAX_RESULTS,
    ActorInput,
    Language,
    Status,
    load_environment,
    parse_input,
)

from .fake_euipo import CONTRACT, FakeEuipo, Rsql, design

TODAY = date(2026, 12, 28)
ENV = {"EUIPO_CLIENT_ID": "test-id", "EUIPO_CLIENT_SECRET": "test-secret"}
ACTOR = Path(__file__).parent.parent / ".actor"


def query(term: str | None = None, **values) -> str:
    return build_query(parse_input(values), term=term, today=TODAY)


def test_query_combines_filters() -> None:
    text = query(
        "lamp",
        productTerms=["lamp"],
        locarnoClasses=["26-5", "6.1"],
        applicantNames=["Example"],
        applicantIds=["1001"],
        registeredFrom="2024-01-01",
        statuses=["REGISTERED", "EXPIRED"],
        expiringWithinDays=30,
    )
    assert text == (
        'productIndications=="*lamp*" and '
        "locarnoClasses=in=(26.05,06.01) and "
        '(applicants.name=="*Example*" or applicants.identifier=="1001") and '
        "registrationDate>=2024-01-01 and status=in=(REGISTERED,EXPIRED) and "
        "expiryDate>=2026-12-28 and expiryDate<=2027-01-27"
    )
    Rsql(text).matches(design(1))


@pytest.mark.parametrize("name", ['A "B" C', "back\\slash", "x) or status==EXPIRED", "O'Neil; Co"])
def test_special_characters_cannot_change_the_query(name: str) -> None:
    text = query(applicantNames=[name])
    owner = [{"office": "EM", "identifier": "9", "name": name}]
    assert Rsql(text).matches(design(1, applicants=owner))
    assert not Rsql(text).matches(design(2, status="EXPIRED"))


def test_main_class_covers_its_subclasses() -> None:
    text = query(locarnoClasses=["26"])
    assert text.startswith("locarnoClasses=in=(26.01,") and text.endswith(",26.20,26.99)")
    assert Rsql(text).matches(design(1))
    assert not Rsql(text).matches(design(1, locarnoClasses=["06.01"]))
    assert len(query(locarnoClasses=[f"{n:02d}" for n in range(1, 33)])) < 5000


def test_exact_terms_and_own_wildcards() -> None:
    assert query("Lamps", productTerms=["Lamps"], exactTerms=True) == 'productIndications=="Lamps"'
    assert query("lamp*", productTerms=["lamp*"]) == 'productIndications=="lamp*"'


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({}, "at least one filter"),
        ({"mode": "batch", "locarnoClasses": ["06"]}, "product term"),
        ({"mode": "portfolio", "productTerms": ["lamp"]}, "owner"),
        ({"mode": "watch", "productTerms": ["lamp"]}, "Watch name"),
        ({"locarnoClasses": ["chairs"]}, "not a Locarno class"),
        ({"productTerms": ["*"]}, "too short"),
        ({"registeredFrom": "2025-01-01", "registeredTo": "2024-01-01"}, "later"),
    ],
)
def test_bad_input_is_explained(values: dict, message: str) -> None:
    with pytest.raises(InputError, match=message):
        parse_input(values)


def test_input_is_cleaned() -> None:
    params = parse_input(
        {"productTerms": [" table  lamp ", "Table lamp", ""], "maxResults": None, "watchName": " "}
    )
    assert params.product_terms == ["table lamp"]
    assert params.max_results == 100
    assert params.watch_name is None


def test_input_schema_matches_code() -> None:
    schema = json.loads((ACTOR / "input_schema.json").read_text())["properties"]
    fields = {f.alias: f for f in ActorInput.model_fields.values()}
    assert set(schema) == set(fields)
    for name, prop in schema.items():
        if "default" in prop:
            code_default = fields[name].get_default(call_default_factory=True)
            assert prop["default"] == code_default, name
    assert schema["statuses"]["items"]["enum"] == [s.value for s in Status]
    assert schema["language"]["enum"] == [lang.value for lang in Language]
    assert schema["maxResults"]["maximum"] == MAX_RESULTS


def test_enums_match_contract() -> None:
    schemas = CONTRACT["components"]["schemas"]
    assert [s.value for s in Status] == schemas["Status"]["enum"]
    assert [lang.value for lang in Language] == schemas["EUOfficialLanguage"]["enum"]


def test_dataset_schema_lists_every_output_field() -> None:
    schema = json.loads((ACTOR / "dataset_schema.json").read_text())
    row = to_row(design(1), language=Language.EN, today=TODAY)
    assert set(schema["fields"]["properties"]) == set(row)
    for view in schema["views"].values():
        assert set(view["transformation"]["fields"]) <= set(row)


def test_row_language_and_gaps() -> None:
    assert to_row(design(1), language=Language.DE, today=TODAY)["productTerms"] == ["Tischleuchten"]
    assert to_row(design(1), language=Language.FR, today=TODAY)["productTerms"] == ["Table lamps"]
    row = to_row({"designNumber": "000000001-0001"}, language=Language.EN, today=TODAY)
    assert row["daysUntilExpiry"] is None and row["applicantNames"] == []


def test_environment() -> None:
    env = load_environment(ENV)
    assert env.api_url == "https://api.euipo.europa.eu/design-search"
    assert "test-secret" not in repr(env)
    assert load_environment(ENV | {"EUIPO_ENVIRONMENT": "sandbox"}).is_sandbox


class Waits(list):
    async def __call__(self, seconds: float) -> None:
        self.append(seconds)


def make_client(fake: FakeEuipo) -> tuple[DesignSearchClient, Waits]:
    waits = Waits()
    client = DesignSearchClient(
        load_environment(ENV), transport=fake.transport, min_interval=0, sleep=waits
    )
    return client, waits


async def test_token_is_reused_and_renewed_once() -> None:
    fake = FakeEuipo([design(1)])
    client, _ = make_client(fake)
    async with client:
        await client.design("000000001-0001")
        await client.design("000000001-0001")
        assert fake.token_requests == 1
        fake.failures = [httpx.Response(401)]
        await client.design("000000001-0001")
        assert fake.token_requests == 2
        fake.failures = [httpx.Response(401), httpx.Response(401)]
        with pytest.raises(ConfigurationError):
            await client.design("000000001-0001")


async def test_rate_limit_is_respected() -> None:
    fake = FakeEuipo([design(1)])
    client, waits = make_client(fake)
    async with client:
        fake.failures = [httpx.Response(429, headers={"Retry-After": "7"}), httpx.Response(503)]
        await client.design("000000001-0001")
        assert 7 <= waits[0] <= 8 and len(waits) == 2
        fake.failures = [httpx.Response(429, headers={"Retry-After": "40000"})]
        with pytest.raises(QuotaError):
            await client.design("000000001-0001")


async def test_outage_gives_up() -> None:
    fake = FakeEuipo([])
    client, waits = make_client(fake)
    async with client:
        fake.failures = [httpx.Response(500)] * 5
        with pytest.raises(RegisterError, match="not reachable"):
            await client.search_page("status==REGISTERED")
        assert len(waits) == 4


async def test_bad_answers_do_not_leak_secrets() -> None:
    fake = FakeEuipo([design(1)])
    client, _ = make_client(fake)
    async with client:
        fake.failures = [httpx.Response(200, text="<html>maintenance</html>")]
        with pytest.raises(RegisterError, match="unreadable"):
            await client.search_page("status==REGISTERED")
        with pytest.raises(RegisterError, match="not supported"):
            await client.search_page("color==red")
    fake.token_response = httpx.Response(401, json={"error": "Unauthorized"})
    client, _ = make_client(fake)
    async with client:
        with pytest.raises(ConfigurationError) as error:
            await client.design("000000001-0001")
    assert "test-secret" not in str(error.value)


async def test_self_check_reports_every_open_question() -> None:
    client, _ = make_client(FakeEuipo([design(n) for n in range(1, 30)]))
    async with client:
        report = await run_checks(client)
    checks = {k: v for k, v in report.items() if isinstance(v, dict) and "ok" in v}
    assert all(entry["ok"] for entry in checks.values()), report
    assert report["term.quotedWildcard.en"]["result"] == 1
    assert "test-secret" not in str(report)


async def test_refusal_reason_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    fake = FakeEuipo([])
    client, _ = make_client(fake)
    fake.failures = [
        httpx.Response(403, json={"title": "Forbidden", "detail": "Not registered to plan."})
    ]
    async with client:
        with pytest.raises(ConfigurationError):
            await client.search_page("status==REGISTERED")
    assert "403: Not registered to plan." in caplog.text
    assert "test-secret" not in caplog.text
