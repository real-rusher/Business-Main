"""In-memory stand-in for the EUIPO API.

It implements the documented RSQL grammar and paging rules and checks every answer it gives
against the published 1.1.0 schemas. All records are invented.
"""

from __future__ import annotations

import fnmatch
import json
import re
from pathlib import Path
from typing import Any

import httpx
from jsonschema import Draft202012Validator

CONTRACT = json.loads((Path(__file__).parent / "contract/design_search_1_1_0.json").read_text())
FIELDS = {
    "designNumber": {"==", "!=", "=in="},
    "locarnoClasses": {"==", "!=", "=in=", "=out=", "=all="},
    "productIndications": {"==", "!=", "=in=", "=out=", "=all="},
    "applicants.identifier": {"==", "!=", "=in=", "=out="},
    "applicants.name": {"==", "!=", "=in=", "=out="},
    "registrationDate": {"==", "!=", "<", "<=", ">", ">="},
    "expiryDate": {"==", "!=", "<", "<=", ">", ">="},
    "status": {"==", "!=", "=in=", "=out="},
}
SORTABLE = {"designNumber", "applicationDate", "registrationDate", "expiryDate"}
DETAIL_ONLY = {
    "productIndications",
    "renewalStatus",
    "statusDate",
    "verbalElement",
    "views",
    "designers",
}
TOKENS = re.compile(
    r"""\s*(?:(?P<op>=in=|=out=|=all=|==|!=|<=|>=|<|>)|(?P<punct>[(),;])"""
    r"""|"(?P<dq>(?:\\.|[^"\\])*)"|(?P<word>[^\s"'();,=!~<>]+))"""
)


def validate(name: str, value: Any) -> None:
    schema = {"$ref": f"#/components/schemas/{name}", "components": CONTRACT["components"]}
    Draft202012Validator(schema).validate(value)


class Rsql:
    """Recursive descent parser that evaluates a query against one design."""

    def __init__(self, text: str) -> None:
        self.tokens: list[tuple[str, str]] = []
        position = 0
        while position < len(text):
            match = TOKENS.match(text, position)
            if not match:
                raise ValueError(f"Query error at {position}: {text[position:]}")
            kind = match.lastgroup or ""
            self.tokens.append((kind, match.group(kind)))
            position = match.end()

    def matches(self, design: dict[str, Any]) -> bool:
        self.index, self.design = 0, design
        result = self._or()
        if self.index != len(self.tokens):
            raise ValueError("Query error: unexpected input")
        return result

    def _peek(self) -> tuple[str, str]:
        return self.tokens[self.index] if self.index < len(self.tokens) else ("", "")

    def _next(self) -> tuple[str, str]:
        token = self._peek()
        self.index += 1
        return token

    def _or(self) -> bool:
        result = self._and()
        while self._peek() in (("punct", ","), ("word", "or")):
            self._next()
            result = self._and() or result
        return result

    def _and(self) -> bool:
        result = self._constraint()
        while self._peek() in (("punct", ";"), ("word", "and")):
            self._next()
            result = self._constraint() and result
        return result

    def _constraint(self) -> bool:
        if self._peek() == ("punct", "("):
            self._next()
            result = self._or()
            assert self._next() == ("punct", ")")
            return result
        _, name = self._next()
        _, operator = self._next()
        if operator not in FIELDS.get(name, set()):
            raise ValueError(f"Query error: {name} {operator} is not supported")
        wanted = self._arguments()
        # Observed in the sandbox on 2026-12-29: neither 26 nor 26.* is accepted.
        if name == "locarnoClasses" and not all(re.fullmatch(r"\d{2}\.\d{2}", w) for w in wanted):
            raise ValueError("Query error: locarnoClasses: expected format '^[0-9]{2}\\.[0-9]{2}$'")
        return self._compare(self._values(name), operator, wanted)

    def _arguments(self) -> list[str]:
        if self._peek() != ("punct", "("):
            return [self._value()]
        self._next()
        values = [self._value()]
        while self._next() == ("punct", ","):
            values.append(self._value())
        return values

    def _value(self) -> str:
        kind, value = self._next()
        assert kind in ("dq", "word"), value
        return re.sub(r"\\(.)", r"\1", value) if kind == "dq" else value

    def _values(self, name: str) -> list[str]:
        if name == "productIndications":
            return [t for group in self.design[name] for t in group["terms"]]
        if name.startswith("applicants."):
            return [p.get(name.split(".")[1], "") for p in self.design["applicants"]]
        value = self.design.get(name) or []
        return value if isinstance(value, list) else [value]

    @staticmethod
    def _compare(values: list[str], operator: str, wanted: list[str]) -> bool:
        if operator in ("==", "=in="):
            return any(
                fnmatch.fnmatchcase(value.lower(), target.lower())
                for value in values
                for target in wanted
            )
        checks = {"<": str.__lt__, "<=": str.__le__, ">": str.__gt__, ">=": str.__ge__}
        return any(checks[operator](value, wanted[0]) for value in values)


