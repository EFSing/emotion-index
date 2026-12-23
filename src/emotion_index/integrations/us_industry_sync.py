"""Pure-stdlib US Chinese industry catalog sync and on-demand Finnhub/SEC lookup."""

from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from http.client import HTTPException
from pathlib import Path
from typing import Callable, Iterable, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from emotion_index.domain.industry_mapping import (
    US_BROAD_MARKET_SYMBOLS,
    US_CRYPTO_SYMBOLS,
    US_DUAL_CLASS_MAP,
    canonicalize_symbol_for_industry,
    map_english_industry_to_zh,
    sic_to_zh_industry,
)
from emotion_index.integrations.storage import atomic_replace_bytes

CATALOG_PATH = Path("configs/us_industry_catalog.json")
WIKI_SP500_URL = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
WIKI_NASDAQ100_URL = "https://en.wikipedia.org/wiki/Nasdaq-100"
FINNHUB_PROFILE_URL = "https://finnhub.io/api/v1/stock/profile2"
SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SEC_SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
DEFAULT_TIMEOUT = 20.0
DEFAULT_MAX_LOOKUPS = 20
DEFAULT_MISS_TTL_DAYS = 7
USER_AGENT = "emotion-index/1.0 (research; contact@example.com)"
_US_SYMBOL_RE = re.compile(r"^[A-Z]{1,6}(?:\.[AB])?$")

