"""Collect public Douyin search results and first-page comments through the Open CLI."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import datetime
from math import isfinite
from pathlib import Path
from time import sleep
from typing import Callable, Mapping

from emotion_index.integrations.providers.http import MAX_BODY_BYTES, Response

DOUYIN_AUTH_REQUIRED = "DOUYIN_AUTH_REQUIRED"
AUTH_MARKERS = (
    "auth_required", "auth_refresh_failed", "auth_device_unavailable", "credentials_missing",
    "token_missing", "token_expired", "reauthorization_required", "token expired", "token is expired",
    "expired token", "invalid access token", "access token is invalid", "not logged in", "unauthenticated",
    "invalid access_token", "access_token is invalid", "access_token expired", "invalid_token",
    "未登录", "请先登录", "登录失效", "登录过期", "登录已过期", "凭证过期", "token失效", "token过期",
)
SCOPE_MARKERS = (
    "scope_denied", "permission_denied", "scope_insufficient", "insufficient_scope", "missing_scopes",
    "scope denied", "permission denied", "insufficient scope", "missing scope", "forbidden",
    "无权限", "权限不足", "权限拒绝",
)
RATE_LIMIT = re.compile(r"\b429\b|rate[ _-]?limit|too many requests|限流|请求过于频繁")


def _failure(text: str, fallback: str) -> str:
    text = text.casefold()
    if any(marker in text for marker in AUTH_MARKERS) or re.search(r"\b401\b", text):
        return DOUYIN_AUTH_REQUIRED
    if any(marker in text for marker in SCOPE_MARKERS) or re.search(r"\b403\b", text):
        return "DOUYIN_SCOPE_DENIED"
    if RATE_LIMIT.search(text):
        return "RATE_LIMITED"
    return fallback


def douyin_rows(page: dict, field_name: str) -> list:
    rows = page.get(field_name)
    if rows is None:
        return []
    if not isinstance(rows, list):
        raise ValueError("invalid Douyin rows")
    return rows


def _top_video_likes(rows: list, likes_by_id: dict[str, int]) -> None:
    for row in rows:
        if not isinstance(row, dict):
            continue
        video_id = row.get("item_id")
        if not isinstance(video_id, str) or not video_id.isascii() or not video_id.isdigit() or not video_id.strip("0"):
            continue
        stats = row.get("statistics")
        likes = stats.get("digg_count", 0) if isinstance(stats, dict) else 0
        likes = likes if type(likes) is int and likes >= 0 else 0
        likes_by_id[video_id] = max(likes, likes_by_id.get(video_id, 0))


@dataclass(frozen=True)
class DouyinDisabledFeed:
    reason: str = "SOURCE_NOT_CONFIGURED"
    platform: str = field(default="douyin", init=False)

    def collect_responses(self, now: Callable[[], datetime]) -> tuple[Response, ...]:
        return (Response(self.platform, self.reason),)


@dataclass(frozen=True)
class DouyinSearchFeed:
    source: str
    keyword: str
    count: int
    publish_time: int
    sort_type: int
    max_pages: int
    comment_videos_per_query: int
    comment_page_size: int
    delay_seconds: float
    executable: str | None
    timeout: float = 30.0
    runner: Callable[..., subprocess.CompletedProcess[bytes]] = field(default_factory=lambda: subprocess.run)
    sleeper: Callable[[float], None] = field(default_factory=lambda: sleep)
    platform: str = field(default="douyin", init=False)

    def _request(
        self, source: str, args: list[str], now: Callable[[], datetime], *, comments: bool = False,
    ) -> tuple[Response, dict]:
        if self.executable is None:
            return Response(source, "DOUYIN_CLI_NOT_FOUND"), {}
        try:
            process = self.runner([self.executable, *args, "--output", "json"], capture_output=True,
                                  timeout=self.timeout, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            return Response(source, "DOUYIN_TIMEOUT"), {}
        except FileNotFoundError:
            return Response(source, "DOUYIN_CLI_NOT_FOUND"), {}
        except (OSError, ValueError):
            return Response(source, "DOUYIN_COMMAND_FAILED"), {}

        fetched_at = now()
        stdout = process.stdout
        if len(stdout) > MAX_BODY_BYTES:
            return Response(source, "RESPONSE_TOO_LARGE", fetched_at=fetched_at), {}
        stderr = process.stderr.decode("utf-8", errors="replace")
        fallback = "DOUYIN_COMMAND_FAILED" if process.returncode else "DOUYIN_INVALID_RESPONSE"
        try:
            payload = json.loads(stdout.decode("utf-8"))
        except (ValueError, RecursionError):
            reason = _failure(stdout.decode("utf-8", errors="replace") + "\n" + stderr, fallback)
            return Response(source, reason, fetched_at=fetched_at), {}
        if not isinstance(payload, dict):
            return Response(source, fallback, fetched_at=fetched_at), {}
        data = payload.get("data")
        result = data
        if comments and isinstance(result, dict):
            result = result.get("result")
        err_no = result.get("err_no") if isinstance(result, dict) else None
        business_error = payload.get("ok") is False or (err_no is not None and err_no != 0)
        if business_error or process.returncode:
            fields = tuple(
                envelope.get(key)
                for envelope in (payload, data, result)
                if isinstance(envelope, dict)
                for key in ("error", "code", "message", "error_code", "err_no", "err_msg")
            )
            reason = _failure(f"{fields}\n{stderr}", "DOUYIN_API_ERROR" if business_error else fallback)
            return Response(source, reason, fetched_at=fetched_at), {}
        if payload.get("ok") is not True or type(err_no) is not int or err_no != 0:
            return Response(source, "DOUYIN_INVALID_RESPONSE", fetched_at=fetched_at), {}
        page = result.get("data")
        if not isinstance(page, dict):
            return Response(source, "DOUYIN_INVALID_RESPONSE", fetched_at=fetched_at), {}
        try:
            douyin_rows(page, "comments" if comments else "video_list")
            if comments:
                clean = {"ok": True, "data": result, "meta": payload.get("meta", {})}
                stdout = json.dumps(clean, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        except (ValueError, RecursionError):
            return Response(source, "DOUYIN_INVALID_RESPONSE", fetched_at=fetched_at), {}
        return Response(source, body=stdout, fetched_at=fetched_at, http_status=200), page

    def collect_responses(self, now: Callable[[], datetime]) -> tuple[Response, ...]:
        args = ["search", "video", "--keyword", self.keyword, "--count", str(self.count),
                "--publish-time", str(self.publish_time), "--sort-type", str(self.sort_type)]
        responses = []
        likes_by_id: dict[str, int] = {}
        paging: list[str] = []
        cursor_history = {0}
        search_id = None
        for index in range(self.max_pages):
            if index and self.delay_seconds:
                self.sleeper(self.delay_seconds)
            response, page = self._request(self.source, args + paging, now)
            responses.append(response)
            if response.reason is not None:
                break
            rows = douyin_rows(page, "video_list")
            if self.comment_videos_per_query and self.comment_page_size:
                _top_video_likes(rows, likes_by_id)
            if index == 0:
                search_id = page.get("search_id")
            cursor = page.get("cursor")
            has_more = page.get("has_more")
            if (not rows or not (has_more is True or type(has_more) is int and has_more == 1)
                    or type(cursor) is not int or not 0 < cursor < 2**63 or cursor in cursor_history
                    or not isinstance(search_id, str) or not search_id.strip() or not search_id.isprintable()):
                break
            cursor_history.add(cursor)
            paging = ["--cursor", str(cursor), "--search-id", search_id]

        query_name = self.source.partition(":")[2]
        top_videos = sorted(likes_by_id, key=lambda video_id: (-likes_by_id[video_id], video_id))
        for video_id in top_videos[:self.comment_videos_per_query]:
            if self.delay_seconds:
                self.sleeper(self.delay_seconds)
            response, _ = self._request(
                f"comment:{query_name}:{video_id}",
                ["comment", "list", "--video-id", video_id, "--page-size", str(self.comment_page_size),
                 "--page-token", "0"],
                now, comments=True,
            )
            responses.append(response)
        return tuple(responses)


def _find_executable(env: Mapping[str, str]) -> str | None:
    executable = env.get("EMOTION_INDEX_DOUYIN_BIN", "").strip() or shutil.which("douyin-open-cli")
    if executable:
        return executable
    if os.name == "nt":
        appdata = env.get("LOCALAPPDATA") or os.environ.get("LOCALAPPDATA")
        if not appdata:
            return None
        candidate = Path(appdata) / "douyin-open-cli" / "bin" / "douyin-open-cli.exe"
    else:
        candidate = Path.home() / ".local" / "bin" / "douyin-open-cli"
    return str(candidate) if candidate.is_file() else None


def feeds(config: dict | None, env: Mapping[str, str]) -> tuple[DouyinSearchFeed | DouyinDisabledFeed, ...]:
    if config is None or env.get("EMOTION_INDEX_DOUYIN_ENABLED", "").strip() != "1":
        return (DouyinDisabledFeed(),)
    try:
        timeout = float(env.get("EMOTION_INDEX_DOUYIN_TIMEOUT", "30.0"))
        if not isfinite(timeout) or timeout <= 0:
            raise ValueError
    except ValueError:
        return (DouyinDisabledFeed("INVALID_SOURCE_CONFIGURATION"),)
    executable = _find_executable(env)
    options = {key: value for key, value in config.items() if key != "queries"}
    return tuple(
        DouyinSearchFeed(source=f"video:{name}", keyword=keyword.strip(), executable=executable,
                         timeout=timeout, **options)
        for name, keyword in config["queries"].items()
    )
