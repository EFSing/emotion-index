"""Pure-memory 5-trading-day bull/bear consensus engine for US and CN markets."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping, Sequence

from emotion_index.domain.catalog import US_TICKER_NAMES
from emotion_index.domain.market import EmotionState, Market
from emotion_index.domain.ticker_extractor import normalize_cn_symbol

CONSENSUS_THRESHOLD = 0.60
MIN_DIRECTIONAL_POSTS = 5
DEFAULT_WINDOW_TRADING_DAYS = 5
BULLISH_TOP_LIMIT = 10
BEARISH_TOP_LIMIT = 10
CONTESTED_TOP_LIMIT = 5
MAX_EVIDENCE_REASONS = 5

US_DUAL_CLASS_ALIASES: dict[str, str] = {
    "GOOG": "GOOGL",
    "BRK.A": "BRK.B",
}

_BULLISH_STATES = frozenset({EmotionState.EUPHORIA_FOMO, EmotionState.OPTIMISTIC})
_BEARISH_STATES = frozenset({EmotionState.ANXIOUS, EmotionState.PANIC_CAPITULATION})


@dataclass(frozen=True)
class ConsensusPostRecord:
    trading_date: str
    content_hash: str
    tickers: tuple[str, ...]
    emotion_state: EmotionState | None = None
    confidence: float | None = None
    reason_short: str | None = None


def canonicalize_consensus_ticker(market: Market, raw_ticker: str) -> tuple[str, str] | None:
    """Return (canonical_ticker, display_code) with dual-class merging for US."""
    cleaned = raw_ticker.strip().upper()
    if not cleaned:
        return None
    if market is Market.CN:
        canonical = normalize_cn_symbol(cleaned)
        if canonical is None:
            return None
        return canonical, canonical[2:]
    canonical = US_DUAL_CLASS_ALIASES.get(cleaned, cleaned)
    return canonical, canonical


def format_consensus_ratio(ratio: float) -> str:
    """Format consensus ratio with '> 95%' cap for extreme readings."""
    if ratio > 0.95:
        return "> 95%"
    return f"{round(ratio * 100)}%"


def fallback_attribution(reasons: Sequence[str], *, max_chars: int = 24) -> str:
    """Clean and truncate the highest-confidence reason_short as an offline fallback."""
    for raw in reasons:
        if not isinstance(raw, str):
            continue
        cleaned = " ".join(raw.strip().split())
        if not cleaned:
            continue
        if len(cleaned) <= max_chars:
            return cleaned
        return cleaned[: max_chars - 1].rstrip("，。、,;；:： ") + "…"
    return ""


def _resolve_ticker_name(
    market: Market, canonical: str, display_code: str, cn_names: Mapping[str, str] | None,
) -> str:
    if market is Market.US:
        return US_TICKER_NAMES.get(canonical, display_code)
    if cn_names:
        name = cn_names.get(canonical)
        if name:
            return name
    return display_code


def _resolve_ticker_sector(
    market: Market, canonical: str, sector_map: Mapping[str, str] | None,
) -> str:
    if not sector_map:
        return "UNCLASSIFIED"
    direct = sector_map.get(canonical)
    if direct:
        return direct
    if market is Market.CN and len(canonical) == 8:
        dotted = f"{canonical[2:]}.{canonical[:2]}"
        alt = sector_map.get(dotted)
        if alt:
            return alt
    return "UNCLASSIFIED"


def build_bull_bear_consensus(
    market: Market,
    records: Iterable[ConsensusPostRecord],
    *,
    as_of_date: str | None = None,
    window_days: int = DEFAULT_WINDOW_TRADING_DAYS,
    sector_map: Mapping[str, str] | None = None,
    cn_names: Mapping[str, str] | None = None,
    attributions: Mapping[str, str] | None = None,
    attribution_source: str = "NONE",
) -> tuple[dict, list[dict]]:
    """Aggregate 5-trading-day bull/bear consensus and return (consensus_payload, attribution_inputs)."""
    all_records = [
        rec for rec in records
        if rec.trading_date and (as_of_date is None or rec.trading_date <= as_of_date)
    ]
    available_days = sorted({rec.trading_date for rec in all_records})
    selected_days = available_days[-window_days:] if window_days > 0 else []
    selected_day_set = set(selected_days)

    # Cross-channel deduplication by content_hash within the selected trading-day window
    deduped: dict[str, dict] = {}
    for rec in all_records:
        if rec.trading_date not in selected_day_set:
            continue
        canonical_pairs: list[tuple[str, str]] = []
        seen_in_rec: set[str] = set()
        for raw_t in rec.tickers:
            pair = canonicalize_consensus_ticker(market, raw_t)
            if pair is None or pair[0] in seen_in_rec:
                continue
            seen_in_rec.add(pair[0])
            canonical_pairs.append(pair)
        if not canonical_pairs:
            continue

        existing = deduped.get(rec.content_hash)
        if existing is None:
            deduped[rec.content_hash] = {
                "tickers": dict(canonical_pairs),
                "emotion_state": rec.emotion_state,
                "confidence": rec.confidence,
                "reason_short": rec.reason_short,
            }
        else:
            existing["tickers"].update(canonical_pairs)
            # Prefer a scored record, or higher confidence if both scored
            if existing["emotion_state"] is None and rec.emotion_state is not None:
                existing["emotion_state"] = rec.emotion_state
                existing["confidence"] = rec.confidence
                existing["reason_short"] = rec.reason_short
            elif (
                existing["emotion_state"] is not None
                and rec.emotion_state is not None
                and (rec.confidence or 0.0) > (existing["confidence"] or 0.0)
            ):
                existing["emotion_state"] = rec.emotion_state
                existing["confidence"] = rec.confidence
                existing["reason_short"] = rec.reason_short

    sampled_posts = len(deduped)
    scored_posts = 0
    directional_posts = 0
    stats: dict[str, dict] = {}

    for entry in deduped.values():
        state: EmotionState | None = entry["emotion_state"]
        conf = float(entry["confidence"]) if entry["confidence"] is not None else 0.0
        reason = entry["reason_short"]
        is_scored = state is not None
        is_bull = state in _BULLISH_STATES if is_scored else False
        is_bear = state in _BEARISH_STATES if is_scored else False
        is_neutral = state is EmotionState.NEUTRAL if is_scored else False
        if is_scored:
            scored_posts += 1
        if is_bull or is_bear:
            directional_posts += 1

        for canonical, display_code in entry["tickers"].items():
            bucket = stats.get(canonical)
            if bucket is None:
                bucket = {
                    "ticker": canonical,
                    "display_code": display_code,
                    "total_mentions": 0,
                    "scored_count": 0,
                    "bullish_count": 0,
                    "bearish_count": 0,
                    "neutral_count": 0,
                    "bull_reasons": [],
                    "bear_reasons": [],
                }
                stats[canonical] = bucket
            bucket["total_mentions"] += 1
            if is_scored:
                bucket["scored_count"] += 1
                if is_bull:
                    bucket["bullish_count"] += 1
                    if isinstance(reason, str) and reason.strip():
                        bucket["bull_reasons"].append((conf, reason.strip()))
                elif is_bear:
                    bucket["bearish_count"] += 1
                    if isinstance(reason, str) and reason.strip():
                        bucket["bear_reasons"].append((conf, reason.strip()))
                elif is_neutral:
                    bucket["neutral_count"] += 1

    bullish_candidates: list[dict] = []
    bearish_candidates: list[dict] = []
    contested_candidates: list[dict] = []
    evidence_by_ticker: dict[str, tuple[str, list[str]]] = {}

    for canonical, bucket in stats.items():
        directional = bucket["bullish_count"] + bucket["bearish_count"]
        if directional < MIN_DIRECTIONAL_POSTS:
            continue
        bull_ratio = round(bucket["bullish_count"] / directional, 4)
        bear_ratio = round(bucket["bearish_count"] / directional, 4)
        base_row = {
            "ticker": canonical,
            "display_code": bucket["display_code"],
            "name": _resolve_ticker_name(market, canonical, bucket["display_code"], cn_names),
            "sector": _resolve_ticker_sector(market, canonical, sector_map),
            "total_mentions": bucket["total_mentions"],
            "scored_count": bucket["scored_count"],
            "bullish_count": bucket["bullish_count"],
            "bearish_count": bucket["bearish_count"],
            "neutral_count": bucket["neutral_count"],
            "directional_count": directional,
            "bull_ratio": bull_ratio,
            "bear_ratio": bear_ratio,
            "bull_pct": round(bull_ratio * 100, 1),
            "bear_pct": round(bear_ratio * 100, 1),
        }
        if bull_ratio >= CONSENSUS_THRESHOLD:
            top_reasons = [
                text for _, text in sorted(bucket["bull_reasons"], key=lambda r: (-r[0], r[1]))[:MAX_EVIDENCE_REASONS]
            ]
            evidence_by_ticker[canonical] = ("BULLISH", top_reasons)
            bullish_candidates.append({**base_row, "ratio_display": format_consensus_ratio(bull_ratio)})
        elif bear_ratio >= CONSENSUS_THRESHOLD:
            top_reasons = [
                text for _, text in sorted(bucket["bear_reasons"], key=lambda r: (-r[0], r[1]))[:MAX_EVIDENCE_REASONS]
            ]
            evidence_by_ticker[canonical] = ("BEARISH", top_reasons)
            bearish_candidates.append({**base_row, "ratio_display": format_consensus_ratio(bear_ratio)})
        elif 0.40 < bull_ratio < 0.60:
            contested_candidates.append(base_row)

    bullish_candidates.sort(
        key=lambda row: (-row["bull_ratio"], -row["directional_count"], -row["total_mentions"], row["ticker"])
    )
    bearish_candidates.sort(
        key=lambda row: (-row["bear_ratio"], -row["directional_count"], -row["total_mentions"], row["ticker"])
    )
    contested_candidates.sort(
        key=lambda row: (-row["total_mentions"], -row["directional_count"], row["ticker"])
    )

    bullish_top = bullish_candidates[:BULLISH_TOP_LIMIT]
    bearish_top = bearish_candidates[:BEARISH_TOP_LIMIT]
    contested_top = contested_candidates[:CONTESTED_TOP_LIMIT]

    attribution_inputs: list[dict] = []
    attr_map = attributions or {}
    for row in (*bullish_top, *bearish_top):
        ticker = row["ticker"]
        direction, reasons = evidence_by_ticker[ticker]
        attribution_inputs.append({
            "ticker": ticker,
            "name": row["name"],
            "direction": direction,
            "reasons": reasons,
        })
        custom = attr_map.get(ticker)
        row["reason"] = custom.strip() if isinstance(custom, str) and custom.strip() else fallback_attribution(reasons)

    payload = {
        "window_start": selected_days[0] if selected_days else None,
        "window_end": selected_days[-1] if selected_days else None,
        "window_trading_days": len(selected_days),
        "consensus_threshold": CONSENSUS_THRESHOLD,
        "min_directional_posts": MIN_DIRECTIONAL_POSTS,
        "sampled_posts": sampled_posts,
        "scored_posts": scored_posts,
        "directional_posts": directional_posts,
        "bullish_qualified_count": len(bullish_candidates),
        "bearish_qualified_count": len(bearish_candidates),
        "attribution_source": attribution_source,
        "bullish_top": bullish_top,
        "bearish_top": bearish_top,
        "contested_top": contested_top,
    }
    return payload, attribution_inputs
