"""Pure-stdlib CN dragon-tiger list (龙虎榜) fetcher, per-day cache, and PIT 5-day aggregator."""

from __future__ import annotations

import json
import os
import time
from datetime import date, timedelta
from http.client import HTTPException
from pathlib import Path
from typing import Callable, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from emotion_index.domain.holidays import is_market_trading_day, parse_holiday_dates
from emotion_index.domain.market import Market
from emotion_index.domain.ticker_extractor import normalize_cn_symbol
from emotion_index.integrations.cn_catalog_sync import canonical_cn_code
from emotion_index.integrations.storage import atomic_replace_bytes

THS_LHB_URL = "https://fuyao.aicubes.cn/api/a-share/special-data/dragon-tiger-list"
EM_LHB_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
DEFAULT_TIMEOUT = 15.0
USER_AGENT = "Mozilla/5.0 (compatible; emotion-index/1.0)"
DEFAULT_WINDOW_DAYS = 5
MAX_EM_PAGES = 5


def _hithink_api_key(env: Mapping[str, str] | None = None) -> str:
    source = os.environ if env is None else env
    key = source.get("EMOTION_INDEX_HITHINK_API_KEY", "").strip()
    if not key:
        key = source.get("HITHINK_FINANCE_API_KEY", "").strip()
    return key


def configured_cn_extra_holidays(env: Mapping[str, str] | None = None) -> frozenset[date]:
    source = os.environ if env is None else env
    return parse_holiday_dates(
        source.get("EMOTION_INDEX_CN_MARKET_HOLIDAYS", ""),
        "EMOTION_INDEX_CN_MARKET_HOLIDAYS",
    )


def _iso_date_prefix(value: object) -> str:
    if not isinstance(value, str):
        return ""
    stripped = value.strip()
    return stripped[:10] if len(stripped) >= 10 else ""


def _is_valid_non_empty_day_doc(doc: object, expected_day: date) -> bool:
    if not isinstance(doc, dict) or doc.get("non_trading_day"):
        return False
    if _iso_date_prefix(doc.get("trade_date")) != expected_day.isoformat():
        return False
    items = doc.get("items")
    return isinstance(items, dict) and bool(items)