# High-confidence curated Chinese industry baseline covering sectors.json,
# US_TICKER_NAMES, popular retail/growth names, sector ETFs, and crypto proxies.
CURATED_US_INDUSTRIES: dict[str, str] = {
    # Broad-market ETFs
    "SPY": "宽基ETF",
    "QQQ": "宽基ETF",
    "QQQM": "宽基ETF",
    "DIA": "宽基ETF",
    "VOO": "宽基ETF",
    "VTI": "宽基ETF",
    "VT": "宽基ETF",
    "IVV": "宽基ETF",
    "SPLG": "宽基ETF",
    "RSP": "宽基ETF",
    # Tech / Semiconductors / AI / Optical / Storage
    "XLK": "科技板块ETF",
    "SMH": "半导体ETF",
    "SOXX": "半导体ETF",
    "NVDA": "半导体",
    "AMD": "半导体",
    "AVGO": "半导体",
    "TSM": "半导体",
    "ASML": "半导体设备",
    "ARM": "半导体",
    "MU": "存储硬件",
    "MRVL": "半导体",
    "QCOM": "半导体",
    "INTC": "半导体",
    "ALAB": "半导体",
    "CRDO": "半导体",
    "TXN": "半导体",
    "KLAC": "半导体设备",
    "LRCX": "半导体设备",
    "AMAT": "半导体设备",
    "WDC": "存储硬件",
    "STX": "存储硬件",
    "SNDK": "存储硬件",
    "COHR": "光通信",
    "LITE": "光通信",
    "ANET": "网络设备",
    "CSCO": "通信设备",
    "SMCI": "算力服务器",
    "DELL": "科技硬件",
    "AAPL": "消费电子",
    "MSFT": "云计算",
    "ORCL": "云计算",
    "GOOGL": "互联网平台",
    "GOOG": "互联网平台",
    "META": "互联网平台",
    "AMZN": "电商与零售",
    "NFLX": "流媒体娱乐",
    "CRM": "软件服务",
    "SNOW": "云计算",
    "CRWD": "网络安全",
    "PANW": "网络安全",
    "NET": "云计算",
    "DDOG": "云计算",
    "NOW": "软件服务",
    "ADBE": "软件服务",
    "INTU": "软件服务",
    "IBM": "信息技术",
    "UBER": "互联网平台",
    "SHOP": "电商与零售",
    "APP": "广告科技",
    "RDDT": "社交平台",
    "VRT": "AI基础设施",
    # Cyclicals & Financials & China ADRs
    "XLF": "金融板块ETF",
    "XLI": "工业板块ETF",
    "XLE": "能源板块ETF",
    "JPM": "多元银行",
    "GS": "投资银行",
    "MS": "投资银行",
    "BAC": "多元银行",
    "WFC": "多元银行",
    "C": "多元银行",
    "BLK": "资产管理",
    "V": "支付服务",
    "MA": "支付服务",
    "AXP": "金融服务",
    "PYPL": "支付服务",
    "XOM": "石油与天然气",
    "CVX": "石油与天然气",
    "COP": "油气勘探与开采",
    "SLB": "油田服务",
    "OXY": "油气勘探与开采",
    "CAT": "工程机械",
    "DE": "工程机械",
    "BA": "航空航天与防务",
    "LMT": "航空航天与防务",
    "RTX": "航空航天与防务",
    "GE": "航空航天与防务",
    "GEV": "电气设备",
    "HON": "工业集团",
    "FCX": "有色金属",
    "NEM": "黄金与贵金属",
    "AA": "有色金属",
    "NKE": "服饰与鞋履",
    "DIS": "流媒体娱乐",
    "HD": "家居建材",
    "LOW": "家居建材",
    "SBUX": "餐饮与酒店",
    "MCD": "餐饮与酒店",
    "F": "汽车制造",
    "GM": "汽车制造",
    "BABA": "中概电商",
    "PDD": "中概电商",
    "JD": "中概电商",
    "NIO": "新能源车",
    "XPEV": "新能源车",
    "LI": "新能源车",
    # Defensives & Dividends & Healthcare & Bonds
    "XLU": "公用事业ETF",
    "XLP": "必需消费ETF",
    "XLV": "医疗保健ETF",
    "SCHD": "高股息ETF",
    "VYM": "高股息ETF",
    "DVY": "高股息ETF",
    "TLT": "美债ETF",
    "IEF": "美债ETF",
    "SHY": "美债ETF",
    "BND": "债券ETF",
    "PG": "家庭与个人用品",
    "KO": "饮料与软饮",
    "PEP": "饮料与软饮",
    "WMT": "大型商超",
    "COST": "大型商超",
    "CL": "家庭与个人用品",
    "PM": "烟草与日用品",
    "MO": "烟草与日用品",
    "NEE": "电力公用事业",
    "DUK": "电力公用事业",
    "SO": "电力公用事业",
    "CEG": "电力公用事业",
    "VST": "电力公用事业",
    "JNJ": "制药",
    "PFE": "制药",
    "MRK": "制药",
    "ABBV": "生物制药",
    "LLY": "制药",
    "NVO": "制药",
    "UNH": "管理式医疗",
    "TMO": "生命科学工具",
    "ISRG": "医疗器械",
    "VZ": "电信运营",
    "T": "电信运营",
    "BRK.B": "综合金融控股",
    "BRK.A": "综合金融控股",
    # High-Beta Themes / Small Caps / Crypto Proxies / Retail Favorites
    "IWM": "小盘股ETF",
    "ARKK": "创新主题ETF",
    "SOXL": "杠杆ETF",
    "SOXS": "杠杆ETF",
    "TQQQ": "杠杆ETF",
    "SQQQ": "杠杆ETF",
    "UVXY": "杠杆ETF",
    "TSLA": "电动车与智驾",
    "RIVN": "电动车与智驾",
    "LCID": "电动车与智驾",
    "PLTR": "AI软件与应用",
    "AI": "AI软件与应用",
    "SOUN": "AI软件与应用",
    "MSTR": "加密资产代理",
    "COIN": "加密货币交易所",
    "HOOD": "互联网券商",
    "MARA": "加密资产代理",
    "RIOT": "加密资产代理",
    "CLSK": "加密资产代理",
    "SOFI": "金融科技",
    "AFRM": "金融科技",
    "UPST": "金融科技",
    "RKLB": "商业航天",
    "ASTS": "太空通信",
    "LUNR": "商业航天",
    "SPCE": "商业航天",
    "IONQ": "量子计算",
    "RGTI": "量子计算",
    "QBTS": "量子计算",
    "OKLO": "核电与前沿能源",
    "SMR": "核电与前沿能源",
    "HIMS": "在线医疗",
    "GME": "散户题材",
    "AMC": "院线传媒",
    "DJT": "散户题材",
    # Crypto canonical symbols
    **{sym: "加密货币" for sym in sorted(US_CRYPTO_SYMBOLS)},
}


