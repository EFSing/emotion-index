"""Decode provider bars and CNN scores from verified frozen snapshots."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from math import isfinite
from pathlib import Path

from emotion_index.domain.anchor import DailyBar, MarketSeries
from emotion_index.domain.market import Market, MarketAnchor
from emotion_index.domain.models import parse_utc_timestamp
from emotion_index.integrations.capture import (
    SNAPSHOT_ERRORS, exchange_utc_dates, iter_platform_snapshot_paths, load_frozen_snapshot, market_local_date,
)
from emotion_index.integrations.providers.cn_anchor import SYMBOLS as CN_SYMBOLS
from emotion_index.integrations.providers.us_anchor import SYMBOLS as US_SYMBOLS
from emotion_index.integrations.providers.us_anchor import cboe_vix_bars

INVALID_DATA = (ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError, RecursionError)


def _number(value: object) -> float:
    if type(value) not in {float, int, str}:
        raise ValueError("invalid numeric field")
    return float(value)


def yahoo_bars(document: dict) -> tuple[DailyBar, ...]:
    result = document["chart"]["result"][0]
    quote = result["indicators"]["quote"][0]
    by_day: dict[date, DailyBar] = {}
    volumes = quote.get("volume")
    if not isinstance(volumes, list) or len(volumes) != len(quote["close"]):
        volumes = [None] * len(quote["close"])
    for stamp, close, volume in zip(result["timestamp"], quote["close"], volumes, strict=True):
        if close is not None:
            volume = volume if type(volume) in {int, float} and isfinite(volume) and volume >= 0 else None
            bar = DailyBar(datetime.fromtimestamp(stamp, timezone.utc).date(), _number(close),
                           volume)
            by_day[bar.trading_date] = bar
    return tuple(by_day[day] for day in sorted(by_day))


def tencent_bars(document: dict, symbol: str) -> tuple[DailyBar, ...]:
    if document["code"] != 0:
        raise ValueError("Tencent anchor unavailable")
    series = document["data"][symbol]
    return tuple(
        DailyBar(date.fromisoformat(row[0]), _number(row[2]),
                 _number(row[5]) if len(row) > 5 and row[5] is not None else None)
        for row in (series.get("day") or series["qfqday"])
    )


def _market_series(symbol: str, observed_at: datetime, bars: tuple[DailyBar, ...]) -> MarketSeries:
    # Provider revisions for a session can appear more than once in the same response.
    by_day = {bar.trading_date: bar for bar in bars}
    return MarketSeries(symbol, observed_at, tuple(by_day[day] for day in sorted(by_day)))


def load_market_anchors(
    raw_market: Path, market: Market, day: date, cutoff_at: datetime | None,
) -> tuple[tuple[MarketSeries, ...], MarketAnchor | None, datetime | None, dict]:
    platform = "us_anchor" if market is Market.US else "cn_anchor"
    diagnostics = {
        "eligible_observations": [], "late_responses": 0, "invalid_responses": 0,
        "batches_loaded": 0, "batches_invalid": 0, "batches_late": 0,
    }
    responses = []
    latest = None
    for utc_day in exchange_utc_dates(market, day):
        identity = {"market": market.value, "platform": platform, "capture_date": utc_day.isoformat()}
        for path in iter_platform_snapshot_paths(raw_market, platform, utc_day):
            try:
                snapshot = load_frozen_snapshot(path, identity=identity)
            except SNAPSHOT_ERRORS:
                if utc_day == day:
                    diagnostics["batches_invalid"] += 1
                    diagnostics["invalid_responses"] += 1
                continue
            if market_local_date(market, snapshot.fetched_at) != day:
                continue
            if snapshot.is_late_batch(cutoff_at):
                diagnostics["batches_late"] += 1
                diagnostics["late_responses"] += sum(response.reason is None for response in snapshot.responses)
                continue
            diagnostics["batches_loaded"] += 1
            responses.extend(snapshot.responses)
            if snapshot.schema_version == 2 and any(response.reason is None for response in snapshot.responses):
                latest = max(latest or snapshot.fetched_at, snapshot.fetched_at)

    if not diagnostics["batches_loaded"]:
        status = "SNAPSHOT_MISSING"
        if diagnostics["batches_invalid"]:
            status = "SNAPSHOT_UNREADABLE_OR_INVALID"
        elif diagnostics["batches_late"]:
            status = "SNAPSHOT_AFTER_CUTOFF"
        return (), None, None, {**diagnostics, "status": status}

    series = {}
    cnn = None
    cboe_vix = None
    for response in sorted(responses, key=lambda item: item.fetched_at):
        if response.reason is not None:
            diagnostics["invalid_responses"] += 1
            continue
        if cutoff_at is not None and response.fetched_at > cutoff_at:
            diagnostics["late_responses"] += 1
            continue
        latest = max(latest or response.fetched_at, response.fetched_at)
        try:
            provider, _, symbol = response.source.partition(":")
            if market is Market.US and provider == "cnn_fear_and_greed":
                data = json.loads(response.body)["fear_and_greed"]
                if "timestamp" in data:
                    stamp = parse_utc_timestamp(data["timestamp"], "CNN timestamp")
                    if stamp > response.fetched_at or market_local_date(market, stamp) != day:
                        continue
                cnn = MarketAnchor(market, day, response.fetched_at, _number(data["score"]))
            elif market is Market.US and provider == "yahoo" and symbol in US_SYMBOLS:
                series[symbol] = MarketSeries(symbol, response.fetched_at, yahoo_bars(json.loads(response.body)))
            elif market is Market.US and provider == "cboe" and symbol == "^VIX":
                cboe_vix = _market_series(symbol, response.fetched_at, cboe_vix_bars(response.body))
            elif market is Market.CN and provider == "tencent" and symbol in CN_SYMBOLS:
                series[symbol] = _market_series(symbol, response.fetched_at,
                                                tencent_bars(json.loads(response.body), symbol))
        except (OSError, *INVALID_DATA):
            diagnostics["invalid_responses"] += 1

    if market is Market.US:
        yahoo_vix = series.get("^VIX")
        if yahoo_vix is not None and any(bar.trading_date == day for bar in yahoo_vix.bars):
            diagnostics["vix_source"] = "yahoo"
        elif cboe_vix is not None and any(bar.trading_date == day for bar in cboe_vix.bars):
            series["^VIX"] = cboe_vix
            diagnostics["vix_source"] = "cboe"
    diagnostics["eligible_observations"] = (
        (["cnn_fear_and_greed"] if cnn is not None else [])
        + sorted(symbol for symbol, item in series.items() if any(bar.trading_date == day for bar in item.bars))
    )
    return tuple(series.values()), cnn, latest, {**diagnostics, "status": "VERIFIED"}
