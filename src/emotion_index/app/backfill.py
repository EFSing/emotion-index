"""Orchestrate historical research with separate inputs and score storage."""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Iterator

from emotion_index.app.scoring import DEEPSEEK_MODE, _deepseek_scores
from emotion_index.domain.market import Market, MarketPost
from emotion_index.integrations.backfill import BACKFILL_SCHEMA, HistoricalInputs, backfill_cache_paths, collect_history
from emotion_index.integrations.deepseek_client import DeepSeekClient, configured_daily_limit
from emotion_index.integrations.frozen_posts import load_market_config
from emotion_index.integrations.research_export import publish_research
from emotion_index.integrations.score_cache import ScoreCache, content_hash, normalize_text
from emotion_index.sentiment.bilingual_lexicon import score_post
from emotion_index.sources.filter import route_market_post


def _historical_rows(
    inputs: HistoricalInputs, market: Market, posts: tuple[MarketPost, ...], runtime: Path,
    score_mode: str, max_posts_per_day: int, allow_peak: bool, client: DeepSeekClient | None,
) -> Iterator[tuple[str, dict]]:
    per_day = defaultdict(dict)
    keys = {}
    for item in sorted(posts, key=lambda item: (item.post.published_at, item.post.platform, item.post.post_id), reverse=True):
        post = item.post
        text = normalize_text(post.text)
        key = content_hash(post.platform, text)
        per_day[post.published_at.date()][key] = (post.platform, text)
        keys[item] = key
    selected = {
        day: dict(list(requests.items())[:max_posts_per_day]) for day, requests in per_day.items()
    }
    scores, unavailable, quota_skipped = {}, None, frozenset()
    if selected and score_mode == "deepseek":
        requests = {key: pair for day in sorted(selected, reverse=True) for key, pair in selected[day].items()}
        daily_limit = configured_daily_limit()
        quota_path, score_path = backfill_cache_paths(runtime, market)
        with ScoreCache(score_path) as cache, ScoreCache(quota_path, submission_namespace=":backfill") as quota:
            scores, _, _, unavailable, quota_skipped = _deepseek_scores(
                cache, client or DeepSeekClient(), market, requests, daily_limit, allow_peak, quota_cache=quota,
            )

    for table, rows in inputs.rows.items():
        yield from ((table, row) for row in rows)
    for item in posts:
        post = item.post
        day = post.published_at.date()
        key = keys[item]
        score, mode, reason = None, "NONE", None
        if score_mode != "none" and key in selected[day]:
            if key in scores:
                score, mode = scores[key].for_post(item), DEEPSEEK_MODE
            elif key not in quota_skipped:
                score = score_post(item)
                mode = "DEGRADED_LEXICON" if score_mode == "deepseek" else "LEXICON"
            if score_mode == "deepseek" and key not in scores:
                reason = unavailable
        yield "posts", {
            "market": market.value, "research_date": day.isoformat(), "source": post.platform,
            "post_id": post.post_id, "author_id": post.author_id, "text": post.text, "tickers_json": post.tickers,
            "source_timestamp": post.published_at.isoformat(), "fetched_at": post.available_at.isoformat(),
            "timestamp_kind": "FIRST_SEEN" if post.platform == "gdelt" else "PUBLISHED",
            "likes": post.likes, "replies": post.replies, "reposts": post.reposts,
            "routed_sector": item.sector.value, "content_hash": key, "scoring_mode": mode,
            "polarity": score.polarity if score else None,
            "emotion_state": score.emotion_state.value if score else None,
            "sector": score.sector.value if score and score.sector else None,
            "is_sarcasm": score.is_sarcasm if score else None, "confidence": score.confidence if score else None,
            "reason_short": score.reason_short if score else None, "fallback_reason": reason,
        }


def backfill_history(
    market: Market, runtime: Path = Path(".runtime"), *, start: date, end: date, score_mode: str = "lexicon",
    max_posts_per_day: int = 100, allow_peak: bool = False, include_bluesky: bool = False,
    client: DeepSeekClient | None = None,
) -> tuple[Path, ...]:
    if score_mode not in {"none", "lexicon", "deepseek"}:
        raise ValueError("未知的 --score-mode。")
    if type(max_posts_per_day) is not int or max_posts_per_day < 1:
        raise ValueError("--max-posts-per-day 必须为正整数。")
    if include_bluesky and market is not Market.US:
        raise ValueError("--include-bluesky 仅支持 US 市场。")
    _, sectors = load_market_config(market)
    inputs = collect_history(runtime, market, start, end, sectors, include_bluesky=include_bluesky)
    posts = tuple(route_market_post(post, sectors) for post in inputs.posts)
    rows = _historical_rows(inputs, market, posts, runtime, score_mode, max_posts_per_day, allow_peak, client)
    return publish_research(runtime, market, f"backfill_{start}_{end}", BACKFILL_SCHEMA, rows, post_hoc=True)
