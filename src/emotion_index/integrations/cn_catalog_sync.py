"""Pure-stdlib A-share and ETF master catalog fetcher and loader."""

from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone
from functools import lru_cache
from http.client import HTTPException
from pathlib import Path
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from emotion_index.integrations.storage import atomic_replace_bytes

CATALOG_PATH = Path("configs/cn_stock_catalog.json")
SINA_HQ_URL = "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData"
STOCK_NODE = "hs_a"
ETF_NODE = "etf_hq_fund"
PAGE_SIZE = 100
MAX_PAGES = 100
DEFAULT_TIMEOUT = 15.0
USER_AGENT = "Mozilla/5.0 (compatible; emotion-index/1.0)"
CODE6_RE = re.compile(r"^\d{6}$")
SYMBOL_RE = re.compile(r"^(SH|SZ|BJ)(\d{6})$", re.IGNORECASE)

DEFAULT_CN_INDICES: dict[str, str] = {
    "SH000001": "上证指数",
    "SZ399001": "深证成指",
    "SZ399006": "创业板指",
    "SH000300": "沪深300",
    "SH000905": "中证500",
    "SH000688": "科创50",
    "SH000852": "中证1000",
    "SH000016": "上证50",
    "BJ899050": "北证50",
    "SZ399005": "中小100",
    "SZ399300": "沪深300",
    "SZ399008": "中小300",
    "SH000002": "A股指数",
    "SH000985": "中证全指",
}

DEFAULT_CN_ALIASES: dict[str, str] = {
    "茅台": "SH600519",
    "宁王": "SZ300750",
    "宁德": "SZ300750",
    "寒王": "SH688256",
    "招行": "SH600036",
    "工行": "SH601398",
    "农行": "SH601288",
    "建行": "SH601939",
    "中行": "SH601988",
    "交行": "SH601328",
    "邮储": "SH601658",
    "中芯": "SH688981",
    "东财": "SZ300059",
    "迈瑞": "SZ300760",
    "海康": "SZ002415",
    "药明": "SH603259",
    "立讯": "SZ002475",
    "比王": "SZ002594",
    "迪王": "SZ002594",
    "老窖": "SZ000568",
    "中际": "SZ300308",
    "旭创": "SZ300308",
    "天孚": "SZ300394",
    "富联": "SH601138",
    "海光": "SH688041",
    "华创": "SZ002371",
    "曙光": "SH603019",
    "兆易": "SH603986",
    "紫金": "SH601899",
    "长电": "SH600584",
    "神华": "SH601088",
    "中移动": "SH600941",
    "中海油": "SH600938",
    "中石油": "SH601857",
    "中石化": "SH600028",
    "格力": "SZ000651",
    "美的": "SZ000333",
    "伊利": "SH600887",
    "恒瑞": "SH600276",
    "隆基": "SH601012",
    "万科": "SZ000002",
    "讯飞": "SZ002230",
    "沪深300ETF": "SH510300",
    "创业板ETF": "SZ159915",
    "科创50ETF": "SH588000",
    "中证500ETF": "SH510500",
    "中证1000ETF": "SH512100",
    "中证2000ETF": "SH563300",
    "证券ETF": "SH512880",
    "券商ETF": "SH512000",
    "银行ETF": "SH512800",
    "红利ETF": "SH510880",
    "半导体ETF": "SH512480",
    "芯片ETF": "SZ159995",
    "医药ETF": "SH512010",
    "白酒ETF": "SH512690",
    "新能源ETF": "SH516160",
    "恒生科技ETF": "SH513130",
    "纳指ETF": "SH513100",
    "标普500ETF": "SH513500",
}


def canonical_cn_code(symbol_or_code: str) -> str | None:
    raw = symbol_or_code.strip().upper()
    m = SYMBOL_RE.fullmatch(raw)
    if m:
        return f"{m.group(1)}{m.group(2)}"
    if CODE6_RE.fullmatch(raw):
        first = raw[0]
        if first in {"4", "8", "9"}:
            return f"BJ{raw}"
        if first in {"5", "6"}:
            return f"SH{raw}"
        if first in {"0", "1", "2", "3"}:
            return f"SZ{raw}"
    return None


