"""Pure-memory 5-trading-day bull/bear consensus engine for US and CN markets."""

from __future__ import annotations

import re
from dataclasses import dataclass
from math import sqrt
from typing import AbstractSet, Iterable, Mapping, Sequence

from emotion_index.domain.catalog import US_TICKER_NAMES
from emotion_index.domain.industry_mapping import resolve_symbol_industry, resolve_symbol_sector
from emotion_index.domain.market import EmotionState, Market, Sector
from emotion_index.domain.ticker_extractor import normalize_cn_symbol

CONSENSUS_THRESHOLD = 0.60
MIN_DIRECTIONAL_POSTS = 15
WILSON_Z = 1.645
DEFAULT_WINDOW_TRADING_DAYS = 5
BULLISH_TOP_LIMIT = 10
BEARISH_TOP_LIMIT = 10
CONTESTED_TOP_LIMIT = 5
MAX_EVIDENCE_REASONS = 5
MAX_TIER3_FALLBACK_REASONS = 2

US_DUAL_CLASS_ALIASES: dict[str, str] = {
    "GOOG": "GOOGL",
    "BRK.A": "BRK.B",
}

_US_REASON_ALIASES: dict[str, tuple[str, ...]] = {
    "NVDA": ("Nvidia", "英伟达"),
    "AAPL": ("Apple", "苹果"),
    "MSFT": ("Microsoft", "微软"),
    "GOOGL": ("GOOG", "Google", "Alphabet", "谷歌"),
    "META": ("Facebook", "脸书"),
    "AMZN": ("Amazon", "亚马逊"),
    "TSLA": ("Tesla", "特斯拉"),
    "AVGO": ("Broadcom", "博通"),
    "AMD": ("超威", "超微半导体"),
    "QCOM": ("Qualcomm", "高通"),
    "INTC": ("Intel", "英特尔"),
    "MU": ("Micron", "美光"),
    "TSM": ("TSMC", "台积电"),
    "ASML": ("阿斯麦",),
    "NFLX": ("Netflix", "奈飞"),
    "ORCL": ("Oracle", "甲骨文"),
    "PLTR": ("Palantir", "帕兰提尔"),
    "MSTR": ("MicroStrategy", "Strategy", "微策略"),
    "COIN": ("Coinbase",),
    "HOOD": ("Robinhood", "罗宾汉"),
    "BRK.B": ("BRK.A", "Berkshire", "伯克希尔"),
    "BTC": ("BTC.X", "Bitcoin", "比特币"),
    "ETH": ("ETH.X", "Ethereum", "以太坊"),
    "SOL": ("SOL.X", "Solana", "索拉纳"),
    "DOGE": ("DOGE.X", "Dogecoin", "狗狗币"),
    "XRP": ("XRP.X", "Ripple", "瑞波币", "瑞波"),
    "ADA": ("ADA.X", "Cardano", "艾达币"),
    "LTC": ("LTC.X", "Litecoin", "莱特币"),
    "BNB": ("BNB.X", "币安币"),
    "AVAX": ("AVAX.X", "Avalanche", "雪崩协议"),
    "SHIB": ("SHIB.X", "Shiba", "柴犬币"),
    "BB": ("BlackBerry", "黑莓"),
    "SPY": ("S&P 500", "S&P500", "标普500", "标普"),
    "QQQ": ("Nasdaq", "纳斯达克", "纳指"),
    "IWM": ("Russell 2000", "罗素2000"),
    "DIA": ("Dow Jones", "道琼斯", "道指"),
    "SMCI": ("Super Micro", "SuperMicro", "超微电脑"),
    "CRWD": ("CrowdStrike",),
    "PANW": ("Palo Alto", "派拓"),
    "MRVL": ("Marvell", "迈威尔"),
    "ARM": ("Arm",),
}

_US_NAME_SUFFIX_RE = re.compile(
    r"(?:母公司\s*[AC]\s*类股|母公司|\s*[AB]\s*类股|\s*ETF|\s*交易所|\s*量子计算|\s*核电|\s*科技|\s*控股|\s*网络)$"
)
_CN_NAME_PREFIX_RE = re.compile(r"^(?:\*?ST|S\*ST|SST|XD|XR|DR|N|C)(?=\S)", re.IGNORECASE)
_GENERIC_SHORT_STEMS = frozenset({"红利", "科技", "银行", "金融", "能源", "工业", "公用事业", "半导体", "医药", "消费"})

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


