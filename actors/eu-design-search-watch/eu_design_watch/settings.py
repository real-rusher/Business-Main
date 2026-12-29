"""Actor input and environment settings."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from typing import Annotated, Any

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    ValidationError,
    model_validator,
)
from pydantic.alias_generators import to_camel

from .errors import ConfigurationError, InputError

MAX_TERMS = 100
MAX_RESULTS = 5_000


class Mode(StrEnum):
    SEARCH = "search"
    BATCH = "batch"
    WATCH = "watch"
    PORTFOLIO = "portfolio"


class Status(StrEnum):
    """Design statuses defined by the EUIPO Design Search API 1.1.0."""

    REGISTERED_AND_FULLY_PUBLISHED = "REGISTERED_AND_FULLY_PUBLISHED"
    REGISTERED_AND_SUBJECT_TO_DEFERMENT = "REGISTERED_AND_SUBJECT_TO_DEFERMENT"
    LACK_OF_EFFECTS = "LACK_OF_EFFECTS"
    SURRENDERED = "SURRENDERED"
    INVALIDITY_PROCEDURE_PENDING = "INVALIDITY_PROCEDURE_PENDING"
    DESIGN_DECLARED_INVALID = "DESIGN_DECLARED_INVALID"
    EXPIRED = "EXPIRED"
    REGISTRATION_PENDING = "REGISTRATION_PENDING"
    REGISTERED = "REGISTERED"
    RECEIVED = "RECEIVED"
    UNDER_EXAMINATION = "UNDER_EXAMINATION"
    APPEALED = "APPEALED"
    WITHDRAWN = "WITHDRAWN"
    APPEALABLE = "APPEALABLE"
    SPLIT = "SPLIT"
    REFUSED = "REFUSED"


class Language(StrEnum):
    BG = "bg"
    CS = "cs"
    DA = "da"
    DE = "de"
    EL = "el"
    EN = "en"
    ES = "es"
    ET = "et"
    FI = "fi"
    FR = "fr"
    HR = "hr"
    HU = "hu"
    IT = "it"
    LT = "lt"
    LV = "lv"
    MT = "mt"
    NL = "nl"
    PL = "pl"
    PT = "pt"
    RO = "ro"
    SK = "sk"
    SL = "sl"
    SV = "sv"


def _clean_list(value: Any) -> Any:
    """Trim entries, drop empty ones and remove duplicates while keeping the order."""
    if value is None:
        return []
    if not isinstance(value, list):
        return value
    unique: dict[str, Any] = {}
    for item in value:
        text = " ".join(item.split()) if isinstance(item, str) else item
        if text != "":
            unique.setdefault(str(text).casefold(), text)
    return list(unique.values())


def _blank_to_none(value: Any) -> Any:
    return None if isinstance(value, str) and not value.strip() else value


def _locarno(value: Any) -> Any:
    """Accept 6.1, 06-01 and 06.01 and return the register notation 06.01."""
    if not isinstance(value, str):
        return value
    match = re.fullmatch(r"(\d{1,2})(?:[.\-/ ](\d{1,2}))?", value.strip())
    if not match:
        raise ValueError(f'"{value}" is not a Locarno class. Use a form such as 06 or 06.01')
    main, sub = match.groups()
    return main.zfill(2) + (f".{sub.zfill(2)}" if sub else "")


TextList = Annotated[list[str], BeforeValidator(_clean_list)]
LocarnoList = Annotated[
    list[Annotated[str, BeforeValidator(_locarno)]], BeforeValidator(_clean_list)
]
OptionalDate = Annotated[date | None, BeforeValidator(_blank_to_none)]
OptionalText = Annotated[str | None, BeforeValidator(_blank_to_none)]


class ActorInput(BaseModel):
    """Validated run input. Field names match the input schema in camelCase."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")

    mode: Mode = Mode.SEARCH
    product_terms: TextList = Field(default_factory=list, max_length=MAX_TERMS)
    exact_terms: bool = False
    locarno_classes: LocarnoList = Field(default_factory=list, max_length=50)
    applicant_names: TextList = Field(default_factory=list, max_length=50)
    applicant_ids: TextList = Field(default_factory=list, max_length=50)
    registered_from: OptionalDate = None
    registered_to: OptionalDate = None
    statuses: list[Status] = Field(default_factory=list)
    expiring_within_days: int | None = Field(default=None, ge=1, le=9_200)
    include_expired: bool = False
    watch_name: OptionalText = Field(default=None, max_length=100)
    report_existing: bool = False
    reset_watch: bool = False
    max_results: int = Field(default=100, ge=1, le=MAX_RESULTS)
    max_results_per_term: int = Field(default=10, ge=1, le=100)
    include_details: bool = False
    include_images: bool = False
    language: Language = Language.EN

    @model_validator(mode="after")
    def _check_combinations(self) -> ActorInput:
        start, end = self.registered_from, self.registered_to
        if start and end and start > end:
            raise ValueError('"Registered from" must not be later than "Registered to"')
        if self.mode is Mode.BATCH and not self.product_terms:
            raise ValueError("Batch mode needs at least one product term")
        if self.mode is Mode.PORTFOLIO and not (self.applicant_names or self.applicant_ids):
            raise ValueError("Portfolio mode needs at least one owner name or owner ID")
        if self.mode is Mode.WATCH and not self.watch_name:
            raise ValueError('Watch mode needs a "Watch name" to remember what was already seen')
        if not self.has_filter:
            raise ValueError(
                "Add at least one filter: product term, Locarno class, owner, date, "
                "status or expiry window"
            )
        for text in (*self.product_terms, *self.applicant_names):
            if len(text.replace("*", "").strip()) < 2:
                raise ValueError(f'"{text}" is too short. Use at least 2 characters')
        return self

    @property
    def has_filter(self) -> bool:
        return bool(
            self.product_terms
            or self.locarno_classes
            or self.applicant_names
            or self.applicant_ids
            or self.registered_from
            or self.registered_to
            or self.statuses
            or self.expiring_within_days
        )

    @property
    def needs_details(self) -> bool:
        return self.include_details or self.mode is Mode.PORTFOLIO