class _HtmlTableParser(HTMLParser):
    """Extract all HTML tables as lists of rows of cell text."""

    def __init__(self) -> None:
        super().__init__()
        self.tables: list[list[list[str]]] = []
        self._table_depth = 0
        self._current_table: list[list[str]] | None = None
        self._current_row: list[str] | None = None
        self._current_cell: list[str] | None = None
        self._in_sup = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag == "table":
            self._table_depth += 1
            if self._table_depth == 1:
                self._current_table = []
        elif self._table_depth == 1 and tag == "tr" and self._current_table is not None:
            self._current_row = []
        elif self._table_depth == 1 and tag in ("td", "th") and self._current_row is not None:
            self._current_cell = []
        elif tag == "sup" and self._current_cell is not None:
            self._in_sup += 1

    def handle_endtag(self, tag: str) -> None:
        if tag == "sup" and self._in_sup > 0:
            self._in_sup -= 1
        elif self._table_depth == 1 and tag in ("td", "th") and self._current_cell is not None:
            text = " ".join("".join(self._current_cell).split())
            if self._current_row is not None:
                self._current_row.append(text)
            self._current_cell = None
        elif self._table_depth == 1 and tag == "tr" and self._current_row is not None:
            if self._current_table is not None and any(self._current_row):
                self._current_table.append(self._current_row)
            self._current_row = None
        elif tag == "table":
            if self._table_depth == 1 and self._current_table is not None:
                self.tables.append(self._current_table)
                self._current_table = None
            if self._table_depth > 0:
                self._table_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._current_cell is not None and self._in_sup == 0:
            self._current_cell.append(data)


def parse_wikipedia_constituents(html_text: str) -> dict[str, str]:
    """Parse Wikipedia S&P 500 or Nasdaq-100 constituent table into {SYMBOL: zh_industry}."""
    parser = _HtmlTableParser()
    parser.feed(html_text)
    parser.close()

    result: dict[str, str] = {}
    for table in parser.tables:
        if len(table) < 20:
            continue
        header = [cell.strip().casefold() for cell in table[0]]
        sym_idx = next(
            (i for i, h in enumerate(header) if h in ("symbol", "ticker", "ticker symbol")),
            None,
        )
        if sym_idx is None:
            continue
        sub_idx = next(
            (i for i, h in enumerate(header) if "sub-industry" in h or "subsector" in h),
            None,
        )
        sec_idx = next(
            (i for i, h in enumerate(header) if "gics sector" in h or "icb industry" in h or h == "sector" or h == "industry"),
            None,
        )
        if sub_idx is None and sec_idx is None:
            continue
        for row in table[1:]:
            if sym_idx >= len(row):
                continue
            raw_sym = row[sym_idx].strip().upper()
            if not _US_SYMBOL_RE.fullmatch(raw_sym):
                continue
            zh: str | None = None
            if sub_idx is not None and sub_idx < len(row):
                zh = map_english_industry_to_zh(row[sub_idx])
            if zh is None and sec_idx is not None and sec_idx < len(row):
                zh = map_english_industry_to_zh(row[sec_idx])
            if zh:
                result.setdefault(raw_sym, zh)
    return result


def _http_get_bytes(url: str, *, headers: Mapping[str, str] | None = None, timeout: float = DEFAULT_TIMEOUT) -> bytes:
    req_headers = {"User-Agent": USER_AGENT}
    if headers:
        req_headers.update(headers)
    request = Request(url, headers=req_headers)
    with urlopen(request, timeout=timeout) as response:
        return response.read()


