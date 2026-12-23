"""Source-weighted text sentiment from eligible, independently scored posts."""

from __future__ import annotations

from datetime import date, datetime
from math import fsum, tanh
from statistics import fmean
from typing import Callable

from emotion_index.domain.market import (
    CalibrationStatus,
    DirectionBreakdown,
    EmotionState,
    Market,
    MarketPost,
    MarketSourceAudit,
    MarketTextSnapshot,
    MarketWeights,
    PlatformCalibration,
    PlatformPolarityObservation,
    PostSentiment,
    Sector,
    TextEmotion,
    TextFlag,
)
from emotion_index.sentiment.scorer import post_engagement_weight

TEXT_TANH_K = 2.5
CALIBRATION_MIN_DAYS = 5
CALIBRATION_WINDOW_DAYS = 20


def polarity_to_index(polarity: float) -> float:
    """Map weighted polarity in [-1, 1] to [0, 100] with smooth tanh(2.5) expansion."""
    clamped = max(-1.0, min(1.0, polarity))
    return 50.0 + 50.0 * tanh(TEXT_TANH_K * clamped)


def compute_peer_calibrations(
    market: Market,
    trading_date: date,
    cutoff_at: datetime,
    weights: MarketWeights,
    history: tuple[PlatformPolarityObservation, ...] = (),
) -> dict[str, tuple[CalibrationStatus, int, float | None]]:
    """Compute strict point-in-time (d < t) peer-relative rolling offsets for calibrated platforms."""
    if not weights.peer_calibrated_platforms:
        return {}

    by_day: dict[date, dict[str, float]] = {}
    for item in history:
        if item.market != market or item.trading_date >= trading_date or item.available_at > cutoff_at:
            continue
        if item.trading_date in by_day:
            raise ValueError(f"Duplicate platform polarity observation: {market.value}/{item.trading_date}")
        by_day[item.trading_date] = dict(item.source_polarities)

    recent_days = sorted(by_day)[-CALIBRATION_WINDOW_DAYS:]
    calibrations: dict[str, tuple[CalibrationStatus, int, float | None]] = {}
    for target in weights.peer_calibrated_platforms:
        diffs: list[float] = []
        for day in recent_days:
            day_polarities = by_day[day]
            if target not in day_polarities:
                continue
            peers = [
                (platform, weight)
                for platform, weight in weights.automatic
                if platform != target and platform in day_polarities
            ]
            if not peers:
                continue
            peer_weighted = fmean(
                (day_polarities[platform] for platform, _ in peers),
                weights=(weight for _, weight in peers),
            )
            diffs.append(day_polarities[target] - peer_weighted)

        if len(diffs) >= CALIBRATION_MIN_DAYS:
            calibrations[target] = (CalibrationStatus.CALIBRATED, len(diffs), fmean(diffs))
        else:
            calibrations[target] = (CalibrationStatus.WARMUP_EXCLUDED, len(diffs), None)
    return calibrations


def compute_direction_breakdown(states: list[EmotionState]) -> DirectionBreakdown:
    scored_count = len(states)
    if scored_count == 0:
        return DirectionBreakdown()
    bullish = states.count(EmotionState.EUPHORIA_FOMO) + states.count(EmotionState.OPTIMISTIC)
    neutral = states.count(EmotionState.NEUTRAL)
    bearish = states.count(EmotionState.ANXIOUS) + states.count(EmotionState.PANIC_CAPITULATION)
    if neutral == 0:
        bullish_ratio = round(bullish / scored_count, 4)
        bearish_ratio = round(max(0.0, 1.0 - bullish_ratio), 4)
        neutral_ratio = 0.0
    else:
        bullish_ratio = round(bullish / scored_count, 4)
        bearish_ratio = round(bearish / scored_count, 4)
        neutral_ratio = round(max(0.0, 1.0 - bullish_ratio - bearish_ratio), 4)
    directional_count = bullish + bearish
    directional_bull_ratio = round(bullish / directional_count, 4) if directional_count > 0 else None
    return DirectionBreakdown(
        scored_count=scored_count,
        bullish_count=bullish,
        neutral_count=neutral,
        bearish_count=bearish,
        bullish_ratio=bullish_ratio,
        neutral_ratio=neutral_ratio,
        bearish_ratio=bearish_ratio,
        directional_count=directional_count,
        directional_bull_ratio=directional_bull_ratio,
    )