def canonicalize_consensus_ticker(
    market: Market, raw_ticker: str, *, prefixed_codes: AbstractSet[str] = frozenset(),
) -> tuple[str, str] | None:
    """Return (canonical_ticker, display_code) normalizing US crypto/.X, dual-class, and CN symbols."""
    cleaned = raw_ticker.strip().upper()
    if not cleaned:
        return None
    if market is Market.CN:
        canonical = normalize_cn_symbol(cleaned)
        if canonical is None:
            return None
        display_code = canonical if canonical in prefixed_codes else canonical[2:]
        return canonical, display_code
    if len(cleaned) > 2 and cleaned.endswith(".X"):
        cleaned = cleaned[:-2]
    canonical = US_DUAL_CLASS_ALIASES.get(cleaned, cleaned)
    return canonical, canonical


def _compute_cn_prefixed_codes(
    records: Sequence[ConsensusPostRecord],
    cn_names: Mapping[str, str] | None,
    explicit_prefixed: AbstractSet[str] | None,
) -> frozenset[str]:
    result = set(explicit_prefixed or ())
    by_digits: dict[str, set[str]] = {}
    if cn_names:
        for raw_code in cn_names:
            norm = normalize_cn_symbol(raw_code)
            if norm:
                by_digits.setdefault(norm[2:], set()).add(norm)
    for rec in records:
        for raw_code in rec.tickers:
            norm = normalize_cn_symbol(raw_code)
            if norm:
                by_digits.setdefault(norm[2:], set()).add(norm)
    for codes in by_digits.values():
        if len(codes) > 1:
            result.update(codes)
    return frozenset(result)


def format_consensus_ratio(ratio: float) -> str:
    """Format consensus ratio with '> 95%' cap for extreme readings."""
    if ratio > 0.95:
        return "> 95%"
    return f"{round(ratio * 100)}%"


def wilson_score_lower_bound(wins: int, total: int, *, z: float = WILSON_Z) -> float:
    """Compute the Wilson score lower confidence bound (default z=1.645, 90% one-sided/two-sided 90%)."""
    if total <= 0 or wins <= 0:
        return 0.0
    if wins > total:
        wins = total
    p = wins / total
    z2 = z * z
    denom = 1.0 + z2 / total
    center = p + z2 / (2.0 * total)
    margin = z * sqrt((p * (1.0 - p) + z2 / (4.0 * total)) / total)
    return max(0.0, (center - margin) / denom)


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
    market: Market,
    canonical: str,
    sector_map: Mapping[str, str] | None,
    *,
    industry_lookup: Mapping[str, str] | None = None,
    cn_etfs: Mapping[str, str] | None = None,
    cn_indices: Mapping[str, str] | None = None,
) -> str:
    if industry_lookup is not None or cn_etfs is not None or cn_indices is not None:
        fallback: dict[str, Sector] = {}
        if sector_map:
            for key, val in sector_map.items():
                try:
                    fallback[key] = Sector(val)
                except ValueError:
                    continue
        resolved = resolve_symbol_sector(
            market,
            canonical,
            industry_lookup=industry_lookup,
            cn_etfs=cn_etfs,
            cn_indices=cn_indices,
            fallback_sectors=fallback or None,
        )
        if resolved is not None:
            return resolved.value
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


