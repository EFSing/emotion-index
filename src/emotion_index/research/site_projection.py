"""Project frozen daily reports and trading-day history onto a public schema."""

from collections.abc import Iterable, Mapping
from datetime import date
from html import unescape
from math import isfinite
import re

from emotion_index.domain.catalog import (
    ANCHOR_SYMBOL_NAMES, BEIJING_TZ, BROAD_ANCHOR_DESC, DANGER_FLAGS, FLAG_NAMES, INFO_FLAGS,
    PLATFORM_META, SECTOR_EN_NAMES, SECTOR_META, SECTOR_NAMES, SECTOR_ORDER, US_TICKER_NAMES,
)
from emotion_index.domain.ledger import LedgerEntry
from emotion_index.domain.models import parse_utc_timestamp
from emotion_index.domain.site_privacy import PRIVATE_SITE_TEXT


MARKET_NAMES = {
    "US": ("美股市场", "US Equity Sentiment"),
    "CN": ("A 股市场", "China A-Share Sentiment"),
}
SCORE_FIELDS = ("composite_score", "text_emotion_index", "anchor_score")
SERIES_FIELDS = (*SCORE_FIELDS, "volume_zscore_20d", "post_count", "euphoria_ratio", "panic_ratio")
PLATFORM_STATUS = {
    "VERIFIED": "verified",
    "SNAPSHOT_MISSING": "missing",
    "SNAPSHOT_AFTER_CUTOFF": "warn",
    "SNAPSHOT_INVALID": "danger",
    "SNAPSHOT_UNREADABLE_OR_INVALID": "danger",
}
HEALTH_FIELDS = ("verified", "missing", "warn", "danger", "total_platforms")
TICKER = re.compile(r"[A-Z0-9^][A-Z0-9.^-]{0,15}")
ISSUER_NAME = re.compile(r"[\w &.,+'’()%\-]{1,160}")


def _mapping(value: object) -> Mapping:
    return value if isinstance(value, Mapping) else {}


def _items(value: object) -> tuple | list:
    return value if isinstance(value, (tuple, list)) else ()


def _number(value: object, minimum: float | None = None, maximum: float | None = None) -> float | None:
    if type(value) not in (int, float):
        return None
    try:
        if (isfinite(value) and (minimum is None or minimum <= value)
                and (maximum is None or value <= maximum)):
            return float(value)
    except OverflowError:
        pass
    return None


def _count(value: object) -> int | None:
    return value if type(value) is int and 0 <= value <= 2**53 - 1 else None


def _date(value: object) -> str | None:
    if isinstance(value, str):
        try:
            if date.fromisoformat(value).isoformat() == value:
                return value
        except ValueError:
            pass
    return None


def _timestamp(value: object) -> str | None:
    try:
        return parse_utc_timestamp(value, "timestamp").isoformat()
    except (ValueError, OverflowError):
        return None


def _enum(value: object, allowed, default=None):
    return value if isinstance(value, str) and value in allowed else default


def _flags(value: object) -> list[str]:
    return list(dict.fromkeys(flag for flag in _items(value) if _enum(flag, FLAG_NAMES)))


def _weights(payload: Mapping) -> dict:
    weights = _mapping(payload.get("effective_weights"))
    return {
        code: weight for code in PLATFORM_META
        if (weight := _number(weights.get(code), 0, 1)) is not None
    }


def _calibrations(payload: Mapping) -> dict:
    raw = _mapping(payload.get("platform_calibrations"))
    result = {}
    for code in PLATFORM_META:
        item = _mapping(raw.get(code))
        status = _enum(item.get("status"), ("CALIBRATED", "WARMUP_EXCLUDED"))
        if status is None:
            continue
        result[code] = {
            "status": status,
            "window_days": _count(item.get("window_days")),
            "offset_polarity": _number(item.get("offset_polarity"), -2, 2),
            "offset_points": _number(item.get("offset_points"), -100, 100),
            "raw_polarity": _number(item.get("raw_polarity"), -1, 1),
            "calibrated_polarity": _number(item.get("calibrated_polarity"), -1, 1),
        }
    return result


