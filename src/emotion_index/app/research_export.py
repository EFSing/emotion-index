"""Build point-in-time research tables from frozen live inputs without scoring."""

from __future__ import annotations

from datetime import date, datetime, time, timezone
from pathlib import Path
from typing import Iterator

from emotion_index.app.scoring import _deduplicate
from emotion_index.domain.market import Market, Sector
from emotion_index.domain.models import parse_utc_timestamp
from emotion_index.integrations.capture import market_local_date, utc_now
from emotion_index.integrations.frozen_anchors import load_market_anchors
from emotion_index.integrations.frozen_posts import (
    capture_dates, load_apewisdom_heat, load_market_config, load_market_posts, utc_date_span,
)
from emotion_index.integrations.research_export import (
    EXPORT_SCHEMA, publish_research, read_daily_summary, summary_dates,
)
from emotion_index.integrations.score_cache import ScoreCache, content_hash, normalize_text
from emotion_index.sources.filter import route_market_post

SUMMARY_FIELDS = (
    "post_count", "scored_post_count", "text_emotion_index", "euphoria_ratio", "panic_ratio",
    "volume_zscore_20d", "volume_flag", "volume_baseline_days", "composite_score",
)
SUMMARY_JSON_FIELDS = ("divergence_flags", "text_flags", "effective_weights", "missing_automatic_platforms")


def _daily_rows(summary: dict, fields: dict, cutoff: datetime) -> Iterator[tuple[str, dict]]:
    for sector in Sector:
        track = summary if sector is Sector.BROAD_MARKET else summary["sectors"][sector.value]
        anchor = track["market_anchor"]
        if anchor and parse_utc_timestamp(anchor["available_at"], "anchor available_at") > cutoff:
            raise ValueError("Daily summary contains an anchor after its cutoff")
        yield "daily_summary", {
            **fields, "sector": sector.value, "session": summary["session"], "window_start": summary["window_start"],
            "scoring_mode": summary["scoring_mode"],
            **{name: track[name] for name in SUMMARY_FIELDS},
            "anchor_score": anchor["anchor_score"] if anchor else None,
            "anchor_available_at": anchor["available_at"] if anchor else None,
            **{f"{name}_json": track[name] for name in SUMMARY_JSON_FIELDS},
            "status_flags_json": summary["status_flags"],
        }


def _live_rows(
    runtime: Path, market: Market, days: list[date], now: datetime, cache: ScoreCache,
) -> Iterator[tuple[str, dict]]:
    raw_market = runtime / "data" / "raw" / market.value
    weights, sectors = load_market_config(market)
    scored_keys = {}
    for day in days:
        summary = read_daily_summary(runtime, market, day)
        cutoff = min(now, datetime.combine(day, time.max, timezone.utc))
        start = datetime.combine(day, time.min, timezone.utc)
        if summary is not None:
            cutoff = parse_utc_timestamp(summary["cutoff_at"], "cutoff_at")
            start = parse_utc_timestamp(summary["window_start"], "window_start")
            if not start < cutoff <= now or max(cutoff.date(), market_local_date(market, cutoff)) < day:
                raise ValueError(f"Invalid point-in-time daily window for {market.value} {day}")
        if cutoff < start:
            continue
        fields = {"market": market.value, "trading_date": day.isoformat(), "cutoff_at": cutoff.isoformat()}
        if summary is not None:
            yield from _daily_rows(summary, fields, cutoff)

        load_days = utc_date_span(start.date(), cutoff.date())
        posts, _, _ = load_market_posts(
            raw_market, market, day, weights.platforms, sectors, days=load_days, window_start=start, cutoff_at=cutoff,
        )
        eligible = (
            post for post in _deduplicate(posts) if start <= post.published_at <= post.available_at <= cutoff
        )
        for post in eligible:
            key = content_hash(post.platform, normalize_text(post.text))
            if key not in scored_keys:
                versions = cache.versions(key)
                scored_keys[key] = bool(versions)
                for model_name, prompt_version, score in versions:
                    yield "scores", {
                        "market": market.value, "content_hash": key, "model_name": model_name,
                        "prompt_version": prompt_version, "polarity": score.polarity,
                        "emotion_state": score.emotion_state.value, "sector": score.sector.value,
                        "is_sarcasm": score.is_sarcasm, "confidence": score.confidence,
                        "reason_short": score.reason_short,
                    }
            yield "posts", {
                **fields, "platform": post.platform, "post_id": post.post_id, "author_id": post.author_id,
                "text": post.text, "tickers_json": post.tickers, "likes": post.likes, "replies": post.replies,
                "reposts": post.reposts, "native_sentiment": post.native_sentiment,
                "published_at": post.published_at.isoformat(), "available_at": post.available_at.isoformat(),
                "content_hash": key, "routed_sector": route_market_post(post, sectors).sector.value,
                "was_llm_scored": scored_keys[key],
                "exclude_from_market_index": int(post.exclude_from_market_index),
            }

        if summary is None or summary["session"] == "close":
            series, _, _, diagnostics = load_market_anchors(raw_market, market, day, cutoff)
            for item in series:
                bar = next((bar for bar in reversed(item.bars) if bar.trading_date == day), None)
                if bar is None:
                    continue
                source = "tencent" if market is Market.CN else "yahoo"
                if item.symbol == "^VIX":
                    source = diagnostics.get("vix_source", source)
                yield "market_anchors", {
                    **fields, "symbol": item.symbol, "source": source, "close": bar.close, "volume": bar.volume,
                    "available_at": item.available_at.isoformat(),
                }
        heat = load_apewisdom_heat(raw_market, load_days, cutoff, sectors, window_start=start)
        for ticker in heat["tickers"][:300]:
            yield "apewisdom_heat", {**fields, **ticker}


def export_research(
    market: Market, runtime: Path = Path(".runtime"), *, start: date | None = None, end: date | None = None,
    output_format: str = "sqlite",
) -> tuple[Path, ...]:
    if start is not None and end is not None and start > end:
        raise ValueError("--start 必须早于或等于 --end。")
    raw_market = runtime / "data" / "raw" / market.value
    known_days = capture_dates(raw_market) | summary_dates(runtime, market)
    days = sorted(day for day in known_days if (start is None or day >= start) and (end is None or day <= end))
    with ScoreCache(runtime / "cache" / "llm_scores.sqlite", read_only=True) as cache:
        rows = _live_rows(runtime, market, days, utc_now(), cache)
        return publish_research(runtime, market, f"emotion_research_{market.value}", EXPORT_SCHEMA, rows,
                                output_format=output_format)