def compute_sector_top_tickers(
    market: Market,
    records: Iterable[ConsensusPostRecord],
    *,
    as_of_date: str | None = None,
    window_days: int = DEFAULT_WINDOW_TRADING_DAYS,
    industry_lookup: Mapping[str, str] | None = None,
    sector_map: Mapping[str, str] | None = None,
    cn_names: Mapping[str, str] | None = None,
    cn_etfs: Mapping[str, str] | None = None,
    cn_indices: Mapping[str, str] | None = None,
    cn_prefixed_codes: AbstractSet[str] | None = None,
    limit: int = 5,
) -> dict[str, list[dict]]:
    """Derive dynamic Top-N discussed tickers per non-broad style sector over the recent PIT window."""
    style_codes = tuple(s.value for s in Sector if s is not Sector.BROAD_MARKET)
    empty = {code: [] for code in style_codes}
    if limit <= 0:
        return empty
    all_records = [
        rec for rec in records
        if rec.trading_date and (as_of_date is None or rec.trading_date <= as_of_date)
    ]
    available_days = sorted({rec.trading_date for rec in all_records})
    selected_days = set(available_days[-window_days:]) if window_days > 0 else set()
    if not selected_days:
        return empty

    prefixed_codes = (
        _compute_cn_prefixed_codes(all_records, cn_names, cn_prefixed_codes)
        if market is Market.CN else frozenset()
    )
    fallback_enum: dict[str, Sector] = {}
    if sector_map:
        for key, val in sector_map.items():
            try:
                fallback_enum[key] = Sector(val)
            except ValueError:
                continue

    deduped_tickers: dict[str, dict[str, str]] = {}
    for rec in all_records:
        if rec.trading_date not in selected_days:
            continue
        bucket = deduped_tickers.setdefault(rec.content_hash, {})
        for raw_t in rec.tickers:
            pair = canonicalize_consensus_ticker(market, raw_t, prefixed_codes=prefixed_codes)
            if pair is not None:
                bucket.setdefault(pair[0], pair[1])

    counts: dict[str, dict[str, int]] = {code: {} for code in style_codes}
    display_by_canonical: dict[str, str] = {}
    sector_cache: dict[str, Sector | None] = {}
    for ticker_map in deduped_tickers.values():
        for canonical, display_code in ticker_map.items():
            display_by_canonical.setdefault(canonical, display_code)
            if canonical not in sector_cache:
                sector_cache[canonical] = resolve_symbol_sector(
                    market,
                    canonical,
                    industry_lookup=industry_lookup,
                    cn_etfs=cn_etfs,
                    cn_indices=cn_indices,
                    fallback_sectors=fallback_enum or None,
                )
            sec = sector_cache[canonical]
            if sec is not None and sec is not Sector.BROAD_MARKET:
                counts[sec.value][canonical] = counts[sec.value].get(canonical, 0) + 1

    result: dict[str, list[dict]] = {}
    for code in style_codes:
        ranked = sorted(counts[code].items(), key=lambda item: (-item[1], item[0]))[:limit]
        items: list[dict] = []
        for canonical, post_count in ranked:
            display_code = display_by_canonical[canonical]
            industry = resolve_symbol_industry(
                market,
                canonical,
                industry_lookup=industry_lookup,
                cn_etfs=cn_etfs,
                cn_indices=cn_indices,
            )
            items.append({
                "symbol": display_code,
                "name": _resolve_ticker_name(market, canonical, display_code, cn_names),
                "industry": industry,
                "post_count": post_count,
            })
        result[code] = items
    return result


def _ticker_match_terms(
    market: Market,
    canonical: str,
    cn_names: Mapping[str, str] | None,
    prefixed_codes: AbstractSet[str],
) -> tuple[str, ...]:
    terms: list[str] = [canonical]
    if market is Market.US:
        terms.append(f"${canonical}")
        name = US_TICKER_NAMES.get(canonical, "")
        if name and name != canonical:
            terms.append(name)
            stem = _US_NAME_SUFFIX_RE.sub("", name).strip()
            if len(stem) >= 2 and stem not in _GENERIC_SHORT_STEMS:
                terms.append(stem)
        terms.extend(_US_REASON_ALIASES.get(canonical, ()))
    else:
        if len(canonical) == 8:
            digits = canonical[2:]
            terms.append(f"{digits}.{canonical[:2]}")
            if canonical not in prefixed_codes:
                terms.append(digits)
        name = (cn_names or {}).get(canonical, "")
        if name:
            compact = "".join(name.split())
            if compact:
                terms.append(compact)
                stripped = _CN_NAME_PREFIX_RE.sub("", compact)
                if len(stripped) >= 2 and stripped not in _GENERIC_SHORT_STEMS:
                    terms.append(stripped)
    return tuple(dict.fromkeys(t for t in terms if t))


def _text_mentions_term(text: str, lowered_text: str, term: str) -> bool:
    if term.startswith("$"):
        pattern = rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])"
        return re.search(pattern, text, re.IGNORECASE) is not None
    if term.isascii():
        flags = 0 if len(term) <= 2 else re.IGNORECASE
        pattern = rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])"
        return re.search(pattern, text, flags) is not None
    return term.casefold() in lowered_text


