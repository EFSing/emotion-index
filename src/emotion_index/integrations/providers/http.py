"""Bounded public HTTP collection with sanitized source diagnostics."""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from datetime import datetime
from http.client import HTTPException
from math import isfinite
from time import sleep
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, quote, urlencode, urlsplit
from urllib.request import Request, urlopen

MAX_BODY_BYTES = 8 * 1024 * 1024
HTTP_TIMEOUT = 10
XUEQIU_UNAUTHORIZED = "XUEQIU_COOKIE_EXPIRED_OR_UNAUTHORIZED"


@dataclass(frozen=True)
class Response:
    source: str
    reason: str | None = None
    body: bytes | None = None
    fetched_at: datetime | None = None
    http_status: int | None = None


@dataclass(frozen=True)
class Feed:
    platform: str
    source: str
    url: str
    validate: Callable[[bytes], str | None]
    headers: tuple[tuple[str, str], ...] = ()
    xueqiu: bool = False
    timeout: float = HTTP_TIMEOUT

    def __post_init__(self) -> None:
        if type(self.timeout) not in {int, float} or not isfinite(self.timeout) or self.timeout <= 0:
            raise ValueError("timeout must be finite and positive")

    def collect_responses(self, now: Callable[[], datetime]) -> tuple[Response, ...]:
        return (self.collect(now),)

    def collect(self, now: Callable[[], datetime]) -> Response:
        if not self.url:
            return Response(self.source, "SOURCE_NOT_CONFIGURED")
        try:
            url = urlsplit(self.url)
            if url.scheme not in {"https", "http"} or not url.hostname or url.username is not None:
                raise ValueError
            request = Request(self.url, headers={"User-Agent": "emotion-index/0.1"})
            for header, value in self.headers:
                if "\r" in value or "\n" in value:
                    raise ValueError
                request.add_unredirected_header(header, value)
        except ValueError:
            return Response(self.source, "INVALID_SOURCE_CONFIGURATION")

        try:
            try:
                stream = urlopen(request, timeout=self.timeout)
            except HTTPError as error:
                stream = error
            with stream:
                status = stream.code
                body = stream.read(MAX_BODY_BYTES + 1)
        except (TimeoutError, URLError, HTTPException, OSError, ValueError) as error:
            cause = error.reason if isinstance(error, URLError) else error
            reason = "TIMEOUT" if isinstance(cause, TimeoutError) else "NETWORK_ERROR"
            return Response(self.source, reason)

        fetched_at = now()
        if len(body) > MAX_BODY_BYTES:
            return Response(self.source, "RESPONSE_TOO_LARGE", fetched_at=fetched_at, http_status=status)
        reason = self._failure(status, body)
        if self._reflects_credentials(url.query, body):
            return Response(self.source, reason or "CREDENTIALS_IN_RESPONSE",
                            fetched_at=fetched_at, http_status=status)
        return Response(self.source, reason, body, fetched_at, status)

    def _failure(self, status: int, body: bytes) -> str | None:
        if status == 429:
            return "RATE_LIMITED"
        if self.xueqiu and status in {401, 403}:
            return XUEQIU_UNAUTHORIZED
        if 200 <= status < 300:
            try:
                reason = self.validate(body)
            except (ValueError, KeyError, TypeError, IndexError, AttributeError, RecursionError):
                reason = "INVALID_RESPONSE"
        else:
            reason = f"HTTP_{status}"
        if self.xueqiu and reason:
            lower = body.lower()
            markers = (b"400016", b"cookie expired", b"invalid cookie", b"logging back into your account",
                       "Cookie 已失效".lower().encode(), "缺少雪球用户登录后的 Cookie".lower().encode())
            if any(marker in lower for marker in markers):
                return XUEQIU_UNAUTHORIZED
        return reason

    def _reflects_credentials(self, query: str, body: bytes) -> bool:
        secrets = [value for key, value in parse_qsl(query)
                   if key.casefold() in {"key", "token", "access_key", "api_key", "apikey", "access_token", "code"}]
        for header, value in self.headers:
            if header.casefold() == "cookie":
                secrets.extend(part.partition("=")[2].strip() for part in value.split(";"))
            else:
                secrets.append(value)
        return any(
            len(secret) >= 8 and (secret.encode() in body or quote(secret, safe="").encode() in body)
            for secret in secrets
        )


@dataclass(frozen=True, kw_only=True)
class PaginatedFeed(Feed):
    max_pages: int
    next_url: Callable[[str, bytes], str | None]
    delay_seconds: float = 0.0
    sleeper: Callable[[float], None] = sleep

    def __post_init__(self) -> None:
        super().__post_init__()
        if type(self.max_pages) is not int or self.max_pages < 1:
            raise ValueError("max_pages must be a positive integer")
        if not isfinite(self.delay_seconds) or self.delay_seconds < 0:
            raise ValueError("delay_seconds must be finite and non-negative")

    def collect_responses(self, now: Callable[[], datetime]) -> tuple[Response, ...]:
        responses = []
        seen = set()
        url = self.url
        for page in range(self.max_pages):
            if page and self.delay_seconds:
                self.sleeper(self.delay_seconds)
            seen.add(url)
            response = replace(self, url=url).collect(now)
            responses.append(response)
            if response.reason is not None or not response.body or page + 1 == self.max_pages:
                break
            url = self.next_url(url, response.body)
            if not url or url in seen:
                break
        return tuple(responses)


def with_query(url: str, **params: str | int) -> str:
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query.update(params)
    return parts._replace(query=urlencode(query)).geturl()


def read_json_rows(body: bytes, *fields: str) -> list:
    rows = json.loads(body)
    for field in fields:
        rows = rows[field]
    if not isinstance(rows, list):
        raise ValueError("expected a JSON list")
    return rows


def json_list(*fields: str) -> Callable[[bytes], None]:
    def validate(body: bytes) -> None:
        read_json_rows(body, *fields)
    return validate