def build_us_industry_catalog(
    *,
    fetch_wikipedia: bool = True,
    fetcher: Callable[[str, float], bytes] | None = None,
    now: Callable[[], datetime] | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict:
    """Build US Chinese industry baseline from Wikipedia S&P 500 + Nasdaq-100 + curated list."""
    get_bytes = fetcher or (lambda url, t: _http_get_bytes(url, timeout=t))
    industries: dict[str, str] = {}
    sources: list[str] = ["curated"]
    if fetch_wikipedia:
        for name, url in (("wikipedia_sp500", WIKI_SP500_URL), ("wikipedia_nasdaq100", WIKI_NASDAQ100_URL)):
            try:
                html_text = get_bytes(url, timeout).decode("utf-8", errors="replace")
                parsed = parse_wikipedia_constituents(html_text)
                if parsed:
                    for sym, zh in parsed.items():
                        industries.setdefault(sym, zh)
                    sources.append(name)
            except (OSError, HTTPException, HTTPError, URLError, ValueError):
                continue

    # Curated overrides take precedence so key market tickers use exact Chinese names.
    industries.update(CURATED_US_INDUSTRIES)
    stamp = (now() if now is not None else datetime.now(timezone.utc)).astimezone(timezone.utc)
    return {
        "updated_at": stamp.isoformat(),
        "source": "+".join(sources),
        "industries": dict(sorted(industries.items())),
    }


def sync_us_industry_catalog(
    target_path: Path = CATALOG_PATH,
    *,
    fetch_wikipedia: bool = True,
    fetcher: Callable[[str, float], bytes] | None = None,
    now: Callable[[], datetime] | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict:
    """Build and atomically write configs/us_industry_catalog.json."""
    catalog = build_us_industry_catalog(
        fetch_wikipedia=fetch_wikipedia, fetcher=fetcher, now=now, timeout=timeout,
    )
    payload = (json.dumps(catalog, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    atomic_replace_bytes(target_path, payload)
    return catalog


def _read_us_dict(path: Path, key: str) -> dict[str, str]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        raw = data.get(key) if isinstance(data, dict) else None
        if not isinstance(raw, dict):
            return {}
        return {str(k).strip().upper(): str(v).strip() for k, v in raw.items() if k and v}
    except (OSError, ValueError, TypeError):
        return {}


def load_us_industry_catalog(
    runtime: Path | None = None, *, baseline_path: Path = CATALOG_PATH,
) -> dict[str, str]:
    """Load merged US Chinese industry lookup (baseline + dynamic runtime cache)."""
    merged = dict(CURATED_US_INDUSTRIES)
    merged.update(_read_us_dict(baseline_path, "industries"))
    if runtime is not None:
        merged.update(_read_us_dict(runtime / "cache" / "us_industry_dynamic.json", "industries"))
    return merged


def _finnhub_key(env: Mapping[str, str] | None = None) -> str:
    source = os.environ if env is None else env
    key = source.get("EMOTION_INDEX_FINNHUB_API_KEY", "").strip()
    if not key:
        key = source.get("EMOTION_INDEX_FINNHUB_TOKEN", "").strip()
    return key


def _lookup_finnhub_industry(
    symbol: str,
    api_key: str,
    *,
    timeout: float = 10.0,
) -> str | None:
    query = urlencode({"symbol": symbol})
    body = _http_get_bytes(
        f"{FINNHUB_PROFILE_URL}?{query}",
        headers={"X-Finnhub-Token": api_key, "Accept": "application/json"},
        timeout=timeout,
    )
    payload = json.loads(body.decode("utf-8", errors="replace"))
    if not isinstance(payload, dict):
        return None
    raw_ind = payload.get("finnhubIndustry")
    if isinstance(raw_ind, str) and raw_ind.strip():
        return map_english_industry_to_zh(raw_ind)
    return None


def _load_sec_ticker_to_cik(runtime: Path, *, allow_network: bool, timeout: float = 15.0) -> dict[str, int]:
    cache_path = runtime / "cache" / "sec_company_tickers.json"
    raw_bytes: bytes | None = None
    if cache_path.is_file():
        try:
            raw_bytes = cache_path.read_bytes()
        except OSError:
            raw_bytes = None
    if raw_bytes is None and allow_network:
        try:
            raw_bytes = _http_get_bytes(SEC_TICKERS_URL, headers={"Accept": "application/json"}, timeout=timeout)
            atomic_replace_bytes(cache_path, raw_bytes)
        except (OSError, HTTPException, HTTPError, URLError):
            return {}
    if not raw_bytes:
        return {}
    try:
        data = json.loads(raw_bytes.decode("utf-8", errors="replace"))
    except ValueError:
        return {}
    mapping: dict[str, int] = {}
    if isinstance(data, dict):
        for entry in data.values():
            if not isinstance(entry, dict):
                continue
            ticker = str(entry.get("ticker") or "").strip().upper()
            cik = entry.get("cik_str")
            if ticker and isinstance(cik, int) and cik > 0:
                mapping.setdefault(ticker, cik)
                mapping.setdefault(ticker.replace("-", "."), cik)
    return mapping


def _lookup_sec_industry(symbol: str, cik_map: Mapping[str, int], *, timeout: float = 10.0) -> str | None:
    cik = cik_map.get(symbol) or cik_map.get(symbol.replace(".", "-"))
    if not cik:
        return None
    body = _http_get_bytes(
        SEC_SUBMISSIONS_URL.format(cik=cik),
        headers={"Accept": "application/json"},
        timeout=timeout,
    )
    payload = json.loads(body.decode("utf-8", errors="replace"))
    if not isinstance(payload, dict):
        return None
    sic = payload.get("sic")
    return sic_to_zh_industry(sic)


def _parse_iso_utc(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.utcoffset() is None:
        return None
    return parsed.astimezone(timezone.utc)


def _read_us_dynamic_cache(path: Path) -> tuple[dict[str, str], dict[str, str]]:
    if not path.is_file():
        return {}, {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {}, {}
        raw_ind = data.get("industries")
        raw_misses = data.get("misses")
        industries = (
            {str(k).strip().upper(): str(v).strip() for k, v in raw_ind.items() if k and v}
            if isinstance(raw_ind, dict)
            else {}
        )
        misses = (
            {str(k).strip().upper(): str(v).strip() for k, v in raw_misses.items() if k and isinstance(v, str) and v.strip()}
            if isinstance(raw_misses, dict)
            else {}
        )
        return industries, misses
    except (OSError, ValueError, TypeError):
        return {}, {}


def resolve_dynamic_us_industries(
    runtime: Path,
    symbols: Iterable[str],
    *,
    env: Mapping[str, str] | None = None,
    baseline_path: Path = CATALOG_PATH,
    max_lookups: int = DEFAULT_MAX_LOOKUPS,
    allow_network: bool = True,
    delay_seconds: float = 0.12,
    now: datetime | None = None,
    miss_ttl_days: int = DEFAULT_MISS_TTL_DAYS,
    finnhub_lookup: Callable[[str, str], str | None] | None = None,
    sec_lookup: Callable[[str, Mapping[str, int]], str | None] | None = None,
) -> dict[str, str]:
    """Resolve missing US ticker industries (up to max_lookups) with negative-cache TTL."""
    from emotion_index.domain.market import Market

    dynamic_path = runtime / "cache" / "us_industry_dynamic.json"
    baseline = dict(CURATED_US_INDUSTRIES)
    baseline.update(_read_us_dict(baseline_path, "industries"))
    dynamic, raw_misses = _read_us_dynamic_cache(dynamic_path)
    merged = {**baseline, **dynamic}

    if not allow_network or max_lookups <= 0:
        return merged

    current_time = (now if now is not None else datetime.now(timezone.utc)).astimezone(timezone.utc)
    ttl = timedelta(days=max(0, miss_ttl_days))
    active_misses: dict[str, str] = {}
    dirty = False
    for sym, stamp in raw_misses.items():
        if sym in merged:
            dirty = True
            continue
        parsed = _parse_iso_utc(stamp)
        if parsed is None or (current_time - parsed) >= ttl:
            dirty = True
            continue
        active_misses[sym] = parsed.isoformat()

    pending: list[str] = []
    seen: set[str] = set()
    for raw in symbols:
        canonical, is_crypto = canonicalize_symbol_for_industry(Market.US, raw)
        if not canonical or is_crypto or canonical in US_BROAD_MARKET_SYMBOLS:
            continue
        if not _US_SYMBOL_RE.fullmatch(canonical):
            continue
        canonical = US_DUAL_CLASS_MAP.get(canonical, canonical)
        if canonical in merged or canonical in active_misses or canonical in seen:
            continue
        seen.add(canonical)
        pending.append(canonical)
        if len(pending) >= max_lookups:
            break

    if not pending:
        if dirty:
            doc: dict[str, dict[str, str]] = {"industries": dict(sorted(dynamic.items()))}
            if active_misses:
                doc["misses"] = dict(sorted(active_misses.items()))
            payload = (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            try:
                atomic_replace_bytes(dynamic_path, payload)
            except OSError:
                pass
        return merged

    api_key = _finnhub_key(env)
    fh_fn = finnhub_lookup or (lambda sym, key: _lookup_finnhub_industry(sym, key))
    sec_fn = sec_lookup or _lookup_sec_industry
    cik_map: dict[str, int] | None = None

    for idx, sym in enumerate(pending):
        if idx > 0 and delay_seconds > 0:
            time.sleep(delay_seconds)
        zh: str | None = None
        fh_error = False
        sec_error = False
        if api_key:
            try:
                zh = fh_fn(sym, api_key)
            except (OSError, HTTPException, HTTPError, URLError, ValueError, KeyError, TypeError):
                zh = None
                fh_error = True
        if zh is None:
            if cik_map is None:
                cik_map = _load_sec_ticker_to_cik(runtime, allow_network=True)
            if cik_map:
                if sym in cik_map or sym.replace(".", "-") in cik_map:
                    try:
                        zh = sec_fn(sym, cik_map)
                    except (OSError, HTTPException, HTTPError, URLError, ValueError, KeyError, TypeError):
                        zh = None
                        sec_error = True
            else:
                sec_error = True
        if zh:
            dynamic[sym] = zh
            merged[sym] = zh
            active_misses.pop(sym, None)
            dirty = True
        elif (not api_key or not fh_error) and not sec_error:
            active_misses[sym] = current_time.isoformat()
            dirty = True

    if dirty:
        doc = {"industries": dict(sorted(dynamic.items()))}
        if active_misses:
            doc["misses"] = dict(sorted(active_misses.items()))
        payload = (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        try:
            atomic_replace_bytes(dynamic_path, payload)
        except OSError:
            pass
    return merged