def _text_mentions_ticker(
    text: str,
    lowered_text: str,
    market: Market,
    canonical: str,
    cn_names: Mapping[str, str] | None,
    prefixed_codes: AbstractSet[str],
    cache: dict[str, tuple[str, ...]],
) -> bool:
    terms = cache.get(canonical)
    if terms is None:
        terms = _ticker_match_terms(market, canonical, cn_names, prefixed_codes)
        cache[canonical] = terms
    return any(_text_mentions_term(text, lowered_text, term) for term in terms)


def _select_evidence_reasons(
    market: Market,
    target_ticker: str,
    candidates: Sequence[tuple[float, str, bool, tuple[str, ...]]],
    cn_names: Mapping[str, str] | None,
    prefixed_codes: AbstractSet[str],
    terms_cache: dict[str, tuple[str, ...]],
) -> list[str]:
    """Select representative reason_short values with 3-tier anti-cross-talk priority.

    Tier 1: single-ticker posts (only mention the target ticker).
    Tier 2: multi-ticker posts whose reason_short explicitly mentions the target ticker/name/alias.
    Tier 3: multi-ticker posts whose reason_short mentions neither target nor any co-occurring ticker.
    Posts whose reason_short mentions only other co-occurring tickers are filtered out.
    """
    tier1: list[tuple[float, str]] = []
    tier2: list[tuple[float, str]] = []
    tier3: list[tuple[float, str]] = []

    for conf, text, is_single, other_tickers in candidates:
        if is_single:
            tier1.append((conf, text))
            continue
        lowered = text.casefold()
        if _text_mentions_ticker(text, lowered, market, target_ticker, cn_names, prefixed_codes, terms_cache):
            tier2.append((conf, text))
            continue
        mentions_other = any(
            _text_mentions_ticker(text, lowered, market, other, cn_names, prefixed_codes, terms_cache)
            for other in other_tickers
        )
        if mentions_other:
            continue
        tier3.append((conf, text))

    selected: list[str] = []
    seen_texts: set[str] = set()

    for pool, limit in (
        (tier1, MAX_EVIDENCE_REASONS),
        (tier2, MAX_EVIDENCE_REASONS),
    ):
        for _, text in sorted(pool, key=lambda r: (-r[0], r[1])):
            if len(selected) >= limit:
                break
            norm = " ".join(text.split())
            if not norm or norm in seen_texts:
                continue
            seen_texts.add(norm)
            selected.append(norm)

    if len(selected) < MAX_EVIDENCE_REASONS:
        tier3_cap = min(MAX_TIER3_FALLBACK_REASONS, MAX_EVIDENCE_REASONS - len(selected))
        added_tier3 = 0
        for _, text in sorted(tier3, key=lambda r: (-r[0], r[1])):
            if added_tier3 >= tier3_cap:
                break
            norm = " ".join(text.split())
            if not norm or norm in seen_texts:
                continue
            seen_texts.add(norm)
            selected.append(norm)
            added_tier3 += 1

    return selected


