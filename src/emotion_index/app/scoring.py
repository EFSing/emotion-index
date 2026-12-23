"""Orchestrate point-in-time scoring from PR-2 snapshots."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

from emotion_index.domain.market import Market, MarketPost, MarketSourceAudit, MarketWeights, PostSentiment, Sector
from emotion_index.domain.models import ObservationWindow, SocialPost
from emotion_index.integrations.capture import exchange_utc_dates, market_local_date, market_session_utc_bounds, utc_now
from emotion_index.integrations.deepseek_client import (
    DEFAULT_DAILY_LIMIT, DEFAULT_DYNAMIC_SCORING_BUDGET, MAX_BATCH_SIZE, MIN_BATCH_SIZE, MODEL_NAME, PROMPT_VERSION,
    DeepSeekClient, DeepSeekScore, DeepSeekUnavailable, configured_daily_limit, configured_dynamic_scoring_budget,
)
from emotion_index.integrations.frozen_posts import (
    latest_capture_date, load_apewisdom_heat, load_market_config, load_market_posts, utc_date_span,
)
from emotion_index.integrations.score_cache import ScoreCache, content_hash, normalize_text
from emotion_index.research.consensus import canonicalize_consensus_ticker
from emotion_index.sentiment.bilingual_lexicon import MODEL_NAME as LEXICON_MODEL
from emotion_index.sentiment.bilingual_lexicon import SCORING_MODE as LEXICON_MODE
from emotion_index.sentiment.bilingual_lexicon import score_post
from emotion_index.sentiment.scorer import post_engagement_weight
from emotion_index.sources.filter import route_market_post, select_market_posts

DEEPSEEK_MODE = "DEEPSEEK"
QUOTA_UNAVAILABLE = "DEEPSEEK_DAILY_QUOTA_EXHAUSTED_OR_ALREADY_SUBMITTED"
SECTOR_SLOTS_AT_DEFAULT_LIMIT = 35
DYNAMIC_MAX_TICKERS = 30
DYNAMIC_MAX_PER_TICKER = 12


def _canonical_post_tickers(item: MarketPost) -> tuple[str, ...]:
    seen: list[str] = []
    seen_set: set[str] = set()
    for raw_ticker in item.post.tickers:
        pair = canonicalize_consensus_ticker(item.market, raw_ticker)
        if pair is None or pair[0] in seen_set:
            continue
        seen_set.add(pair[0])
        seen.append(pair[0])
    return tuple(seen)


def _select_dynamic_round_robin(
    posts: tuple[MarketPost, ...],
    budget: int,
    *,
    max_tickers: int = DYNAMIC_MAX_TICKERS,
    max_per_ticker: int = DYNAMIC_MAX_PER_TICKER,
) -> tuple[MarketPost, ...]:
    """Select consensus-budget posts round-robin across canonical hot tickers.

    Prioritizes single-ticker posts within each ticker bucket to reduce cross-talk,
    covers up to max_tickers hottest tickers with at most max_per_ticker each in pass 1,
    and fills any remaining budget round-robin across all tickers in pass 2.
    """
    if budget <= 0 or not posts:
        return ()
    annotated = [(item, _canonical_post_tickers(item)) for item in posts]

    def _item_sort_key(entry: tuple[MarketPost, tuple[str, ...]]) -> tuple[int, float, float, str, str]:
        item, canon = entry
        return (0 if len(canon) == 1 else 1, *_rank_key(item))

    annotated.sort(key=_item_sort_key)
    if len(annotated) <= budget:
        return tuple(item for item, _ in annotated)

    by_ticker: dict[str, list[MarketPost]] = {}
    for item, canon in annotated:
        keys = canon if canon else ("_OTHER",)
        for ticker in keys:
            by_ticker.setdefault(ticker, []).append(item)

    # Order tickers by total candidate post count desc, then ticker asc
    ticker_order = sorted(by_ticker, key=lambda t: (-len(by_ticker[t]), t))
    primary_tickers = ticker_order[:max_tickers] if max_tickers > 0 else ticker_order

    chosen: list[MarketPost] = []
    chosen_set: set[MarketPost] = set()
    picked_per_ticker: dict[str, int] = {t: 0 for t in ticker_order}
    cursor_per_ticker: dict[str, int] = {t: 0 for t in ticker_order}

    def _next_unselected(ticker: str) -> MarketPost | None:
        bucket = by_ticker[ticker]
        idx = cursor_per_ticker[ticker]
        while idx < len(bucket):
            cand = bucket[idx]
            idx += 1
            if cand not in chosen_set:
                cursor_per_ticker[ticker] = idx
                return cand
        cursor_per_ticker[ticker] = idx
        return None

    # Pass 1: evenly cover top hot tickers with per-ticker cap
    while len(chosen) < budget:
        added_any = False
        for ticker in primary_tickers:
            if max_per_ticker > 0 and picked_per_ticker[ticker] >= max_per_ticker:
                continue
            cand = _next_unselected(ticker)
            if cand is not None:
                chosen.append(cand)
                chosen_set.add(cand)
                picked_per_ticker[ticker] += 1
                added_any = True
                if len(chosen) >= budget:
                    break
        if not added_any:
            break

    # Pass 2: fill any remaining budget round-robin across all tickers without cap
    while len(chosen) < budget:
        added_any = False
        for ticker in ticker_order:
            cand = _next_unselected(ticker)
            if cand is not None:
                chosen.append(cand)
                chosen_set.add(cand)
                picked_per_ticker[ticker] += 1
                added_any = True
                if len(chosen) >= budget:
                    break
        if not added_any:
            break

    return tuple(chosen)


def _rank_key(item: MarketPost) -> tuple[float, float, str, str]:
    return (
        -post_engagement_weight(item.post),
        -item.post.published_at.timestamp(),
        item.post.platform,
        item.post.post_id,
    )


def _active_platform_weights(platforms: set[str], weights: MarketWeights) -> dict[str, float]:
    automatic = [(name, weight) for name, weight in weights.automatic if name in platforms]
    auto_total = sum(weight for _, weight in automatic)
    has_xhs = "xhs" in platforms
    auto_share = 1.0 - weights.xhs_weight if has_xhs else 1.0
    effective = {name: weight / auto_total * auto_share for name, weight in automatic} if auto_total else {}
    if has_xhs:
        effective["xhs"] = weights.xhs_weight if automatic else 1.0
    return effective


def _select_by_platform(
    posts: tuple[MarketPost, ...], weights: MarketWeights, limit: int,
) -> tuple[MarketPost, ...]:
    """Allocate slots by largest remainder, redistributing any unavailable slots."""
    if not limit:
        return ()
    if len(posts) <= limit:
        return tuple(sorted(posts, key=_rank_key))

    groups: dict[str, list[MarketPost]] = {}
    for item in posts:
        groups.setdefault(item.post.platform.lower(), []).append(item)
    for items in groups.values():
        items.sort(key=_rank_key)

    active = _active_platform_weights(set(groups), weights)
    quotas = {platform: 0 for platform in groups}
    remaining = limit
    while remaining:
        total_weight = sum(active.values())
        exact = {platform: remaining * weight / total_weight for platform, weight in active.items()}
        saturated = [platform for platform in active if len(groups[platform]) <= exact[platform]]
        if saturated:
            for platform in saturated:
                quotas[platform] = len(groups[platform])
                remaining -= quotas[platform]
                del active[platform]
            continue

        for platform in active:
            quotas[platform] = int(exact[platform])
        order = sorted(
            active,
            key=lambda platform: (
                -(exact[platform] - quotas[platform]),
                -active[platform],
                _rank_key(groups[platform][quotas[platform]]),
            ),
        )
        for platform in order[:remaining - sum(quotas[platform] for platform in active)]:
            quotas[platform] += 1
        break

    chosen = [item for platform, count in quotas.items() for item in groups[platform][:count]]
    return tuple(sorted(chosen, key=_rank_key))


def _select_top_posts(
    posts: tuple[MarketPost, ...], weights: MarketWeights, daily_limit: int,
) -> tuple[MarketPost, ...]:
    if len(posts) <= daily_limit:
        return tuple(sorted(posts, key=_rank_key))

    by_sector: dict[Sector, list[MarketPost]] = {}
    for item in posts:
        if item.sector is not Sector.BROAD_MARKET:
            by_sector.setdefault(item.sector, []).append(item)

    sector_slots = max(1, daily_limit * SECTOR_SLOTS_AT_DEFAULT_LIMIT // DEFAULT_DAILY_LIMIT)
    reserved = []
    # With fewer slots than active styles, give the scarcest styles priority.
    for _, items in sorted(by_sector.items(), key=lambda group: (len(group[1]), group[0].value)):
        count = min(sector_slots, daily_limit - len(reserved))
        if not count:
            break
        reserved.extend(_select_by_platform(tuple(items), weights, count))

    reserved_set = set(reserved)
    remaining = tuple(item for item in posts if item not in reserved_set)
    return (*reserved, *_select_by_platform(remaining, weights, daily_limit - len(reserved)))


def _deduplicate(posts: tuple[SocialPost, ...]) -> tuple[SocialPost, ...]:
    by_identity = {}
    for post in sorted(posts, key=lambda post: post.available_at):
        by_identity.setdefault((post.platform, post.post_id), post)
    return tuple(by_identity.values())


def _batch_sizes(count: int) -> Iterator[int]:
    """Use 20–30 items when possible, with a short tail only when needed."""
    batch_count = (count + MAX_BATCH_SIZE - 1) // MAX_BATCH_SIZE
    for remaining_batches in range(batch_count, 0, -1):
        size = max(MIN_BATCH_SIZE, (count + remaining_batches - 1) // remaining_batches)
        size = min(size, count)
        yield size
        count -= size


def _deepseek_scores(
    cache: ScoreCache, client: DeepSeekClient, market: Market, requests: dict[str, tuple[str, str]],
    daily_limit: int, allow_peak: bool, *, quota_cache: ScoreCache | None = None,
) -> tuple[dict[str, DeepSeekScore], frozenset[str], int, str | None, frozenset[str]]:
    accounting = quota_cache if quota_cache is not None else cache
    scores = {}
    for key in requests:
        score = cache.get(key)
        if score is not None:
            scores[key] = score
    cache_hits = set(scores)
    misses = tuple(key for key in requests if key not in scores)
    if not misses:
        return scores, frozenset(cache_hits), 0, None, frozenset()

    offset = 0
    submitted = 0
    unavailable = None
    try:
        client.request_day(allow_peak=allow_peak)
        client.require_api_key()
        for size in _batch_sizes(len(misses)):
            batch = misses[offset:offset + size]
            offset += size
            day = client.request_day(allow_peak=allow_peak)
            claimed = accounting.reserve(market, day, batch, daily_limit)
            if claimed:
                submitted += len(claimed)
                result = client.score_batch(
                    tuple(requests[key] for key in claimed), allow_peak=allow_peak, reserved_day=day,
                )
                cache.store(dict(zip(claimed, result, strict=True)))
                scores.update(zip(claimed, result, strict=True))
    except DeepSeekUnavailable as error:
        unavailable = str(error)
    # Another worker may have cached a score while this run was processing its own batches.
    for key in misses:
        if key not in scores:
            score = cache.get(key)
            if score is not None:
                scores[key] = score
                cache_hits.add(key)
    quota_skipped = frozenset()
    if len(scores) < len(requests) and unavailable is None:
        unavailable = QUOTA_UNAVAILABLE
        # Keep the fallback for prior attempts, but leave texts skipped by the cap unscored.
        quota_skipped = frozenset(requests.keys() - scores.keys() - accounting.submitted_keys(day))
    return scores, frozenset(cache_hits), submitted, unavailable, quota_skipped


@dataclass(frozen=True)
class ScoreRun:
    audit: MarketSourceAudit
    weights: MarketWeights
    sentiments: tuple[PostSentiment, ...]
    document: dict
    consensus_sentiments: tuple[PostSentiment, ...] = ()


def collect_market_scores(
    market: Market, runtime: Path = Path(".runtime"), *, capture_date: date | None = None,
    cutoff_at: datetime | None = None, window_start: datetime | None = None,
    daily_limit: int | None = None, allow_peak: bool = False,
    client: DeepSeekClient | None = None, latest_observation: datetime | None = None,
    session: str = "capture", dynamic_scoring_budget: int | None = None,
) -> ScoreRun:
    if daily_limit is None:
        daily_limit = configured_daily_limit()
    if type(daily_limit) is not int or daily_limit <= 0:
        raise ValueError("--daily-limit 必须为正整数。")
    if dynamic_scoring_budget is None:
        dynamic_scoring_budget = configured_dynamic_scoring_budget()
    if type(dynamic_scoring_budget) is not int or dynamic_scoring_budget < 0:
        raise ValueError("dynamic_scoring_budget 必须为非负整数。")
    weights, sectors = load_market_config(market)
    raw_market = runtime / "data" / "raw" / market.value
    day = capture_date or latest_capture_date(raw_market)
    now = utc_now()
    if day > max(now.date(), market_local_date(market, now)):
        raise ValueError("--capture-date 晚于当前 UTC 日期及交易所本地日期。")
    if cutoff_at is None:
        session_start, session_end = market_session_utc_bounds(market, day)
        probe_cutoff = min(now, session_end)
        probe_days = tuple(utc_day for utc_day in exchange_utc_dates(market, day) if utc_day <= now.date())
        _, latest, _ = load_market_posts(
            raw_market, market, day, weights.platforms, sectors,
            days=probe_days, window_start=session_start, cutoff_at=probe_cutoff,
        )
        observed = [stamp for stamp in (latest, latest_observation)
                    if stamp is not None and session_start <= stamp <= probe_cutoff]
        cutoff_at = max(observed, default=probe_cutoff)
    if cutoff_at.utcoffset() is None or cutoff_at > now:
        raise ValueError("--cutoff-at 必须带时区且不得晚于当前时间。")
    if window_start is None:
        window_start = cutoff_at - timedelta(days=1)
    window = ObservationWindow(
        f"{market.value}-{day.isoformat()}", market.value, day.isoformat(), session,
        window_start, cutoff_at, tuple(sorted(weights.platforms)),
    )
    load_days = utc_date_span(window_start.astimezone(timezone.utc).date(), cutoff_at.astimezone(timezone.utc).date())
    posts, _, sources = load_market_posts(
        raw_market, market, day, weights.platforms, sectors,
        days=load_days, window_start=window_start, cutoff_at=cutoff_at,
    )
    unique_posts = _deduplicate(posts)
    audit = select_market_posts(window, tuple(route_market_post(post, sectors) for post in unique_posts), weights)
    main_eligible = tuple(item for item in audit.eligible_posts if not item.post.exclude_from_market_index)
    dynamic_eligible = tuple(item for item in audit.eligible_posts if item.post.exclude_from_market_index)

    groups: dict[str, list[MarketPost]] = {}
    for item in main_eligible:
        key = content_hash(item.post.platform, normalize_text(item.post.text))
        groups.setdefault(key, []).append(item)
    representative_keys = {
        min(items, key=lambda item: (item.post.available_at, _rank_key(item))): key
        for key, items in groups.items()
    }
    chosen = _select_top_posts(tuple(representative_keys), weights, daily_limit)
    requests = {
        representative_keys[item]: (item.post.platform, normalize_text(item.post.text))
        for item in chosen
    }
    chosen_keys = set(requests)

    # Independent consensus budget pool: two-stage dynamic fetches + unselected main-pool posts with tickers.
    extra_main_eligible = tuple(
        item for item in main_eligible
        if item.post.tickers
        and content_hash(item.post.platform, normalize_text(item.post.text)) not in chosen_keys
    )
    dyn_groups: dict[str, list[MarketPost]] = {}
    for item in (*dynamic_eligible, *extra_main_eligible):
        key = content_hash(item.post.platform, normalize_text(item.post.text))
        dyn_groups.setdefault(key, []).append(item)
    dyn_rep_keys = {
        min(items, key=lambda item: (item.post.available_at, _rank_key(item))): key
        for key, items in dyn_groups.items()
    }
    # Skip content hashes already requested in the main pool so we never double-spend budget.
    dyn_unscored_reps = tuple(item for item, key in dyn_rep_keys.items() if key not in chosen_keys)
    dyn_chosen = _select_dynamic_round_robin(dyn_unscored_reps, dynamic_scoring_budget)
    dyn_requests = {
        dyn_rep_keys[item]: (item.post.platform, normalize_text(item.post.text))
        for item in dyn_chosen
    }

    scores, cache_hits, submitted, unavailable, quota_skipped = {}, frozenset(), 0, None, frozenset()
    dyn_scores, dyn_cache_hits, dyn_submitted, dyn_quota_skipped = {}, frozenset(), 0, frozenset()
    ds_client = client or DeepSeekClient()
    if requests or dyn_requests:
        with ScoreCache(runtime / "cache" / "llm_scores.sqlite") as cache:
            if requests:
                scores, cache_hits, submitted, unavailable, quota_skipped = _deepseek_scores(
                    cache, ds_client, market, requests, daily_limit, allow_peak,
                )
            if dyn_requests:
                dyn_scores, dyn_cache_hits, dyn_submitted, _, dyn_quota_skipped = _deepseek_scores(
                    cache, ds_client, market, dyn_requests, daily_limit + dynamic_scoring_budget, allow_peak,
                )

    records = []
    sentiments = []
    for representative in chosen:
        key = representative_keys[representative]
        if key in quota_skipped:
            continue
        score = scores.get(key)
        result = score.for_post(representative) if score is not None else score_post(representative)
        for item in groups[key]:
            sentiment = replace(result, market_post=item, sector=score.sector if score is not None else item.sector)
            sentiments.append(sentiment)
            records.append({
                "platform": item.post.platform, "post_id": item.post.post_id,
                "published_at": item.post.published_at.isoformat(), "available_at": item.post.available_at.isoformat(),
                "native_sentiment": item.post.native_sentiment,
                "routed_sector": item.sector.value,
                "scoring_mode": DEEPSEEK_MODE if score is not None else LEXICON_MODE,
                "cache_hit": key in cache_hits, "polarity": sentiment.polarity,
                "emotion_state": sentiment.emotion_state.value,
                "sector": sentiment.sector.value if sentiment.sector is not None else None,
                "is_sarcasm": sentiment.is_sarcasm, "confidence": sentiment.confidence,
                "reason_short": sentiment.reason_short,
            })

    # Strictly isolated from `sentiments` so extra-budget scores NEVER enter main/sector index aggregation.
    dyn_records = []
    consensus_sentiments = []
    for representative in dyn_chosen:
        key = dyn_rep_keys[representative]
        if key in dyn_quota_skipped:
            continue
        score = dyn_scores.get(key) or scores.get(key)
        result = score.for_post(representative) if score is not None else score_post(representative)
        for item in dyn_groups[key]:
            sentiment = replace(result, market_post=item, sector=score.sector if score is not None else item.sector)
            consensus_sentiments.append(sentiment)
            dyn_records.append({
                "platform": item.post.platform, "post_id": item.post.post_id,
                "published_at": item.post.published_at.isoformat(), "available_at": item.post.available_at.isoformat(),
                "native_sentiment": item.post.native_sentiment,
                "routed_sector": item.sector.value,
                "scoring_mode": DEEPSEEK_MODE if score is not None else LEXICON_MODE,
                "cache_hit": key in dyn_cache_hits or key in cache_hits,
                "polarity": sentiment.polarity,
                "emotion_state": sentiment.emotion_state.value,
                "sector": sentiment.sector.value if sentiment.sector is not None else None,
                "is_sarcasm": sentiment.is_sarcasm, "confidence": sentiment.confidence,
                "reason_short": sentiment.reason_short,
                "exclude_from_market_index": True,
            })

    # Dynamic-fetched posts whose content_hash overlapped a main-pool post reuse its score for consensus only.
    for representative, key in dyn_rep_keys.items():
        if key not in chosen_keys or key in quota_skipped:
            continue
        score = scores.get(key)
        result = score.for_post(representative) if score is not None else score_post(representative)
        for item in dyn_groups[key]:
            consensus_sentiments.append(
                replace(result, market_post=item, sector=score.sector if score is not None else item.sector)
            )

    degraded = sum(record["scoring_mode"] == LEXICON_MODE for record in records)
    mode = LEXICON_MODE if degraded else DEEPSEEK_MODE if records else "NO_POSTS"
    pre_routes = Counter(item.sector for item in main_eligible)
    native_tags = Counter(item.post.native_sentiment for item in main_eligible)
    document = {
        "schema_version": 1, "market": market.value, "capture_date": day.isoformat(),
        "window_start": window.window_start.isoformat(), "cutoff_at": window.cutoff_at.isoformat(),
        "scoring_mode": mode, "scores": [*records, *dyn_records],
        "audit": {
            "scoring_mode": mode, "model_name": MODEL_NAME, "prompt_version": PROMPT_VERSION,
            "lexicon_model": LEXICON_MODEL if degraded else None,
            "fallback_reason": unavailable, "daily_limit": daily_limit, "eligible_posts": len(main_eligible),
            "alert_flags": ["DEEPSEEK_FALLBACK"] if degraded and unavailable != QUOTA_UNAVAILABLE else [],
            "allow_peak": allow_peak,
            "selected_posts": len(records), "unselected_posts": len(main_eligible) - len(records),
            "cache_hits": sum(record["cache_hit"] for record in records), "submitted_texts": submitted,
            "degraded_posts": degraded, "late_unavailable_count": audit.late_unavailable_count,
            "out_of_window_count": audit.out_of_window_count, "duplicate_posts": len(posts) - len(unique_posts),
            "sector_pre_routed_counts": {sector.value: pre_routes[sector] for sector in Sector},
            "deduplicated_same_text_count": len(main_eligible) - len(groups),
            "native_sentiment_counts": {tag: native_tags[tag] for tag in ("BULLISH", "BEARISH")},
            "dynamic_eligible_posts": len(dynamic_eligible) + len(extra_main_eligible),
            "dynamic_fetched_eligible_posts": len(dynamic_eligible),
            "extra_main_eligible_posts": len(extra_main_eligible),
            "dynamic_selected_posts": len(dyn_records),
            "dynamic_submitted_texts": dyn_submitted,
            "dynamic_scoring_budget": dynamic_scoring_budget,
            "sources": sources,
            "apewisdom_heat": load_apewisdom_heat(
                raw_market, load_days, cutoff_at, sectors, window_start=window.window_start,
            ),
        },
    }
    return ScoreRun(audit, weights, tuple(sentiments), document, tuple(consensus_sentiments))


def score_market(
    market: Market, runtime: Path = Path(".runtime"), *, capture_date: date | None = None,
    cutoff_at: datetime | None = None, window_start: datetime | None = None,
    daily_limit: int | None = None, allow_peak: bool = False,
    client: DeepSeekClient | None = None,
) -> dict:
    return collect_market_scores(
        market, runtime, capture_date=capture_date, cutoff_at=cutoff_at, window_start=window_start,
        daily_limit=daily_limit, allow_peak=allow_peak, client=client,
    ).document
