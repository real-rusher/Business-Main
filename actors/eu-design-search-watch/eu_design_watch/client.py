"""Async client for the EUIPO Design Search API 1.1.0."""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, Self

import httpx

from .errors import ConfigurationError, NotFoundError, QuotaError, RegisterError
from .settings import Environment, Language

logger = logging.getLogger(f"apify.{__name__}")

MIN_PAGE_SIZE = 10
MAX_PAGE_SIZE = 100
MAX_ATTEMPTS = 5
MAX_WAIT_SECONDS = 90.0
MAX_TOKEN_SECONDS = 7_200
TOKEN_MARGIN_SECONDS = 120
MAX_IMAGE_BYTES = 10_000_000

Sleep = Callable[[float], Awaitable[None]]


class DesignSearchClient:
    """Handles sign-in, pacing, retries and paging."""

    def __init__(
        self,
        environment: Environment,
        *,
        language: Language = Language.EN,
        transport: httpx.AsyncBaseTransport | None = None,
        concurrency: int = 4,
        min_interval: float = 0.1,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self._env = environment
        self._language = language
        self._sleep = sleep
        self._slots = asyncio.Semaphore(concurrency)
        self._pace_lock = asyncio.Lock()
        self._min_interval = min_interval
        self._next_request = 0.0
        self._token_lock = asyncio.Lock()
        self._token = ""
        self._token_expires = 0.0
        self.request_count = 0
        self.rate_limit: dict[str, str] = {}
        # Redirects are never followed: EUIPO answers blocked IP addresses with one.
        self._http = httpx.AsyncClient(
            transport=transport,
            timeout=httpx.Timeout(30.0, connect=10.0),
            follow_redirects=False,
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self._http.aclose()

    async def search_page(
        self,
        query: str,
        *,
        page: int = 0,
        size: int = MAX_PAGE_SIZE,
        sort: str | None = None,
        language: Language | None = None,
    ) -> dict[str, Any]:
        params: dict[str, str | int] = {"query": query, "page": page, "size": size}
        if sort:
            params["sort"] = sort
        payload = self._json(await self._get("/designs", params, language=language))
        if not isinstance(payload.get("designs"), list):
            raise RegisterError("The EUIPO service sent a search result in an unknown format")
        return payload

    async def search(
        self, query: str, *, limit: int, sort: str
    ) -> AsyncIterator[tuple[int, list[dict[str, Any]]]]:
        """Yield (total matches, designs) page by page until the limit is reached."""
        size = max(MIN_PAGE_SIZE, min(MAX_PAGE_SIZE, limit))
        page = seen = 0
        while True:
            payload = await self.search_page(query, page=page, size=size, sort=sort)
            total = int(payload.get("totalElements") or 0)
            designs = payload["designs"][: limit - seen]
            yield total, designs
            seen += len(designs)
            page += 1
            if not designs or seen >= limit or page >= int(payload.get("totalPages") or 0):
                return

    async def design(
        self, number: str, *, fields: str | None = None, attempts: int = 3
    ) -> dict[str, Any]:
        params: dict[str, str | int] | None = {"fields": fields} if fields else None
        return self._json(await self._get(f"/designs/{number}", params, attempts=attempts))

    async def thumbnail(self, number: str, order: int = 1) -> tuple[bytes, str]:
        response = await self._get(f"/designs/{number}/views/{order}/thumbnail")
        content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
        if not content_type.startswith("image/") or len(response.content) > MAX_IMAGE_BYTES:
            raise RegisterError(f"No usable image for design {number}")
        return response.content, content_type

    @staticmethod
    def _json(response: httpx.Response) -> dict[str, Any]:
        try:
            payload = response.json()
        except ValueError:
            payload = None
        if not isinstance(payload, dict):
            raise RegisterError("The EUIPO service sent an unreadable answer")
        return payload

    async def _get(
        self,
        path: str,
        params: dict[str, str | int] | None = None,
        *,
        attempts: int = MAX_ATTEMPTS,
        language: Language | None = None,
    ) -> httpx.Response:
        renewed = False
        for attempt in range(1, attempts + 1):
            token = await self._access_token()
            headers = {
                "Authorization": f"Bearer {token}",
                "X-IBM-Client-Id": self._env.client_id,
                "Accept-Language": (language or self._language).value,
            }
            response = await self._send("GET", self._env.api_url + path, attempt, params, headers)
            if response is None:
                continue
            code = response.status_code
            if code == 200:
                return response
            if code == 401 and not renewed:
                renewed = True
                if self._token == token:
                    self._token_expires = 0.0
                continue
            self._raise_for(response)
        raise RegisterError("The EUIPO service is not reachable right now. Please try again later")

    async def _access_token(self) -> str:
        async with self._token_lock:
            if self._token and time.monotonic() < self._token_expires:
                return self._token
            form = {
                "client_id": self._env.client_id,
                "client_secret": self._env.client_secret,
                "grant_type": "client_credentials",
                "scope": "uid",
            }
            for attempt in range(1, MAX_ATTEMPTS + 1):
                response = await self._send("POST", self._env.token_url, attempt, data=form)
                if response is None:
                    continue
                if response.status_code in (400, 401, 403):
                    logger.warning("EUIPO sign-in answered %d", response.status_code)
                    raise ConfigurationError(
                        "The EUIPO sign-in was refused. This is a problem on our side, "
                        "please report it in the Issues tab"
                    )
                if response.status_code != 200:
                    self._raise_for(response)
                payload = self._json(response)
                token = payload.get("access_token")
                if not isinstance(token, str) or not token:
                    raise RegisterError("The EUIPO sign-in sent no access token")
                lifetime = min(int(payload.get("expires_in") or 0), MAX_TOKEN_SECONDS)
                self._token = token
                self._token_expires = time.monotonic() + max(lifetime - TOKEN_MARGIN_SECONDS, 30)
                return token
            raise RegisterError("The EUIPO sign-in is not reachable. Please try again later")

    async def _send(
        self,
        method: str,
        url: str,
        attempt: int,
        params: dict[str, str | int] | None = None,
        headers: dict[str, str] | None = None,
        data: dict[str, str] | None = None,
    ) -> httpx.Response | None:
        """Send one request. Returns None after waiting when the caller should retry."""
        async with self._slots:
            await self._pace()
            self.request_count += 1
            try:
                response = await self._http.request(
                    method, url, params=params, headers=headers, data=data
                )
            except httpx.TransportError as error:
                logger.warning("Connection problem (%s), attempt %d", type(error).__name__, attempt)
                response = None
        if response is not None:
            self.rate_limit.update(
                (key, value)
                for key, value in response.headers.items()
                if key.lower().startswith("x-ratelimit-")
            )
            if response.status_code == 429:
                wait = _seconds(response, "Retry-After") or _seconds(response, "X-RateLimit-Reset")
                wait = wait or 2.0**attempt
                if wait > MAX_WAIT_SECONDS or attempt == MAX_ATTEMPTS:
                    raise QuotaError(
                        "The request quota of the EUIPO service is used up for now. "
                        "Please try again later"
                    )
                logger.info("EUIPO asks for a pause of %.0f seconds", wait)
                await self._sleep(wait + random.uniform(0, 1))
                return None
            if response.status_code < 500:
                return response
            logger.warning(
                "EUIPO answered %d for %s, attempt %d: %s",
                response.status_code,
                httpx.URL(url).path,
                attempt,
                _detail(response) or "no details",
            )
        if attempt < MAX_ATTEMPTS:
            await self._sleep(2.0 ** (attempt - 1) + random.uniform(0, 1))
        return None

    async def _pace(self) -> None:
        async with self._pace_lock:
            delay = self._next_request - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            self._next_request = time.monotonic() + self._min_interval

    @staticmethod
    def _raise_for(response: httpx.Response) -> None:
        code = response.status_code
        detail = _detail(response)
        if code != 404:
            logger.warning("EUIPO answered %d: %s", code, detail or "no details")
        if 300 <= code < 400:
            raise RegisterError(
                "EUIPO refused the server address of this run. Please start the run again"
            )
        if code == 404:
            raise NotFoundError("Not found in the EUIPO register")
        if code in (401, 403):
            raise ConfigurationError(
                "EUIPO refused access to the design register. This is a problem on our side, "
                "please report it in the Issues tab"
            )
        raise RegisterError(f"EUIPO rejected the request ({code}). {detail}".strip())


def _detail(response: httpx.Response) -> str:
    """Return the explanation from an RFC 7807 problem answer, if there is one."""
    try:
        problem = response.json()
        return str(problem.get("detail") or problem.get("title") or "")[:300]
    except (ValueError, AttributeError):
        return ""


def _seconds(response: httpx.Response, header: str) -> float | None:
    try:
        return max(float(response.headers[header]), 0.0) or None
    except (KeyError, ValueError):
        return None