def _fetch_json(url: str, timeout: float) -> object:
    request = Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Referer": "https://finance.sina.com.cn/",
        },
    )
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            with urlopen(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8", errors="replace"))
        except (OSError, HTTPException, HTTPError, URLError, ValueError) as error:
            last_error = error
            if attempt < 2:
                time.sleep(0.5 * (attempt + 1))
    assert last_error is not None
    raise last_error


def _fetch_sina_node(
    node: str, *, timeout: float = DEFAULT_TIMEOUT, fetcher: Callable[[str, float], object] = _fetch_json,
    delay_seconds: float = 0.08,
) -> dict[str, str]:
    items: dict[str, str] = {}
    for page in range(1, MAX_PAGES + 1):
        if page > 1 and delay_seconds > 0:
            time.sleep(delay_seconds)
        params = urlencode({
            "page": page,
            "num": PAGE_SIZE,
            "sort": "symbol",
            "asc": 1,
            "node": node,
        })
        rows = fetcher(f"{SINA_HQ_URL}?{params}", timeout)
        if not isinstance(rows, list) or not rows:
            break
        added = 0
        for row in rows:
            if not isinstance(row, dict):
                continue
            sym = str(row.get("symbol") or row.get("code") or "").strip()
            name = str(row.get("name") or "").strip()
            canonical = canonical_cn_code(sym)
            if canonical and name and name != "-":
                if canonical not in items:
                    added += 1
                items[canonical] = name
        if len(rows) < PAGE_SIZE or added == 0:
            break
    return dict(sorted(items.items()))


def build_cn_stock_catalog(
    *, timeout: float = DEFAULT_TIMEOUT, fetcher: Callable[[str, float], object] = _fetch_json,
    now: Callable[[], datetime] | None = None, delay_seconds: float = 0.08,
) -> dict:
    stocks = _fetch_sina_node(STOCK_NODE, timeout=timeout, fetcher=fetcher, delay_seconds=delay_seconds)
    etfs = _fetch_sina_node(ETF_NODE, timeout=timeout, fetcher=fetcher, delay_seconds=delay_seconds)
    if len(stocks) < 4000 or len(etfs) < 200:
        raise ValueError(f"Insufficient CN catalog entries fetched: stocks={len(stocks)}, etfs={len(etfs)}")
    indices = dict(sorted(DEFAULT_CN_INDICES.items()))
    all_codes = set(stocks) | set(etfs) | set(indices)
    aliases = {
        alias: code for alias, code in DEFAULT_CN_ALIASES.items()
        if code in all_codes
    }
    timestamp = (now() if now is not None else datetime.now(timezone.utc)).astimezone(timezone.utc)
    return {
        "updated_at": timestamp.isoformat(),
        "stocks": stocks,
        "etfs": etfs,
        "indices": indices,
        "aliases": aliases,
    }


def sync_cn_stock_catalog(
    target_path: Path = CATALOG_PATH, *, timeout: float = DEFAULT_TIMEOUT,
    fetcher: Callable[[str, float], object] = _fetch_json,
    now: Callable[[], datetime] | None = None, delay_seconds: float = 0.08,
) -> dict | None:
    """Atomically refresh CN stock catalog; silently keep existing file on failure."""
    try:
        catalog = build_cn_stock_catalog(
            timeout=timeout, fetcher=fetcher, now=now, delay_seconds=delay_seconds,
        )
        payload = (json.dumps(catalog, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        atomic_replace_bytes(target_path, payload)
        load_cn_stock_catalog.cache_clear()
        return catalog
    except (OSError, HTTPException, HTTPError, URLError, ValueError, KeyError, TypeError):
        return None


@lru_cache(maxsize=4)
def load_cn_stock_catalog(path: Path = CATALOG_PATH) -> dict:
    if not path.is_file():
        return {
            "updated_at": None,
            "stocks": {},
            "etfs": {},
            "indices": dict(sorted(DEFAULT_CN_INDICES.items())),
            "aliases": dict(DEFAULT_CN_ALIASES),
        }
    data = json.loads(path.read_text(encoding="utf-8"))
    merged_indices = dict(DEFAULT_CN_INDICES)
    merged_indices.update(data.get("indices") or {})
    return {
        "updated_at": data.get("updated_at"),
        "stocks": dict(data.get("stocks") or {}),
        "etfs": dict(data.get("etfs") or {}),
        "indices": dict(sorted(merged_indices.items())),
        "aliases": dict(data.get("aliases") or {}),
    }