def _direction_breakdown(payload: Mapping) -> dict | None:
    raw = _mapping(payload.get("direction_breakdown"))
    if not raw:
        return None
    scored_count = _count(raw.get("scored_count"))
    bullish_count = _count(raw.get("bullish_count"))
    neutral_count = _count(raw.get("neutral_count"))
    bearish_count = _count(raw.get("bearish_count"))
    directional_count = _count(raw.get("directional_count"))
    if None in (scored_count, bullish_count, neutral_count, bearish_count, directional_count):
        return None
    bullish_ratio = _number(raw.get("bullish_ratio"), 0, 1)
    neutral_ratio = _number(raw.get("neutral_ratio"), 0, 1)
    bearish_ratio = _number(raw.get("bearish_ratio"), 0, 1)
    if None in (bullish_ratio, neutral_ratio, bearish_ratio):
        return None
    return {
        "scored_count": scored_count,
        "bullish_count": bullish_count,
        "neutral_count": neutral_count,
        "bearish_count": bearish_count,
        "bullish_ratio": bullish_ratio,
        "neutral_ratio": neutral_ratio,
        "bearish_ratio": bearish_ratio,
        "directional_count": directional_count,
        "directional_bull_ratio": _number(raw.get("directional_bull_ratio"), 0, 1),
    }


def _track(payload: Mapping) -> dict:
    raw_anchor = _mapping(payload.get("market_anchor"))
    anchor = _number(raw_anchor.get("anchor_score"), 0, 100)
    return {
        "composite_score": _number(payload.get("composite_score"), 0, 100),
        "text_emotion_index": _number(payload.get("text_emotion_index"), 0, 100),
        "anchor_score": anchor,
        "market_anchor": (
            {"anchor_score": anchor, "available_at": _timestamp(raw_anchor.get("available_at"))}
            if anchor is not None else None
        ),
        "volume_zscore_20d": _number(payload.get("volume_zscore_20d")),
        "volume_baseline_days": _count(payload.get("volume_baseline_days")),
        "volume_flag": _enum(payload.get("volume_flag"), FLAG_NAMES),
        "euphoria_ratio": _number(payload.get("euphoria_ratio"), 0, 1),
        "panic_ratio": _number(payload.get("panic_ratio"), 0, 1),
        "direction_breakdown": _direction_breakdown(payload),
        "post_count": _count(payload.get("post_count")),
        "scored_post_count": _count(payload.get("scored_post_count")),
        "effective_weights": _weights(payload),
        "platform_calibrations": _calibrations(payload),
        "missing_automatic_platforms": [
            code for code in PLATFORM_META if code in _items(payload.get("missing_automatic_platforms"))
        ],
        "text_flags": _flags(payload.get("text_flags")),
        "divergence_flags": _flags(payload.get("divergence_flags")),
    }


def _platforms(scoring: Mapping, weights: dict) -> list[dict]:
    sources = _mapping(scoring.get("sources"))
    rows = []
    for code, (name, desc) in PLATFORM_META.items():
        if code not in sources and code not in weights:
            continue
        info = _mapping(sources.get(code))
        default_status = "VERIFIED" if weights.get(code) else "SNAPSHOT_MISSING"
        rows.append({
            "platform": code, "name_zh": name, "desc_zh": desc,
            "status": _enum(info.get("status"), PLATFORM_STATUS, default_status),
            "parsed_posts": _count(info.get("parsed_posts", 0)),
            "batches_loaded": _count(info.get("batches_loaded", 0)),
            "effective_weight": weights.get(code, 0.0),
            "invalid_rows": _count(info.get("invalid_rows", 0)),
        })
    return sorted(rows, key=lambda row: (-row["effective_weight"], row["platform"]))


def _anchor_audit(raw: Mapping, market: str) -> dict:
    observations = _items(raw.get("eligible_observations"))
    return {
        "status": _enum(raw.get("status"), (*PLATFORM_STATUS, "WEEKEND_MARKET_CLOSED")),
        "eligible_observations": [code for code in ANCHOR_SYMBOL_NAMES[market] if code in observations],
        "vix_source": _enum(raw.get("vix_source"), ("yahoo", "cboe")),
        **{key: _count(raw.get(key)) for key in (
            "late_responses", "invalid_responses", "batches_loaded", "batches_invalid", "batches_late",
        )},
    }


