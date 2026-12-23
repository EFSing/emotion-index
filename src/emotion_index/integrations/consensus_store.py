"""Load 5-trading-day research SQLite posts/scores and run cached consensus attribution."""

from __future__ import annotations

import json
import sqlite3
from hashlib import sha256
from pathlib import Path
from typing import Iterable

from emotion_index.domain.market import EmotionState, Market, PostSentiment
from emotion_index.integrations.cn_catalog_sync import load_cn_stock_catalog
from emotion_index.integrations.deepseek_client import DeepSeekClient, DeepSeekUnavailable, PeakHoursError
from emotion_index.integrations.score_cache import ScoreCache, content_hash, normalize_text


def read_research_consensus_rows(
    runtime: Path, market: Market, *, as_of_date: str, window_days: int = 5,
) -> list[dict]:
    """Read up to window_days trading days of posts joined with scores from emotion_research_*.sqlite."""
    db_path = runtime / "artifacts" / "research" / market.value / f"emotion_research_{market.value}.sqlite"
    if not db_path.is_file():
        return []
    conn = sqlite3.connect(db_path.absolute().as_uri() + "?mode=ro", uri=True, timeout=15)
    try:
        day_rows = conn.execute(
            "SELECT DISTINCT trading_date FROM posts WHERE market=? AND trading_date<=? "
            "ORDER BY trading_date DESC LIMIT ?",
            (market.value, as_of_date, window_days),
        ).fetchall()
        days = [row[0] for row in day_rows]
        if not days:
            return []
        placeholders = ",".join("?" for _ in days)
        rows = conn.execute(
            f"""
            SELECT p.trading_date, p.content_hash, p.tickers_json,
                   s.emotion_state, s.confidence, s.reason_short
            FROM posts p
            LEFT JOIN scores s
              ON s.market = p.market AND s.content_hash = p.content_hash
            WHERE p.market = ? AND p.trading_date IN ({placeholders})
            """,
            (market.value, *days),
        ).fetchall()
        result: list[dict] = []
        for trading_date, chash, tickers_json, state_raw, conf, reason in rows:
            try:
                tickers = tuple(json.loads(tickers_json)) if tickers_json else ()
            except (ValueError, TypeError):
                tickers = ()
            state = None
            if isinstance(state_raw, str):
                try:
                    state = EmotionState(state_raw)
                except ValueError:
                    state = None
            result.append({
                "trading_date": str(trading_date),
                "content_hash": str(chash),
                "tickers": tickers,
                "emotion_state": state,
                "confidence": float(conf) if isinstance(conf, (int, float)) else None,
                "reason_short": reason if isinstance(reason, str) else None,
            })
        return result
    except sqlite3.Error:
        return []
    finally:
        conn.close()


def rows_from_live_scoring(
    trading_date: str, eligible_posts: Iterable, sentiments: Iterable[PostSentiment],
) -> list[dict]:
    """Convert today's in-memory eligible posts and sentiments into consensus rows."""
    by_post = {s.market_post: s for s in sentiments}
    rows: list[dict] = []
    for item in eligible_posts:
        post = item.post
        if not post.tickers:
            continue
        score = by_post.get(item)
        rows.append({
            "trading_date": trading_date,
            "content_hash": content_hash(post.platform, normalize_text(post.text)),
            "tickers": post.tickers,
            "emotion_state": score.emotion_state if score is not None else None,
            "confidence": score.confidence if score is not None else None,
            "reason_short": score.reason_short if score is not None else None,
        })
    return rows


def resolve_consensus_attributions(
    runtime: Path, market: Market, as_of_date: str, attribution_inputs: list[dict],
    *, allow_peak: bool = False, client: DeepSeekClient | None = None,
) -> tuple[dict[str, str], str]:
    """Fetch or load cached batch DeepSeek attributions; degrade silently on error/offline."""
    if not attribution_inputs:
        return {}, "NONE"
    payload_bytes = json.dumps(attribution_inputs, ensure_ascii=False, sort_keys=True).encode("utf-8")
    payload_hash = sha256(payload_bytes).hexdigest()
    cache_path = runtime / "cache" / "llm_scores.sqlite"
    try:
        with ScoreCache(cache_path) as cache:
            cached = cache.get_consensus_attributions(market, as_of_date, payload_hash)
            if cached is not None:
                return cached, "DEEPSEEK"
            ds_client = client or DeepSeekClient()
            generated = ds_client.summarize_consensus_attributions(attribution_inputs, allow_peak=allow_peak)
            cache.store_consensus_attributions(market, as_of_date, payload_hash, generated)
            return generated, "DEEPSEEK"
    except (DeepSeekUnavailable, PeakHoursError, OSError, ValueError):
        return {}, "FALLBACK"


def load_cn_display_names() -> dict[str, str]:
    catalog = load_cn_stock_catalog()
    names: dict[str, str] = {}
    names.update(catalog.get("indices") or {})
    names.update(catalog.get("stocks") or {})
    names.update(catalog.get("etfs") or {})
    return names


def load_cn_prefixed_display_codes() -> frozenset[str]:
    """Return canonical CN symbols that must keep exchange prefixes in consensus display."""
    catalog = load_cn_stock_catalog()
    indices = set((catalog.get("indices") or {}).keys())
    by_digits: dict[str, set[str]] = {}
    for section in ("stocks", "etfs", "indices"):
        for code in (catalog.get(section) or {}):
            if isinstance(code, str) and len(code) == 8:
                by_digits.setdefault(code[2:], set()).add(code)
    colliding = {
        code
        for codes in by_digits.values()
        if len(codes) > 1
        for code in codes
    }
    return frozenset(indices | colliding)