def parse_input(raw: Mapping[str, Any] | None) -> ActorInput:
    # Apify sends null for cleared fields, which means "use the default".
    values = {key: value for key, value in (raw or {}).items() if value is not None}
    try:
        return ActorInput.model_validate(values)
    except ValidationError as error:
        problems = []
        for item in error.errors():
            where = str(item["loc"][0]) if item["loc"] else ""
            text = item["msg"].removeprefix("Value error, ")
            problems.append(f"{where}: {text}" if where else text)
        raise InputError("Invalid input. " + "; ".join(problems)) from None


@dataclass(frozen=True)
class Environment:
    """Connection data for one EUIPO environment."""

    name: str
    api_url: str
    token_url: str
    client_id: str = field(repr=False)
    client_secret: str = field(repr=False)

    @property
    def is_sandbox(self) -> bool:
        return self.name == "sandbox"


_ENDPOINTS = {
    "production": (
        "https://api.euipo.europa.eu/design-search",
        "https://euipo.europa.eu/cas-server-webapp/oidc/accessToken",
    ),
    "sandbox": (
        "https://api-sandbox.euipo.europa.eu/design-search",
        "https://auth-sandbox.euipo.europa.eu/oidc/accessToken",
    ),
}


def load_environment(env: Mapping[str, str] = os.environ) -> Environment:
    name = env.get("EUIPO_ENVIRONMENT", "production").strip().lower()
    if name not in _ENDPOINTS:
        raise ConfigurationError("EUIPO_ENVIRONMENT must be production or sandbox")
    client_id = env.get("EUIPO_CLIENT_ID", "").strip()
    client_secret = env.get("EUIPO_CLIENT_SECRET", "").strip()
    if not (client_id and client_secret):
        raise ConfigurationError(
            "The connection to the EUIPO register is not configured. "
            "This is a problem on our side, please report it in the Issues tab"
        )
    api_url, token_url = _ENDPOINTS[name]
    return Environment(name, api_url, token_url, client_id, client_secret)