def _apewisdom_top(raw: Mapping, limit: int, us_sectors: Mapping[str, str] | None = None) -> list[dict]:
    top = []
    for item in _items(raw.get("tickers"))[:limit]:
        row = _mapping(item)
        ticker = row.get("ticker")
        if not isinstance(ticker, str) or not TICKER.fullmatch(ticker) or PRIVATE_SITE_TEXT.search(ticker):
            continue
        name = row.get("name")
        name = unescape(name).strip() if isinstance(name, str) else ""
        if not ISSUER_NAME.fullmatch(name) or PRIVATE_SITE_TEXT.search(name):
            name = ticker
        if us_sectors is not None:
            sector = _enum(us_sectors.get(ticker), (*SECTOR_ORDER, "BROAD_MARKET"), "UNCLASSIFIED")
        else:
            sector = _enum(row.get("sector"), (*SECTOR_ORDER, "BROAD_MARKET", "UNCLASSIFIED"), "UNCLASSIFIED")
        top.append({
            "ticker": ticker,
            "name": name,
            "name_zh": US_TICKER_NAMES.get(ticker),
            "sector": sector,
            "available_at": _timestamp(row.get("available_at")),
            **{key: _count(row.get(key)) for key in ("rank", "mentions", "rank_24h_ago", "mentions_24h_ago")},
            **{key: _number(row.get(key)) for key in ("upvotes", "mentions_change_24h")},
        })
    return top


def _takeaways(snapshot: dict) -> list[str]:
    text = snapshot["text_emotion_index"]
    score = snapshot["composite_score"]
    anchor = snapshot["anchor_score"]
    notes = []
    if snapshot["session"] == "weekend":
        notes.append("周末休市，盘面锚暂停更新。")
    if score is not None:
        notes.append(f"大盘合成总分为 {score:.2f} 分。")
    if text is not None:
        notes.append(f"社交文本极性为 {text:.2f} 分。")
    if text is not None and anchor is not None:
        gap = text - anchor
        if abs(gap) >= 10:
            relation = "高于" if gap > 0 else "低于"
            notes.append(f"社交文本极性{relation}盘面锚 {abs(gap):.2f} 分。")
    if not notes:
        notes.append("有效数据不足，暂无大盘情绪读数。")
    euphoria, panic = snapshot["euphoria_ratio"], snapshot["panic_ratio"]
    if euphoria is not None and panic is not None:
        notes.append(f"狂热帖占比 {euphoria:.1%}，恐慌帖占比 {panic:.1%}。")
    volume = snapshot["volume_zscore_20d"]
    if volume is not None:
        notes.append(f"讨论声量较历史基准偏离 {volume:+.2f} 个标准差。")
    elif snapshot["volume_flag"] is not None:
        notes.append(FLAG_NAMES[snapshot["volume_flag"]] + "。")
    return notes


def _safe_public_str(value: object, *, max_len: int = 80) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = " ".join(unescape(value).strip().split())
    if not cleaned or len(cleaned) > max_len or PRIVATE_SITE_TEXT.search(cleaned):
        return None
    return cleaned


def _top_tickers(raw_items: object) -> list[dict]:
    items: list[dict] = []
    for raw in _items(raw_items)[:5]:
        row = _mapping(raw)
        symbol = _safe_public_str(row.get("symbol"), max_len=24)
        if not symbol:
            continue
        name = _safe_public_str(row.get("name"), max_len=60) or symbol
        industry = _safe_public_str(row.get("industry"), max_len=24)
        post_count = _count(row.get("post_count"))
        if post_count is None:
            continue
        items.append({
            "symbol": symbol,
            "name": name,
            "industry": industry,
            "post_count": post_count,
        })
    return items


def _dragon_tiger(raw_item: object) -> dict | None:
    row = _mapping(raw_item)
    if not row:
        return None
    appearances = _count(row.get("appearances"))
    if appearances is None or appearances <= 0:
        return None
    on_latest = row.get("on_latest_day")
    has_org = row.get("has_org")
    has_hot = row.get("has_hot_money")
    return {
        "on_latest_day": bool(on_latest) if isinstance(on_latest, bool) else False,
        "appearances": appearances,
        "latest_date": _date(row.get("latest_date")),
        "has_org": bool(has_org) if isinstance(has_org, bool) else False,
        "org_net_value": _number(row.get("org_net_value")),
        "has_hot_money": bool(has_hot) if isinstance(has_hot, bool) else False,
        "hot_money_net_value": _number(row.get("hot_money_net_value")),
        "limit_reason": _safe_public_str(row.get("limit_reason"), max_len=120) or "",
    }