def design(number: int, **changes: Any) -> dict[str, Any]:
    record = {
        "designNumber": f"{number:09d}-0001",
        "applicationNumber": f"{number:09d}",
        "applicationDate": "2024-01-10",
        "registrationDate": "2024-01-12",
        "expiryDate": "2029-01-10",
        "status": "REGISTERED_AND_FULLY_PUBLISHED",
        "statusDate": "2024-01-15",
        "renewalStatus": "RENEWAL_PERIOD_TO_START",
        "designRepresentationMeans": "STATIC",
        "locarnoClasses": ["26.05"],
        "locarnoClassification": [
            {
                "classNumber": "26.05",
                "description": [
                    {"language": "de", "terms": ["Tischleuchten"]},
                    {"language": "en", "terms": ["Table lamps"]},
                ],
            }
        ],
        "productIndications": [
            {"language": "de", "terms": ["Tischleuchten"]},
            {"language": "en", "terms": ["Table lamps"]},
        ],
        "applicants": [{"office": "EM", "identifier": "1001", "name": "Example Lighting GmbH"}],
        "representatives": [{"office": "EM", "identifier": "2001", "name": "Sample IP Partners"}],
        "designers": [{"identifier": "3001", "name": "Private Person"}],
        "views": [{"order": 1, "imageFormat": "JPG"}, {"order": 2, "imageFormat": "JPG"}],
    }
    return record | changes


def product(term: str, locarno: str) -> dict[str, Any]:
    group = [{"language": "en", "terms": [term]}]
    return {
        "locarnoClasses": [locarno],
        "locarnoClassification": [{"classNumber": locarno, "description": group}],
        "productIndications": group,
    }


class FakeEuipo:
    def __init__(self, designs: list[dict[str, Any]]) -> None:
        self.designs = designs
        self.queries: list[str] = []
        self.paths: list[str] = []
        self.token_requests = 0
        self.broken_details: set[str] = set()
        self.failures: list[httpx.Response] = []
        self.token_response: httpx.Response | None = None

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/accessToken"):
            self.token_requests += 1
            if self.token_response:
                return self.token_response
            form = dict(httpx.QueryParams(request.content.decode()))
            assert form["grant_type"] == "client_credentials" and form["scope"] == "uid"
            return httpx.Response(
                200, json={"access_token": f"token-{self.token_requests}", "expires_in": 7200}
            )
        assert request.headers["authorization"].startswith("Bearer token-")
        assert request.headers["x-ibm-client-id"] == "test-id"
        assert (
            request.headers["accept-language"]
            in CONTRACT["components"]["schemas"]["EUOfficialLanguage"]["enum"]
        )
        if self.failures:
            return self.failures.pop(0)
        path = request.url.path.removeprefix("/design-search")
        self.paths.append(path)
        if path == "/designs":
            return self._search(request.url.params, request.headers["accept-language"])
        number = path.split("/")[2]
        found = next((d for d in self.designs if d["designNumber"] == number), None)
        if not found:
            return httpx.Response(404, json={"title": "Resource not found", "status": 404})
        if path.endswith("/views/1/thumbnail"):
            return httpx.Response(
                200, content=b"\xff\xd8jpg", headers={"content-type": "image/jpeg"}
            )
        if number in self.broken_details:
            return httpx.Response(500, json={"title": "General error", "status": 500})
        validate("Design", found)
        return httpx.Response(200, json=found)

    def _search(self, params: httpx.QueryParams, language: str) -> httpx.Response:
        query, page, size = params["query"], int(params["page"]), int(params["size"])
        self.queries.append(query)
        assert len(query) <= 5000 and page >= 0 and 10 <= size <= 100
        try:
            rsql = Rsql(query)
            found = [d for d in self.designs if rsql.matches(d)]
        except ValueError as error:
            return httpx.Response(
                400, json={"title": "Input validation error", "detail": str(error)}
            )
        if "sort" in params:
            name, order = params["sort"].split(":")
            assert name in SORTABLE
            found.sort(key=lambda d: d.get(name) or "", reverse=order == "desc")
        payload = {
            "designs": [
                {k: v for k, v in d.items() if k not in DETAIL_ONLY}
                | {
                    # Observed in the sandbox: other languages are left out of search results.
                    "locarnoClassification": [
                        entry
                        | {
                            "description": [
                                g for g in entry["description"] if g["language"] == language
                            ]
                        }
                        for entry in d["locarnoClassification"]
                    ]
                }
                for d in found[page * size : (page + 1) * size]
            ],
            "size": size,
            "page": page,
            "totalElements": len(found),
            "totalPages": -(-len(found) // size),
        }
        validate("DesignSearchResult", payload)
        return httpx.Response(200, json=payload)