def _summarize_text(
    sector: Sector,
    posts: tuple[MarketPost, ...],
    scores: dict[MarketPost, PostSentiment],
    weights: MarketWeights,
    calibrations: dict[str, tuple[CalibrationStatus, int, float | None]],
) -> TextEmotion:
    by_platform: dict[str, list[PostSentiment]] = {}
    states: list[EmotionState] = []
    for item in posts:
        score = scores.get(item)
        if score is not None:
            by_platform.setdefault(item.post.platform.lower(), []).append(score)
            states.append(score.emotion_state)

    raw_polarities = {
        platform: fmean(
            (score.polarity for score in platform_scores),
            weights=(post_engagement_weight(score.market_post.post) for score in platform_scores),
        )
        for platform, platform_scores in by_platform.items()
    }

    excluded = {
        platform
        for platform, (status, _, _) in calibrations.items()
        if status is CalibrationStatus.WARMUP_EXCLUDED
    }
    used_polarities = dict(raw_polarities)
    calibration_records: list[PlatformCalibration] = []
    for platform in weights.peer_calibrated_platforms:
        status, window_days, offset = calibrations[platform]
        raw_value = raw_polarities.get(platform)
        calibrated_value = None
        if status is CalibrationStatus.CALIBRATED and offset is not None and raw_value is not None:
            calibrated_value = max(-1.0, min(1.0, raw_value - offset))
            used_polarities[platform] = calibrated_value
        calibration_records.append(
            PlatformCalibration(
                platform=platform,
                status=status,
                window_days=window_days,
                offset_polarity=offset,
                offset_points=(offset * 50.0 if offset is not None else None),
                raw_polarity=raw_value,
                calibrated_polarity=calibrated_value,
            )
        )

    automatic = tuple(
        (platform, weight)
        for platform, weight in weights.automatic
        if platform in by_platform and platform not in excluded
    )
    xhs_scored = "xhs" in by_platform
    automatic_total = fsum(weight for _, weight in automatic)
    automatic_share = 1.0 - weights.xhs_weight if xhs_scored else 1.0
    effective = tuple(
        (platform, weight / automatic_total * automatic_share) for platform, weight in automatic
    )
    if xhs_scored:
        effective += (("xhs", weights.xhs_weight if automatic else 1.0),)

    flags = ()
    if not any(item.post.platform.lower() == "xhs" for item in posts):
        flags = (TextFlag.XHS_NOT_PROVIDED,)
    elif not xhs_scored:
        flags = (TextFlag.XHS_NOT_SCORED,)

    index = None
    if effective:
        weighted_polarity = fmean(
            (used_polarities[platform] for platform, _ in effective),
            weights=(weight for _, weight in effective),
        )
        index = polarity_to_index(weighted_polarity)

    count = len(states)
    return TextEmotion(
        sector=sector,
        post_count=len(posts),
        scored_post_count=count,
        text_emotion_index=index,
        euphoria_ratio=states.count(EmotionState.EUPHORIA_FOMO) / count if count else None,
        panic_ratio=states.count(EmotionState.PANIC_CAPITULATION) / count if count else None,
        effective_weights=effective,
        missing_automatic_platforms=tuple(
            platform for platform, _ in weights.automatic if platform not in by_platform
        ),
        flags=flags,
        source_polarities=tuple(sorted(raw_polarities.items())),
        platform_calibrations=tuple(calibration_records),
        direction_breakdown=compute_direction_breakdown(states),
    )


def _effective_sector(item: MarketPost, eligible_scores: dict[MarketPost, PostSentiment]) -> Sector:
    score = eligible_scores.get(item)
    if score is not None and score.sector is not None:
        return score.sector
    return item.sector


def aggregate_market_text(
    audit: MarketSourceAudit,
    scores: tuple[PostSentiment, ...],
    weights: MarketWeights,
    *,
    platform_history: tuple[PlatformPolarityObservation, ...] = (),
    sector_scores: tuple[PostSentiment, ...] | None = None,
    sector_router: Callable[[MarketPost, PostSentiment | None], Sector] | None = None,
) -> MarketTextSnapshot:
    """Aggregate eligible posts for the market (strictly isolated) and four style buckets.

    BROAD_MARKET always uses only ``main_posts`` (``not exclude_from_market_index``) and
    ``scores`` so dynamic sector routing and extra-budget consensus scores produce strictly
    zero numerical drift on the headline market index.
    """
    if audit.market != weights.market:
        raise ValueError("weights must belong to the observation market")
    platforms = weights.platforms
    if any(item.post.platform.lower() not in platforms for item in audit.eligible_posts):
        raise ValueError("eligible posts must use configured platforms")

    main_posts = tuple(
        item for item in audit.eligible_posts if not item.post.exclude_from_market_index
    )
    eligible = set(main_posts)
    eligible_scores: dict[MarketPost, PostSentiment] = {}
    for score in scores:
        item = score.market_post
        if item in eligible:
            if item in eligible_scores:
                raise ValueError(f"Duplicate score for {item.post.platform}:{item.post.post_id}")
            eligible_scores[item] = score

    trading_date = date.fromisoformat(audit.window.trading_date)
    calibrations = compute_peer_calibrations(
        audit.market, trading_date, audit.window.cutoff_at, weights, platform_history,
    )

    broad_bucket = _summarize_text(Sector.BROAD_MARKET, main_posts, eligible_scores, weights, calibrations)

    if sector_router is None and sector_scores is None:
        style_buckets = tuple(
            _summarize_text(
                sector,
                tuple(item for item in main_posts if _effective_sector(item, eligible_scores) == sector),
                eligible_scores,
                weights,
                calibrations,
            )
            for sector in Sector if sector != Sector.BROAD_MARKET
        )
    else:
        all_posts = audit.eligible_posts
        all_eligible = set(all_posts)
        style_score_map = dict(eligible_scores)
        for score in (sector_scores or ()):
            item = score.market_post
            if item in all_eligible and item not in style_score_map:
                style_score_map[item] = score
        routed_by_sector: dict[Sector, list[MarketPost]] = {
            sector: [] for sector in Sector if sector != Sector.BROAD_MARKET
        }
        for item in all_posts:
            score_item = style_score_map.get(item)
            target = (
                sector_router(item, score_item)
                if sector_router is not None
                else _effective_sector(item, style_score_map)
            )
            if target in routed_by_sector:
                routed_by_sector[target].append(item)
        style_buckets = tuple(
            _summarize_text(
                sector,
                tuple(routed_by_sector[sector]),
                style_score_map,
                weights,
                calibrations,
            )
            for sector in Sector if sector != Sector.BROAD_MARKET
        )

    return MarketTextSnapshot(audit, (broad_bucket, *style_buckets))