def _consensus_row(raw_item: object, *, include_ratio_display: bool) -> dict | None:
    row = _mapping(raw_item)
    ticker = row.get("ticker")
    if not isinstance(ticker, str) or not TICKER.fullmatch(ticker) or PRIVATE_SITE_TEXT.search(ticker):
        return None
    display_code = _safe_public_str(row.get("display_code"), max_len=24) or ticker
    name = _safe_public_str(row.get("name"), max_len=80) or display_code
    sector = _enum(row.get("sector"), (*SECTOR_ORDER, "BROAD_MARKET", "UNCLASSIFIED"), "UNCLASSIFIED")
    industry = _safe_public_str(row.get("industry"), max_len=24)
    dragon_tiger = _dragon_tiger(row.get("dragon_tiger"))
    counts = {
        key: _count(row.get(key))
        for key in ("total_mentions", "scored_count", "bullish_count", "bearish_count", "neutral_count", "directional_count")
    }
    if any(val is None for val in counts.values()):
        return None
    bull_ratio = _number(row.get("bull_ratio"), 0, 1)
    bear_ratio = _number(row.get("bear_ratio"), 0, 1)
    bull_pct = _number(row.get("bull_pct"), 0, 100)
    bear_pct = _number(row.get("bear_pct"), 0, 100)
    if None in (bull_ratio, bear_ratio, bull_pct, bear_pct):
        return None
    projected = {
        "ticker": ticker,
        "display_code": display_code,
        "name": name,
        "sector": sector,
        "industry": industry,
        "dragon_tiger": dragon_tiger,
        **counts,
        "bull_ratio": bull_ratio,
        "bear_ratio": bear_ratio,
        "bull_pct": bull_pct,
        "bear_pct": bear_pct,
    }
    if include_ratio_display:
        wilson_lower = _number(row.get("wilson_lower"), 0, 1)
        if wilson_lower is not None:
            projected["wilson_lower"] = wilson_lower
        ratio_display = _safe_public_str(row.get("ratio_display"), max_len=16)
        if ratio_display is not None:
            projected["ratio_display"] = ratio_display
        projected["reason"] = _safe_public_str(row.get("reason"), max_len=60) or ""
    return projected


def _bull_bear_consensus(raw: Mapping) -> dict | None:
    if not raw:
        return None
    window_trading_days = _count(raw.get("window_trading_days"))
    sampled_posts = _count(raw.get("sampled_posts"))
    scored_posts = _count(raw.get("scored_posts"))
    directional_posts = _count(raw.get("directional_posts"))
    if None in (window_trading_days, sampled_posts, scored_posts, directional_posts):
        return None
    return {
        "window_start": _date(raw.get("window_start")),
        "window_end": _date(raw.get("window_end")),
        "window_trading_days": window_trading_days,
        "consensus_threshold": _number(raw.get("consensus_threshold"), 0, 1) or 0.60,
        "min_directional_posts": _count(raw.get("min_directional_posts")) or 15,
        "sampled_posts": sampled_posts,
        "scored_posts": scored_posts,
        "directional_posts": directional_posts,
        "bullish_qualified_count": _count(raw.get("bullish_qualified_count")) or 0,
        "bearish_qualified_count": _count(raw.get("bearish_qualified_count")) or 0,
        "attribution_source": _enum(raw.get("attribution_source"), ("DEEPSEEK", "FALLBACK", "NONE"), "NONE"),
        "bullish_top": [
            item for raw_item in _items(raw.get("bullish_top"))[:10]
            if (item := _consensus_row(raw_item, include_ratio_display=True)) is not None
        ],
        "bearish_top": [
            item for raw_item in _items(raw.get("bearish_top"))[:10]
            if (item := _consensus_row(raw_item, include_ratio_display=True)) is not None
        ],
        "contested_top": [
            item for raw_item in _items(raw.get("contested_top"))[:5]
            if (item := _consensus_row(raw_item, include_ratio_display=False)) is not None
        ],
    }