def build_bull_bear_consensus(
    market: Market,
    records: Iterable[ConsensusPostRecord],
    *,
    as_of_date: str | None = None,
    window_days: int = DEFAULT_WINDOW_TRADING_DAYS,
    min_directional_posts: int = MIN_DIRECTIONAL_POSTS,
    sector_map: Mapping[str, str] | None = None,
    cn_names: Mapping[str, str] | None = None,
    cn_prefixed_codes: AbstractSet[str] | None = None,
    attributions: Mapping[str, str] | None = None,
    attribution_source: str = "NONE",
    industry_lookup: Mapping[str, str] | None = None,
    cn_etfs: Mapping[str, str] | None = None,
    cn_indices: Mapping[str, str] | None = None,
    dragon_tiger_by_ticker: Mapping[str, Mapping[str, object]] | None = None,
) -> tuple[dict, list[dict]]:
    """Aggregate 5-trading-day bull/bear consensus and return (consensus_payload, attribution_inputs)."""
    if type(min_directional_posts) is not int or min_directional_posts < 1:
        raise ValueError("min_directional_posts 必须为正整数。")
    all_records = [
        rec for rec in records
        if rec.trading_date and (as_of_date is None or rec.trading_date <= as_of_date)
    ]
    available_days = sorted({rec.trading_date for rec in all_records})
    selected_days = available_days[-window_days:] if window_days > 0 else []
    selected_day_set = set(selected_days)
    prefixed_codes = (
        _compute_cn_prefixed_codes(all_records, cn_names, cn_prefixed_codes)
        if market is Market.CN else frozenset()
    )

    # Cross-channel deduplication by content_hash within the selected trading-day window
    deduped: dict[str, dict] = {}
    for rec in all_records:
        if rec.trading_date not in selected_day_set:
            continue
        canonical_pairs: list[tuple[str, str]] = []
        seen_in_rec: set[str] = set()
        for raw_t in rec.tickers:
            pair = canonicalize_consensus_ticker(market, raw_t, prefixed_codes=prefixed_codes)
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

        ticker_keys = tuple(entry["tickers"].keys())
        is_single = len(ticker_keys) == 1
        reason_text = reason.strip() if isinstance(reason, str) and reason.strip() else None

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
                other_tickers = () if is_single else tuple(t for t in ticker_keys if t != canonical)
                if is_bull:
                    bucket["bullish_count"] += 1
                    if reason_text is not None:
                        bucket["bull_reasons"].append((conf, reason_text, is_single, other_tickers))
                elif is_bear:
                    bucket["bearish_count"] += 1
                    if reason_text is not None:
                        bucket["bear_reasons"].append((conf, reason_text, is_single, other_tickers))
                elif is_neutral:
                    bucket["neutral_count"] += 1

    bullish_candidates: list[dict] = []
    bearish_candidates: list[dict] = []
    contested_candidates: list[dict] = []
    evidence_by_ticker: dict[str, tuple[str, list[str]]] = {}
    terms_cache: dict[str, tuple[str, ...]] = {}

    for canonical, bucket in stats.items():
        directional = bucket["bullish_count"] + bucket["bearish_count"]
        if directional < min_directional_posts:
            continue
        bull_ratio = round(bucket["bullish_count"] / directional, 4)
        bear_ratio = round(bucket["bearish_count"] / directional, 4)
        industry = resolve_symbol_industry(
            market,
            canonical,
            industry_lookup=industry_lookup,
            cn_etfs=cn_etfs,
            cn_indices=cn_indices,
        )
        dt_raw = (
            dragon_tiger_by_ticker.get(canonical)
            if market is Market.CN and dragon_tiger_by_ticker
            else None
        )
        dt_payload = dict(dt_raw) if isinstance(dt_raw, Mapping) else None
        base_row = {
            "ticker": canonical,
            "display_code": bucket["display_code"],
            "name": _resolve_ticker_name(market, canonical, bucket["display_code"], cn_names),
            "sector": _resolve_ticker_sector(
                market,
                canonical,
                sector_map,
                industry_lookup=industry_lookup,
                cn_etfs=cn_etfs,
                cn_indices=cn_indices,
            ),
            "industry": industry,
            "dragon_tiger": dt_payload,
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
            top_reasons = _select_evidence_reasons(
                market, canonical, bucket["bull_reasons"], cn_names, prefixed_codes, terms_cache,
            )
            evidence_by_ticker[canonical] = ("BULLISH", top_reasons)
            bull_wilson = round(wilson_score_lower_bound(bucket["bullish_count"], directional), 4)
            bullish_candidates.append({
                **base_row,
                "wilson_lower": bull_wilson,
                "ratio_display": format_consensus_ratio(bull_ratio),
            })
        elif bear_ratio >= CONSENSUS_THRESHOLD:
            top_reasons = _select_evidence_reasons(
                market, canonical, bucket["bear_reasons"], cn_names, prefixed_codes, terms_cache,
            )
            evidence_by_ticker[canonical] = ("BEARISH", top_reasons)
            bear_wilson = round(wilson_score_lower_bound(bucket["bearish_count"], directional), 4)
            bearish_candidates.append({
                **base_row,
                "wilson_lower": bear_wilson,
                "ratio_display": format_consensus_ratio(bear_ratio),
            })
        elif 0.40 < bull_ratio < 0.60:
            contested_candidates.append(base_row)

    bullish_candidates.sort(
        key=lambda row: (-row["wilson_lower"], -row["directional_count"], -row["total_mentions"], row["ticker"])
    )
    bearish_candidates.sort(
        key=lambda row: (-row["wilson_lower"], -row["directional_count"], -row["total_mentions"], row["ticker"])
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
        "min_directional_posts": min_directional_posts,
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
