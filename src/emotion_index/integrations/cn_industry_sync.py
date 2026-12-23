"""Pure-stdlib A-share industry catalog sync (THS fuyao primary, Sina fallback)."""

from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
from pathlib import Path
from typing import Callable, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from emotion_index.domain.models import parse_utc_timestamp
from emotion_index.domain.ticker_extractor import normalize_cn_symbol
from emotion_index.integrations.cn_catalog_sync import canonical_cn_code
from emotion_index.integrations.storage import atomic_replace_bytes

CATALOG_PATH = Path("configs/cn_industry_catalog.json")
THS_BASE_URL = "https://fuyao.aicubes.cn"
THS_INDEX_LIST_PATH = "/api/a-share-index/catalog/ths-index-list?tag=industry"
THS_STOCK_LIST_PATH = "/api/a-share-index/constituents/ths-stock-list"
SINA_HY_LIST_URL = "https://vip.stock.finance.sina.com.cn/q/view/newSinaHy.php"
SINA_HQ_URL = "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData"
THS_881_RE = re.compile(r"^881\d{3}\.TI$")
DEFAULT_TIMEOUT = 20.0
USER_AGENT = "Mozilla/5.0 (compatible; emotion-index/1.0)"
DEFAULT_MAX_AGE_DAYS = 7


def _hithink_api_key(env: Mapping[str, str] | None = None) -> str:
    source = os.environ if env is None else env
    key = source.get("EMOTION_INDEX_HITHINK_API_KEY", "").strip()
    if not key:
        key = source.get("HITHINK_FINANCE_API_KEY", "").strip()
    return key


def _http_get_bytes(
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    retries: int = 3,
    base_backoff: float = 0.6,
) -> bytes:
    req_headers = {"User-Agent": USER_AGENT}
    if headers:
        req_headers.update(headers)
    request = Request(url, headers=req_headers)
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        try:
            with urlopen(request, timeout=timeout) as response:
                return response.read()
        except HTTPError as error:
            status = error.code
            error.close()
            last_error = error
            if status in {429, 500, 502, 503, 504} and attempt < retries:
                time.sleep(base_backoff * (2 ** attempt))
                continue
            raise
        except (OSError, HTTPException, URLError) as error:
            last_error = error
            if attempt < retries:
                time.sleep(base_backoff * (2 ** attempt))
                continue
            raise
    assert last_error is not None
    raise last_error


def _fetch_ths_json(path: str, api_key: str, timeout: float) -> dict:
    body = _http_get_bytes(
        f"{THS_BASE_URL}{path}",
        headers={"X-api-key": api_key, "Accept": "application/json"},
        timeout=timeout,
    )
    payload = json.loads(body.decode("utf-8", errors="replace"))
    if not isinstance(payload, dict):
        raise ValueError("Invalid THS industry response payload")
    code = payload.get("code")
    if code not in (0, "0", None):
        raise ValueError(f"THS industry API error code: {code}")
    return payload


def fetch_cn_industries_ths(
    api_key: str,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    delay_seconds: float = 0.12,
    fetcher: Callable[[str, str, float], dict] | None = None,
    now: Callable[[], datetime] | None = None,
    min_industries: int = 80,
    min_stocks: int = 4000,
) -> dict:
    """Fetch all THS 881xxx.TI level-2 industries and constituents from fuyao.aicubes.cn."""
    if not api_key:
        raise ValueError("Hithink API key is required for THS industry sync")
    get_json = fetcher or _fetch_ths_json
    idx_payload = get_json(THS_INDEX_LIST_PATH, api_key, timeout)
    idx_data = idx_payload.get("data") if isinstance(idx_payload.get("data"), dict) else {}
    raw_items = idx_data.get("item") if isinstance(idx_data.get("item"), list) else []

    industries: dict[str, str] = {}
    for row in raw_items:
        if not isinstance(row, dict):
            continue
        code = str(row.get("thscode") or "").strip().upper()
        name = "".join(str(row.get("name") or "").split())
        if THS_881_RE.fullmatch(code) and name:
            industries[code] = name
    industries = dict(sorted(industries.items()))
    if len(industries) < min_industries:
        raise ValueError(f"Insufficient THS 881xxx.TI industries fetched: {len(industries)}")

    stock_industries: dict[str, str] = {}
    for idx, (code, industry_name) in enumerate(industries.items()):
        if idx > 0 and delay_seconds > 0:
            time.sleep(delay_seconds)
        query = urlencode({"thscode": code})
        const_payload = get_json(f"{THS_STOCK_LIST_PATH}?{query}", api_key, timeout)
        const_data = const_payload.get("data") if isinstance(const_payload.get("data"), dict) else {}
        members = const_data.get("item") if isinstance(const_data.get("item"), list) else []
        for member in members:
            if not isinstance(member, dict):
                continue
            raw_sym = str(member.get("thscode") or "").strip()
            canonical = normalize_cn_symbol(raw_sym)
            if canonical is None:
                ticker = str(member.get("ticker") or "").strip()
                canonical = canonical_cn_code(ticker)
            if canonical and canonical not in stock_industries:
                stock_industries[canonical] = industry_name

    if len(stock_industries) < min_stocks:
        raise ValueError(f"Insufficient THS constituent stocks fetched: {len(stock_industries)}")

    stamp = (now() if now is not None else datetime.now(timezone.utc)).astimezone(timezone.utc)
    return {
        "updated_at": stamp.isoformat(),
        "source": "ths_fuyao",
        "industries": industries,
        "stock_industries": dict(sorted(stock_industries.items())),
    }