def _snapshot(
    payload: Mapping, market: str, day: str, session: str, *, heat_limit: int,
    us_sectors: Mapping[str, str] | None = None,
) -> dict:
    audit = _mapping(payload.get("audit"))
    broad = _track(payload)
    sectors = _mapping(payload.get("sectors"))
    snapshot = {
        "market": market,
        "trading_date": day,
        "session": session,
        "scoring_mode": _enum(payload.get("scoring_mode"), ("DEEPSEEK", "DEGRADED_LEXICON", "LEXICON")),
        "window_start": _timestamp(payload.get("window_start")),
        "cutoff_at": _timestamp(payload.get("cutoff_at")),
        **broad,
        "anchor_desc_zh": BROAD_ANCHOR_DESC[market],
        "sectors": {
            code: {
                "name_zh": SECTOR_NAMES[code],
                "name_en": SECTOR_EN_NAMES[code],
                "scope_zh": SECTOR_META[market][code]["scope"],
                "anchor_zh": SECTOR_META[market][code]["anchor"],
                "top_tickers": _top_tickers(_mapping(sectors.get(code)).get("top_tickers")),
                **_track(_mapping(sectors.get(code))),
            } for code in SECTOR_ORDER
        },
        "platforms": _platforms(_mapping(audit.get("scoring")), broad["effective_weights"]),
        "anchor_audit": _anchor_audit(_mapping(audit.get("anchor")), market),
        "status_flags": _flags(payload.get("status_flags")),
        "bull_bear_consensus": _bull_bear_consensus(_mapping(payload.get("bull_bear_consensus"))),
    }
    if market == "US":
        snapshot["apewisdom_top"] = _apewisdom_top(_mapping(audit.get("apewisdom_heat")), heat_limit, us_sectors)
    snapshot["takeaways"] = _takeaways(snapshot)
    return snapshot


def _ledger_points(market: str, ledger: Iterable[LedgerEntry | Mapping]) -> dict:
    points = {}
    for entry in ledger:
        if isinstance(entry, LedgerEntry):
            raw = {
                "market": entry.market.value, "trading_date": entry.trading_date.isoformat(),
                "post_counts": {sector.value: count for sector, count in entry.post_counts},
                **{key: getattr(entry, key) for key in (*SCORE_FIELDS, "volume_zscore_20d")},
            }
        else:
            raw = _mapping(entry)
        day = _date(raw.get("trading_date"))
        if day is None or raw.get("market", market) != market or raw.get("session", "close") != "close":
            continue
        points[day] = {
            **{key: _number(raw.get(key), 0, 100) for key in SCORE_FIELDS},
            "volume_zscore_20d": _number(raw.get("volume_zscore_20d")),
            "post_count": _count(_mapping(raw.get("post_counts")).get("BROAD_MARKET")),
        }
    return points


def _series(points: dict, days: list[str]) -> dict:
    return {
        "dates": days,
        **{key: [points[day].get(key) for day in days] for key in SERIES_FIELDS},
        "sectors": {
            code: {
                key: [points[day].get("sectors", {}).get(code, {}).get(key) for day in days]
                for key in SCORE_FIELDS
            } for code in SECTOR_ORDER
        },
    }


def _difference(current: float | None, previous: float | None) -> float | None:
    if current is None or previous is None:
        return None
    difference = current - previous
    return round(difference, 6) if isfinite(difference) else None


def _deltas(points: dict, days: list[str]) -> dict:
    previous = days[-2] if len(days) >= 2 else None
    latest = points[days[-1]] if days else {}
    baseline = points.get(previous, {})
    fields = {
        "composite_delta": "composite_score", "text_delta": "text_emotion_index",
        "anchor_delta": "anchor_score", "volume_z_delta": "volume_zscore_20d",
    }
    return {
        "prev_date": previous,
        **{name: _difference(latest.get(key), baseline.get(key)) for name, key in fields.items()},
    }


def _build_market(
    market: str, summaries: Iterable[Mapping], ledger: Iterable[LedgerEntry | Mapping],
    max_days: int, max_snapshots: int, us_sectors: Mapping[str, str] | None = None,
) -> dict:
    name_zh, name_en = MARKET_NAMES[market]
    by_session = {}
    for summary in summaries:
        raw = _mapping(summary)
        day = _date(raw.get("trading_date"))
        session = _enum(raw.get("session", "close"), ("close", "weekend"))
        if raw.get("market") == market and day is not None and session is not None:
            by_session[(day, session)] = raw
    order = sorted(by_session, key=lambda key: (key[0], key[1] == "close"), reverse=True)
    latest = _snapshot(by_session[order[0]], market, *order[0], heat_limit=15, us_sectors=us_sectors) if order else None
    latest_close = None
    points = _ledger_points(market, ledger)
    for key in order:
        day, session = key
        if session != "close":
            continue
        # The frozen close report is authoritative for values also recorded in the ledger.
        point = _track(by_session[key])
        sectors = _mapping(by_session[key].get("sectors"))
        point["sectors"] = {code: _track(_mapping(sectors.get(code))) for code in SECTOR_ORDER}
        points[day] = point
        if latest_close is None:
            latest_close = (
                latest if key == order[0]
                else _snapshot(by_session[key], market, *key, heat_limit=15, us_sectors=us_sectors)
            )
    days = sorted(points)
    delta_days = [day for day in days if day <= latest_close["trading_date"]] if latest_close else days
    return {
        "market": market, "name_zh": name_zh, "name_en": name_en, "has_data": bool(order or days),
        "latest": latest, "latest_close": latest_close, "deltas": _deltas(points, delta_days),
        "series": _series(points, days[max(0, len(days) - max_days):]),
        "snapshots": [
            latest if index == 0 else _snapshot(by_session[key], market, *key, heat_limit=10, us_sectors=us_sectors)
            for index, key in enumerate(order[:max_snapshots])
        ],
    }


