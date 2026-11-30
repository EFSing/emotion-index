"""Collect and store historical responses outside the live capture and report trees."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import date, datetime, timezone
from itertools import groupby
from math import isfinite
from pathlib import Path
from time import sleep
from typing import Callable

from emotion_index.domain.market import Market, MarketSectors
from emotion_index.domain.models import SocialPost
from emotion_index.integrations.capture import _encode_response, utc_now
from emotion_index.integrations.frozen_anchors import INVALID_DATA, tencent_bars, yahoo_bars
from emotion_index.integrations.frozen_posts import _news_text, _post, _unix_publication, parse_response_posts
from emotion_index.integrations.providers.feed_registry import load_feed_registry
from emotion_index.integrations.providers.historical import HistoricalRequest, requests
from emotion_index.integrations.providers.http import Response, read_json_rows
from emotion_index.integrations.providers.us_anchor import cboe_vix_bars
from emotion_index.integrations.research_export import POST_HOC, local_path
from emotion_index.integrations.storage import atomic_replace_bytes

BACKFILL_SCHEMA = {
    "posts": (
        "market TEXT, research_date TEXT, source TEXT, post_id TEXT, author_id TEXT, text TEXT, tickers_json TEXT, "
        "source_timestamp TEXT, timestamp_kind TEXT, fetched_at TEXT, likes INTEGER, replies INTEGER, "
        "reposts INTEGER, routed_sector TEXT, content_hash TEXT, scoring_mode TEXT, polarity REAL, "
        "emotion_state TEXT, sector TEXT, is_sarcasm INTEGER, confidence REAL, reason_short TEXT, fallback_reason TEXT",
        "market, source, post_id",
    ),
    "market_anchors": (
        "market TEXT, trading_date TEXT, source TEXT, symbol TEXT, close REAL, volume REAL, fetched_at TEXT",
        "market, trading_date, source, symbol",
    ),
    "gdelt_tone": (
        "market TEXT, period_at TEXT, series TEXT, tone REAL, fetched_at TEXT",
        "market, period_at, series",
    ),
    "source_status": (
        "market TEXT, source TEXT, request_start TEXT, request_end TEXT, query_id TEXT, page INTEGER, "
        "fetched_at TEXT, http_status INTEGER, reason TEXT",
        "market, source, request_start, query_id, page",
    ),
}


@dataclass(frozen=True)
class HistoricalInputs:
    posts: tuple[SocialPost, ...]
    rows: dict[str, list[dict]]


def _gdelt_timestamp(value: str) -> datetime:
    pattern = "%Y%m%dT%H%M%SZ" if "T" in value else "%Y%m%d%H%M%S"
    return datetime.strptime(value, pattern).replace(tzinfo=timezone.utc)


def _discussion(
    request: HistoricalRequest, response: Response, market: Market, tracked_symbols: frozenset[str],
) -> tuple[SocialPost, ...]:
    source = request.feed.platform
    if source in {"bluesky", "finnhub"}:
        posts, _ = parse_response_posts(source, market, response, tracked_symbols)
        return posts

    rows = read_json_rows(response.body, "articles" if source == "gdelt" else "hits")
    posts = []
    for row in rows:
        try:
            if source == "gdelt":
                post = _post(source, response, row["url"], row.get("domain") or "gdelt",
                             _gdelt_timestamp(row["seendate"]), _news_text(row["title"]))
            else:
                post = _post(source, response, row["objectID"], row.get("author") or "hn",
                             _unix_publication(row["created_at_i"]), _news_text(row["title"], row.get("story_text")),
                             likes=max(0, row.get("points") or 0), replies=row.get("num_comments") or 0)
        except INVALID_DATA:
            continue
        posts.append(post)
    return tuple(posts)


def _tone_rows(request: HistoricalRequest, response: Response, market: Market) -> list[dict]:
    rows = []
    for series in read_json_rows(response.body, "timeline"):
        name = series["series"]
        if not isinstance(name, str) or not name.strip():
            continue
        for record in series["data"]:
            try:
                stamp = _gdelt_timestamp(record["date"])
                tone = float(record["value"])
            except INVALID_DATA:
                continue
            if request.start <= stamp.date() <= request.end and isfinite(tone):
                rows.append({"market": market.value, "period_at": stamp.isoformat(), "series": name,
                             "tone": tone, "fetched_at": response.fetched_at.isoformat()})
    return rows


def _anchor_rows(request: HistoricalRequest, response: Response, market: Market) -> list[dict]:
    source, symbol = request.feed.platform, request.feed.source
    if source == "yahoo":
        bars = yahoo_bars(json.loads(response.body))
    elif source == "cboe":
        bars = cboe_vix_bars(response.body, limit=None)
    else:
        bars = tencent_bars(json.loads(response.body), symbol)
    return [
        {"market": market.value, "trading_date": bar.trading_date.isoformat(), "source": source, "symbol": symbol,
         "close": bar.close, "volume": bar.volume, "fetched_at": response.fetched_at.isoformat()}
        for bar in bars if request.start <= bar.trading_date <= request.end
    ]


def _raw_path(runtime: Path, market: Market, source: str, start: date) -> Path:
    return local_path(runtime, "data", "research_backfill", market.value, source, f"{start}.json")


def backfill_cache_paths(runtime: Path, market: Market) -> tuple[Path, Path]:
    paths = (
        local_path(runtime, "cache", "llm_scores.sqlite"),
        local_path(runtime, "data", "research_backfill", market.value, "_cache", "llm_scores.sqlite"),
    )
    for path in paths:
        for suffix in ("", "-journal", "-wal", "-shm"):
            file = path.with_name(path.name + suffix)
            if file.is_symlink() or file.is_junction() or (file.exists() and file.stat().st_nlink > 1):
                raise ValueError(f"Historical scoring requires a local SQLite file: {file}")
    return paths


def collect_history(
    runtime: Path, market: Market, start: date, end: date, sectors: MarketSectors, *, include_bluesky: bool,
    clock: Callable[[], datetime] = utc_now, sleeper: Callable[[float], None] = sleep,
) -> HistoricalInputs:
    now = clock()
    if now.utcoffset() is None:
        raise ValueError("Historical capture clock must be timezone-aware")
    now = now.astimezone(timezone.utc)
    if start > end or end > now.date():
        raise ValueError("回溯日期须按顺序排列，且 --end 不得晚于当前 UTC 日期。")
    config = load_feed_registry()["US"]
    plan = requests(market, start, end, now, config, os.environ, include_bluesky=include_bluesky)
    tracked_symbols = frozenset(symbol for symbol, _ in sectors.by_symbol)
    rows = {"market_anchors": [], "gdelt_tone": [], "source_status": []}
    posts = []
    request_delays = {"gdelt": 5, "finnhub": 1.1}
    requested = set()
    for (source, first), group in groupby(plan, key=lambda item: (item.feed.platform, item.start)):
        output = _raw_path(runtime, market, source, first)
        raw = []
        for request in group:
            if source in request_delays and request.feed.url:
                if source in requested:
                    sleeper(request_delays[source])
                requested.add(source)
            for page, response in enumerate(request.feed.collect_responses(clock), start=1):
                reason = response.reason
                if reason is None:
                    try:
                        if source in {"yahoo", "cboe", "tencent"}:
                            rows["market_anchors"].extend(_anchor_rows(request, response, market))
                        elif source == "gdelt" and request.feed.source == "timelinetone":
                            rows["gdelt_tone"].extend(_tone_rows(request, response, market))
                        else:
                            posts.extend(post for post in _discussion(request, response, market, tracked_symbols)
                                         if request.start <= post.published_at.date() <= request.end)
                    except INVALID_DATA:
                        reason = "INVALID_HISTORICAL_RESPONSE"
                info = {
                    "market": market.value, "source": source, "request_start": request.start.isoformat(),
                    "request_end": request.end.isoformat(), "query_id": request.feed.source, "page": page,
                    "fetched_at": response.fetched_at.isoformat() if response.fetched_at else None,
                    "http_status": response.http_status, "reason": reason,
                }
                rows["source_status"].append(info)
                payload = _encode_response(response)
                payload.pop("available_at")
                raw.append({**payload, **info})
        document = {
            "schema_version": 1, "provenance": POST_HOC, "point_in_time_verified": 0, "market": market.value,
            "source": source, "request_start": first.isoformat(), "responses": raw,
        }
        atomic_replace_bytes(output, (json.dumps(document, ensure_ascii=True, allow_nan=False) + "\n").encode("utf-8"))

    unique = {}
    for post in sorted(posts, key=lambda item: (item.available_at, item.platform, item.post_id)):
        unique.setdefault((post.platform, post.post_id), post)
    for table, key in (
        ("market_anchors", ("market", "trading_date", "source", "symbol")),
        ("gdelt_tone", ("market", "period_at", "series")),
    ):
        # Keep the latest response and use the last row for duplicate keys within that response.
        ordered = sorted(rows[table], key=lambda row: datetime.fromisoformat(row["fetched_at"]))
        by_key = {tuple(row[field] for field in key): row for row in ordered}
        rows[table] = list(by_key.values())
    return HistoricalInputs(tuple(unique.values()), rows)