def _fetch_sina_text(url: str, timeout: float) -> bytes:
    return _http_get_bytes(
        url,
        headers={"Referer": "https://finance.sina.com.cn/", "Accept": "application/json,*/*"},
        timeout=timeout,
    )


def fetch_cn_industries_sina(
    *,
    timeout: float = DEFAULT_TIMEOUT,
    delay_seconds: float = 0.08,
    fetcher: Callable[[str, float], bytes] | None = None,
    now: Callable[[], datetime] | None = None,
    min_industries: int = 30,
    min_stocks: int = 3000,
) -> dict:
    """Fallback A-share industry catalog fetched from Sina Finance public endpoints."""
    get_bytes = fetcher or _fetch_sina_text
    raw_text = get_bytes(SINA_HY_LIST_URL, timeout).decode("gb18030", errors="replace")
    match = re.search(r"\{.*\}", raw_text, re.DOTALL)
    if not match:
        raise ValueError("Invalid Sina industry list payload")
    hy_map = json.loads(match.group(0))
    if not isinstance(hy_map, dict):
        raise ValueError("Invalid Sina industry map")

    industries: dict[str, str] = {}
    for node_code, desc in hy_map.items():
        if not isinstance(node_code, str) or not isinstance(desc, str):
            continue
        parts = desc.split(",")
        if len(parts) >= 2 and parts[1].strip():
            industries[node_code.strip()] = parts[1].strip()
    industries = dict(sorted(industries.items()))
    if len(industries) < min_industries:
        raise ValueError(f"Insufficient Sina industries fetched: {len(industries)}")

    stock_industries: dict[str, str] = {}
    for idx, (node_code, industry_name) in enumerate(industries.items()):
        if idx > 0 and delay_seconds > 0:
            time.sleep(delay_seconds)
        for page in range(1, 20):
            if page > 1 and delay_seconds > 0:
                time.sleep(delay_seconds)
            params = urlencode({
                "page": page,
                "num": 100,
                "sort": "symbol",
                "asc": 1,
                "node": node_code,
            })
            body = get_bytes(f"{SINA_HQ_URL}?{params}", timeout).decode("utf-8", errors="replace")
            rows = json.loads(body)
            if not isinstance(rows, list) or not rows:
                break
            added = 0
            for row in rows:
                if not isinstance(row, dict):
                    continue
                sym = str(row.get("symbol") or row.get("code") or "").strip()
                canonical = canonical_cn_code(sym)
                if canonical and canonical not in stock_industries:
                    stock_industries[canonical] = industry_name
                    added += 1
            if len(rows) < 100 or added == 0:
                break

    if len(stock_industries) < min_stocks:
        raise ValueError(f"Insufficient Sina constituent stocks fetched: {len(stock_industries)}")

    stamp = (now() if now is not None else datetime.now(timezone.utc)).astimezone(timezone.utc)
    return {
        "updated_at": stamp.isoformat(),
        "source": "sina_fallback",
        "industries": industries,
        "stock_industries": dict(sorted(stock_industries.items())),
    }