def _safe_float(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num != num or num in (float("inf"), float("-inf")):
        return None
    return num


def _http_get_json(url: str, *, headers: Mapping[str, str] | None = None, timeout: float = DEFAULT_TIMEOUT) -> dict:
    req_headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    request = Request(url, headers=req_headers)
    last_error: Exception | None = None
    for attempt in range(2):
        try:
            with urlopen(request, timeout=timeout) as response:
                data = json.loads(response.read().decode("utf-8", errors="replace"))
                if not isinstance(data, dict):
                    raise ValueError("Invalid dragon-tiger JSON payload")
                return data
        except HTTPError as error:
            status = error.code
            error.close()
            last_error = error
            if status in {429, 500, 502, 503, 504} and attempt == 0:
                time.sleep(0.5)
                continue
            raise
        except (OSError, HTTPException, URLError, ValueError) as error:
            last_error = error
            if attempt == 0:
                time.sleep(0.5)
                continue
            raise
    assert last_error is not None
    raise last_error


def deduplicate_dragon_tiger_day_items(items: list[dict]) -> dict[str, dict]:
    """Merge duplicate same-day records for one stock into a single entry.

    Prefers range_days == 1 over multi-day records; within the same range_days
    picks the entry with the largest abs(net_value). Never sums amounts across rows.
    """
    grouped: dict[str, list[dict]] = {}
    for row in items:
        if not isinstance(row, dict):
            continue
        raw_sym = str(row.get("symbol") or row.get("thscode") or row.get("ticker") or "").strip()
        canonical = normalize_cn_symbol(raw_sym) or canonical_cn_code(raw_sym)
        if not canonical:
            continue
        grouped.setdefault(canonical, []).append(row)

    merged: dict[str, dict] = {}
    for canonical, rows in grouped.items():
        def _rank(entry: dict) -> tuple[int, float]:
            rd = entry.get("range_days")
            is_one_day = 0 if (isinstance(rd, int) and rd == 1) else 1
            net_abs = abs(_safe_float(entry.get("net_value")) or 0.0)
            return (is_one_day, -net_abs)

        ordered = sorted(rows, key=_rank)
        winner = ordered[0]
        limit_reason = str(winner.get("limit_reason") or "").strip()
        if not limit_reason:
            for alt in ordered[1:]:
                alt_reason = str(alt.get("limit_reason") or "").strip()
                if alt_reason:
                    limit_reason = alt_reason
                    break
        org_val = _safe_float(winner.get("org_net_value"))
        hot_val = _safe_float(winner.get("hot_money_net_value"))
        net_val = _safe_float(winner.get("net_value"))
        range_days = winner.get("range_days")
        merged[canonical] = {
            "symbol": canonical,
            "name": str(winner.get("name") or "").strip(),
            "range_days": range_days if isinstance(range_days, int) and range_days > 0 else 1,
            "net_value": net_val,
            "org_net_value": org_val,
            "hot_money_net_value": hot_val,
            "limit_reason": limit_reason,
        }
    return dict(sorted(merged.items()))


def _parse_ths_items(payload: dict, expected_day: date) -> tuple[bool, dict[str, dict]]:
    """Return (non_trading_day, deduplicated_items_by_symbol) strictly matching expected_day."""
    code = payload.get("code")
    if code in (1002, "1002"):
        return True, {}
    if code not in (0, "0"):
        raise ValueError(f"THS dragon-tiger error code: {code}")
    data = payload.get("data")
    if not isinstance(data, dict):
        return False, {}
    expected_iso = expected_day.isoformat()
    if _iso_date_prefix(data.get("trade_date")) != expected_iso:
        return False, {}
    raw_items = data.get("stock_items")
    if not isinstance(raw_items, list):
        return False, {}
    normalized: list[dict] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        item_td = item.get("trade_date")
        if item_td is not None and str(item_td).strip():
            if _iso_date_prefix(item_td) != expected_iso:
                continue
        raw_sym = str(item.get("thscode") or item.get("ticker") or "").strip()
        rd = item.get("range_days")
        normalized.append({
            "symbol": raw_sym,
            "name": item.get("name") or "",
            "range_days": int(rd) if isinstance(rd, (int, float)) and not isinstance(rd, bool) and int(rd) > 0 else 1,
            "net_value": _safe_float(item.get("net_value")),
            "org_net_value": _safe_float(item.get("org_net_value")),
            "hot_money_net_value": _safe_float(item.get("hot_money_net_value")),
            "limit_reason": str(item.get("limit_reason") or "").strip(),
        })
    return False, deduplicate_dragon_tiger_day_items(normalized)


def _fetch_ths_day(day: date, api_key: str, *, timeout: float = DEFAULT_TIMEOUT) -> dict:
    query = urlencode({"board_type": "all", "date": day.isoformat()})
    payload = _http_get_json(
        f"{THS_LHB_URL}?{query}",
        headers={"X-api-key": api_key},
        timeout=timeout,
    )
    non_trading, items = _parse_ths_items(payload, day)
    return {
        "trade_date": day.isoformat(),
        "source": "ths_fuyao",
        "non_trading_day": non_trading,
        "items": items,
    }


def _infer_em_range_days(explanation: str) -> int:
    if any(token in explanation for token in ("连续三个", "连续3个", "3个交易日", "三个交易日")):
        return 3
    return 1


def _fetch_eastmoney_day(day: date, *, timeout: float = DEFAULT_TIMEOUT) -> dict:
    expected_iso = day.isoformat()
    all_rows: list[dict] = []
    for page in range(1, MAX_EM_PAGES + 1):
        params = urlencode({
            "reportName": "RPT_DAILYBILLBOARD_DETAILSNEW",
            "columns": "ALL",
            "pageSize": 200,
            "pageNumber": page,
            "filter": f"(TRADE_DATE='{expected_iso}')",
        })
        payload = _http_get_json(f"{EM_LHB_URL}?{params}", timeout=timeout)
        result = payload.get("result")
        if not isinstance(result, dict):
            break
        data = result.get("data")
        if not isinstance(data, list) or not data:
            break
        for row in data:
            if not isinstance(row, dict):
                continue
            if _iso_date_prefix(row.get("TRADE_DATE")) != expected_iso:
                continue
            secucode = str(row.get("SECUCODE") or row.get("SECURITY_CODE") or "").strip()
            explanation = str(row.get("EXPLANATION") or "").strip()
            all_rows.append({
                "symbol": secucode,
                "name": str(row.get("SECURITY_NAME_ABBR") or "").strip(),
                "range_days": _infer_em_range_days(explanation),
                "net_value": _safe_float(row.get("BILLBOARD_NET_AMT")),
                "org_net_value": None,
                "hot_money_net_value": None,
                "limit_reason": explanation,
            })
        pages = result.get("pages")
        if not isinstance(pages, int) or page >= pages or len(data) < 200:
            break
    return {
        "trade_date": expected_iso,
        "source": "eastmoney_fallback",
        "non_trading_day": False,
        "items": deduplicate_dragon_tiger_day_items(all_rows),
    }


def fetch_cn_dragon_tiger_day(
    day: date,
    *,
    env: Mapping[str, str] | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    ths_fetcher: Callable[[date, str], dict] | None = None,
    em_fetcher: Callable[[date], dict] | None = None,
) -> dict | None:
    """Fetch one day's dragon-tiger list (THS primary, Eastmoney fallback).

    Returns a non-trading-day marker directly for THS code 1002 without falling back.
    Returns None when neither source yields valid non-empty records for `day`.
    """
    api_key = _hithink_api_key(env)
    get_ths = ths_fetcher or (lambda d, k: _fetch_ths_day(d, k, timeout=timeout))
    get_em = em_fetcher or (lambda d: _fetch_eastmoney_day(d, timeout=timeout))
    if api_key:
        try:
            doc = get_ths(day, api_key)
            if isinstance(doc, dict) and doc.get("non_trading_day"):
                return doc
            if _is_valid_non_empty_day_doc(doc, day):
                return doc
        except (OSError, HTTPException, HTTPError, URLError, ValueError, KeyError, TypeError):
            pass
    try:
        doc = get_em(day)
        if _is_valid_non_empty_day_doc(doc, day):
            return doc
    except (OSError, HTTPException, HTTPError, URLError, ValueError, KeyError, TypeError):
        return None
    return None


def recent_cn_trading_days(
    report_date: date,
    *,
    count: int = DEFAULT_WINDOW_DAYS,
    extra_holidays: frozenset[date] = frozenset(),
) -> tuple[date, ...]:
    """Return up to `count` CN trading days <= report_date in ascending order."""
    if count <= 0:
        return ()
    days: list[date] = []
    cursor = report_date
    for _ in range(count * 10):
        if is_market_trading_day(Market.CN, cursor, extra_holidays=extra_holidays):
            days.append(cursor)
            if len(days) >= count:
                break
        cursor -= timedelta(days=1)
    return tuple(reversed(days))


def _load_cached_day(cache_path: Path, expected_day: date) -> dict | None:
    if not cache_path.is_file():
        return None
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        if not _is_valid_non_empty_day_doc(data, expected_day):
            return None
        return data
    except (OSError, ValueError, TypeError):
        return None


def aggregate_dragon_tiger_window(
    day_docs: Mapping[str, dict],
    report_date: date,
    *,
    window_days: tuple[date, ...] | None = None,
) -> dict[str, dict]:
    """Aggregate cached day documents into per-symbol PIT 5-trading-day dragon-tiger flags."""
    report_iso = report_date.isoformat()
    allowed_days = (
        {d.isoformat() for d in window_days if d <= report_date}
        if window_days is not None
        else {iso for iso in day_docs if iso <= report_iso}
    )
    if not allowed_days:
        return {}

    per_symbol: dict[str, list[tuple[str, dict]]] = {}
    for iso in sorted(allowed_days):
        doc = day_docs.get(iso)
        if not isinstance(doc, dict) or doc.get("non_trading_day"):
            continue
        raw_items = doc.get("items")
        if not isinstance(raw_items, dict):
            continue
        # Ensure strict single-day deduplication even for manually supplied cache docs
        deduped = deduplicate_dragon_tiger_day_items(
            [{**val, "symbol": sym} for sym, val in raw_items.items() if isinstance(val, dict)]
        )
        for canonical, entry in deduped.items():
            per_symbol.setdefault(canonical, []).append((iso, entry))

    aggregated: dict[str, dict] = {}
    for canonical, history in per_symbol.items():
        # history is sorted ascending by trading day; last item is latest_date <= report_date
        latest_date, latest_entry = history[-1]
        org_val = _safe_float(latest_entry.get("org_net_value"))
        hot_val = _safe_float(latest_entry.get("hot_money_net_value"))
        has_org = org_val is not None and abs(org_val) > 0.0
        has_hot = hot_val is not None and abs(hot_val) > 0.0
        aggregated[canonical] = {
            "on_latest_day": latest_date == report_iso,
            "appearances": len(history),
            "latest_date": latest_date,
            "has_org": has_org,
            "org_net_value": org_val if has_org else None,
            "has_hot_money": has_hot,
            "hot_money_net_value": hot_val if has_hot else None,
            "limit_reason": str(latest_entry.get("limit_reason") or "").strip(),
        }
    return dict(sorted(aggregated.items()))


def load_cn_dragon_tiger_window(
    runtime: Path,
    report_date: date,
    *,
    today: date | None = None,
    allow_fetch: bool = True,
    count: int = DEFAULT_WINDOW_DAYS,
    env: Mapping[str, str] | None = None,
    extra_holidays: frozenset[date] | None = None,
    delay_seconds: float = 0.15,
    ths_fetcher: Callable[[date, str], dict] | None = None,
    em_fetcher: Callable[[date], dict] | None = None,
) -> dict[str, dict]:
    """Load strict PIT 5-trading-day CN dragon-tiger aggregation with atomic per-day caching.

    When `allow_fetch=True`, any missing cached trading day in the window (<= report_date and
    <= today when provided) is fetched on demand. Already-cached days are never re-fetched,
    and empty, non-trading-day, or error responses are never persisted to disk.
    """
    cache_dir = runtime / "cache" / "cn_dragon_tiger"
    effective_holidays = (
        configured_cn_extra_holidays(env) if extra_holidays is None else extra_holidays
    )
    window_days = recent_cn_trading_days(report_date, count=count, extra_holidays=effective_holidays)
    day_docs: dict[str, dict] = {}
    fetched_any = False
    for day in window_days:
        cache_path = cache_dir / f"{day.isoformat()}.json"
        cached = _load_cached_day(cache_path, day)
        if cached is not None:
            day_docs[day.isoformat()] = cached
            continue
        if allow_fetch and day <= report_date and (today is None or day <= today):
            if fetched_any and delay_seconds > 0:
                time.sleep(delay_seconds)
            fetched_any = True
            fetched = fetch_cn_dragon_tiger_day(
                day, env=env, ths_fetcher=ths_fetcher, em_fetcher=em_fetcher,
            )
            if _is_valid_non_empty_day_doc(fetched, day):
                assert fetched is not None
                day_docs[day.isoformat()] = fetched
                try:
                    payload = (json.dumps(fetched, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
                    atomic_replace_bytes(cache_path, payload)
                except OSError:
                    pass
    return aggregate_dragon_tiger_window(day_docs, report_date, window_days=window_days)