def _health(platforms: Iterable[dict]) -> dict:
    counts = dict.fromkeys(HEALTH_FIELDS, 0)
    for platform in platforms:
        counts[PLATFORM_STATUS[platform["status"]]] += 1
        counts["total_platforms"] += 1
    return counts


def _alerts(market: str, latest: dict) -> list[dict]:
    divergence = list(latest.get("divergence_flags", []))
    for sector in latest.get("sectors", {}).values():
        divergence.extend(sector["divergence_flags"])
    severe = [code for code in latest.get("status_flags", []) if code in DANGER_FLAGS]
    return [
        {
            "market": market, "code": code, "meaning_zh": FLAG_NAMES[code],
            "level": "danger" if code in DANGER_FLAGS else "info" if code in INFO_FLAGS else "warn",
        }
        for code in dict.fromkeys((*severe, *divergence))
    ]


def build_site_view_model(
    us_summaries: Iterable[Mapping], cn_summaries: Iterable[Mapping],
    us_ledger: Iterable[LedgerEntry | Mapping], cn_ledger: Iterable[LedgerEntry | Mapping],
    *, generated_at_iso: str, max_days: int = 180, max_snapshots: int = 60,
    us_sectors: Mapping[str, str] | None = None,
) -> dict:
    """Build both markets from frozen close/weekend reports and close-only ledger history."""
    if any(type(limit) is not int or limit < 0 for limit in (max_days, max_snapshots)):
        raise ValueError("max_days and max_snapshots must be non-negative integers")
    generated = parse_utc_timestamp(generated_at_iso, "generated_at_iso")
    markets = {
        "US": _build_market("US", us_summaries, us_ledger, max_days, max_snapshots, us_sectors=us_sectors),
        "CN": _build_market("CN", cn_summaries, cn_ledger, max_days, max_snapshots),
    }
    us, cn = (markets[code]["latest"] or {} for code in MARKET_NAMES)
    us_score, cn_score = us.get("composite_score"), cn.get("composite_score")
    return {
        "schema_version": 1,
        "generated_at_utc": generated.isoformat(),
        "generated_at_beijing": generated.astimezone(BEIJING_TZ).isoformat(),
        "overview": {
            "us_latest_score": us_score, "cn_latest_score": cn_score,
            "score_spread_us_minus_cn": _difference(us_score, cn_score),
            "us_latest_date": us.get("trading_date"), "cn_latest_date": cn.get("trading_date"),
            "active_alerts": [*_alerts("US", us), *_alerts("CN", cn)],
            "health": _health((*us.get("platforms", ()), *cn.get("platforms", ()))),
        },
        "markets": markets,
    }


def build_public_site_summary(view_model: dict) -> dict:
    """Emit the lightweight latest-only public JSON companion."""
    markets = {}
    for code in MARKET_NAMES:
        latest = view_model["markets"][code]["latest"] or {}
        sectors = latest.get("sectors", {})
        markets[code] = {
            "trading_date": latest.get("trading_date"),
            "session": latest.get("session"),
            **{key: latest.get(key) for key in (*SCORE_FIELDS, "volume_zscore_20d", "post_count")},
            "sectors": {sector: sectors.get(sector, {}).get("composite_score") for sector in SECTOR_ORDER},
            "alerts": _alerts(code, latest),
            "health": _health(latest.get("platforms", ())),
        }
    return {
        "schema_version": 1,
        "generated_at_utc": view_model["generated_at_utc"],
        "generated_at_beijing": view_model["generated_at_beijing"],
        "markets": markets,
    }