def build_cn_industry_catalog(
    *,
    env: Mapping[str, str] | None = None,
    allow_fallback: bool = True,
    timeout: float = DEFAULT_TIMEOUT,
    delay_seconds: float = 0.12,
    ths_fetcher: Callable[[str, str, float], dict] | None = None,
    sina_fetcher: Callable[[str, float], bytes] | None = None,
    now: Callable[[], datetime] | None = None,
) -> dict:
    """Build CN industry catalog using THS primary source and Sina free fallback."""
    api_key = _hithink_api_key(env)
    ths_error: str | None = None
    if api_key:
        try:
            return fetch_cn_industries_ths(
                api_key, timeout=timeout, delay_seconds=delay_seconds, fetcher=ths_fetcher, now=now,
            )
        except (OSError, HTTPException, HTTPError, URLError, ValueError, KeyError, TypeError) as error:
            ths_error = type(error).__name__
            if not allow_fallback:
                raise RuntimeError(f"同花顺行业词典同步失败（{ths_error}）") from None
    elif not allow_fallback:
        raise RuntimeError("未配置 EMOTION_INDEX_HITHINK_API_KEY 或 HITHINK_FINANCE_API_KEY。")

    return fetch_cn_industries_sina(
        timeout=timeout, delay_seconds=min(delay_seconds, 0.08), fetcher=sina_fetcher, now=now,
    )


def sync_cn_industry_catalog(
    target_path: Path = CATALOG_PATH,
    *,
    env: Mapping[str, str] | None = None,
    allow_fallback: bool = True,
    timeout: float = DEFAULT_TIMEOUT,
    delay_seconds: float = 0.12,
    ths_fetcher: Callable[[str, str, float], dict] | None = None,
    sina_fetcher: Callable[[str, float], bytes] | None = None,
    now: Callable[[], datetime] | None = None,
) -> dict:
    """Fetch and atomically write CN industry catalog JSON."""
    catalog = build_cn_industry_catalog(
        env=env,
        allow_fallback=allow_fallback,
        timeout=timeout,
        delay_seconds=delay_seconds,
        ths_fetcher=ths_fetcher,
        sina_fetcher=sina_fetcher,
        now=now,
    )
    payload = (json.dumps(catalog, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    atomic_replace_bytes(target_path, payload)
    return catalog


def _read_catalog_file(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        stock_industries = data.get("stock_industries")
        industries = data.get("industries")
        if not isinstance(stock_industries, dict) or not isinstance(industries, dict):
            return None
        return {
            "updated_at": data.get("updated_at"),
            "source": str(data.get("source") or "unknown"),
            "industries": {str(k): str(v) for k, v in industries.items()},
            "stock_industries": {str(k).upper(): str(v) for k, v in stock_industries.items()},
        }
    except (OSError, ValueError, TypeError):
        return None


def _parse_updated_at(raw: object) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return parse_utc_timestamp(raw, "updated_at")
    except ValueError:
        return None


def load_cn_industry_catalog(
    runtime: Path | None = None, *, baseline_path: Path = CATALOG_PATH,
) -> dict:
    """Load baseline CN industry catalog, preferring a newer runtime cache when present."""
    baseline = _read_catalog_file(baseline_path)
    runtime_cache = _read_catalog_file(runtime / "cache" / "cn_industry_catalog.json") if runtime else None
    if baseline and runtime_cache:
        base_ts = _parse_updated_at(baseline.get("updated_at"))
        cache_ts = _parse_updated_at(runtime_cache.get("updated_at"))
        if cache_ts is not None and (base_ts is None or cache_ts >= base_ts):
            return runtime_cache
        return baseline
    if runtime_cache:
        return runtime_cache
    if baseline:
        return baseline
    return {"updated_at": None, "source": "empty", "industries": {}, "stock_industries": {}}


def maybe_refresh_cn_industry_catalog(
    runtime: Path,
    *,
    now: datetime,
    max_age_days: int = DEFAULT_MAX_AGE_DAYS,
    allow_network: bool = True,
    env: Mapping[str, str] | None = None,
    baseline_path: Path = CATALOG_PATH,
) -> dict:
    """Refresh runtime CN industry cache at most weekly; silently fall back on any error."""
    current = load_cn_industry_catalog(runtime, baseline_path=baseline_path)
    if not allow_network:
        return current
    updated = _parse_updated_at(current.get("updated_at"))
    if updated is not None and (now.astimezone(timezone.utc) - updated) <= timedelta(days=max_age_days):
        return current
    cache_path = runtime / "cache" / "cn_industry_catalog.json"
    try:
        return sync_cn_industry_catalog(
            cache_path,
            env=env,
            allow_fallback=True,
            now=lambda: now,
        )
    except (OSError, HTTPException, HTTPError, URLError, ValueError, RuntimeError, KeyError, TypeError):
        return current
