"""High-performance pure-memory CN/US ticker extraction with false-positive guards."""

from __future__ import annotations

import re
from typing import Mapping

# Prefixed / decorated CN codes: SH600519, SZ300750, BJ920001, 600519.SH, $SH600519$, $600519$
_CN_PREFIX_CODE = re.compile(r"(?<![A-Za-z0-9])(SH|SZ|BJ)(\d{6})(?![0-9])", re.IGNORECASE)
_CN_SUFFIX_CODE = re.compile(r"(?<![0-9.])(\d{6})\.(SH|SZ|BJ)(?![A-Za-z0-9])", re.IGNORECASE)
_CN_DOLLAR_CODE = re.compile(r"\$(?:(SH|SZ|BJ))?(\d{6})(?:\.(SH|SZ|BJ))?\$?", re.IGNORECASE)
_CN_BARE_CODE = re.compile(r"(?<![0-9.\-/:])(\d{6})(?![0-9.\-/:])")
_CN_CODE_UNIT_FOLLOW = re.compile(r"^\s*(?:年|月|日|号|时|分|秒|亿|万|千|百|元|块|点(?!位)|股|手|倍|%|％)")
_CN_NAME_PREFIX = re.compile(r"^(?:\*?ST|S\*ST|SST|XD|XR|DR|N|C)(?=\S)", re.IGNORECASE)

# Generic 2-char (or common) terms that must never match as standalone stock names.
CN_BARE_CODE_DISAMBIGUATION_KEYWORDS: dict[str, dict[str, tuple[str, ...]]] = {
    "000001": {
        "SH000001": ("上证", "沪指", "大盘", "指数", "点位", "沪市"),
        "SZ000001": ("平安", "银行"),
    },
}

CN_GENERIC_TERM_BLACKLIST: frozenset[str] = frozenset({
    "中国", "东方", "平安", "发展", "科技", "能源", "动力", "国际", "金融", "集团",
    "股份", "创新", "智能", "未来", "大众", "太阳", "长城", "上海", "北京", "深圳",
    "招商", "建设", "农业", "交通", "民生", "中信", "华泰", "银河", "国泰", "中金",
    "光大", "兴业", "华夏", "广发", "海通", "申万", "中银", "太平", "人寿", "证券",
    "银行", "保险", "基金", "投资", "资本", "资产", "实业", "控股", "科技", "信息",
    "网络", "电子", "通信", "传媒", "文化", "医疗", "医药", "生物", "健康", "食品",
    "饮料", "消费", "商业", "贸易", "物流", "交通", "运输", "航空", "航天", "汽车",
    "机械", "设备", "材料", "化工", "化学", "钢铁", "有色", "煤炭", "石油", "电力",
    "环保", "水务", "燃气", "建筑", "建材", "地产", "置业", "物业", "酒店", "旅游",
    "教育", "体育", "软件", "硬件", "芯片", "数据", "黄金", "白银", "铜业", "铝业",
    "锂业", "光伏", "风电", "核电", "氢能", "储能", "算力", "人工智能", "新能源",
    "半导体", "红利", "高股息", "机器人", "低空", "军工", "医药", "白酒", "券商",
    "创业板", "科创板", "中小板", "新三板", "北交所", "上交所", "深交所", "中证", "上证", "深证", "沪深",
    "天山", "长江", "黄河", "中原", "西部", "东北", "华北", "华东", "华南", "西南",
    "西北", "北方", "南方", "中南", "海南", "广东", "江苏", "浙江", "山东", "四川",
    "湖北", "湖南", "河南", "河北", "福建", "安徽", "云南", "贵州", "陕西", "山西",
    "辽宁", "吉林", "新疆", "西藏", "青海", "宁夏", "广西", "重庆", "天津", "南京",
    "杭州", "武汉", "成都", "西安", "苏州", "宁波", "青岛", "厦门", "珠海", "佛山",
    "世纪", "时代", "现代", "环球", "世界", "全球", "联合", "统一", "第一", "首创",
    "先锋", "领航", "卓越", "宏大", "恒大", "远大", "伟大", "光明", "阳光", "星光",
    "蓝天", "白云", "青山", "绿水", "金山", "银山", "宝山", "泰山", "华山", "黄山",
    "友好", "和平", "幸福", "美好", "快乐", "吉祥", "如意", "富贵", "兴旺", "繁荣",
    "人民", "大众", "天下", "九州", "神州", "中华", "华夏", "大唐", "大明", "大秦",
    "红星", "金星", "火星", "水星", "木星", "土星", "北斗", "银河", "宇宙", "海洋",
    "森林", "草原", "山河", "大地", "春风", "秋风", "东风", "西风", "南风", "北风",
    "万通", "亿通", "百川", "千方", "万里", "千里", "百强", "十强", "龙头", "先锋",
    "和科",
})

# US $CASHTAG extraction (relaxed beyond preset symbols, guarded by stopwords)
US_CASHTAG_RE = re.compile(r"(?<![A-Za-z0-9_])\$([A-Za-z]{1,5}(?:\.[AaBb])?)(?![A-Za-z0-9_])")
US_CASHTAG_STOPWORDS: frozenset[str] = frozenset({
    "A", "I", "AI", "AH", "AM", "PM", "US", "UK", "EU", "CN", "DD", "PE", "PB",
    "ALL", "AND", "ARE", "ATH", "ATL", "BIG", "BUY", "BUT", "CEO", "CFO", "COO", "CTO",
    "CPI", "PPI", "PCE", "GDP", "FED", "FOMC", "ETF", "ETFS", "EPS", "EOD", "FOR", "FUD",
    "FYI", "IMO", "IPO", "LOL", "LOW", "NEW", "NOT", "NOW", "OMG", "PSA", "PUT", "QOQ",
    "ROE", "THE", "TOP", "USA", "USD", "WTF", "YOY", "YOU", "TBH", "MOM", "DAY", "OUT",
    "OFF", "ONE", "TWO", "SIX", "TEN", "WAY", "WHO", "WHY", "HOW", "CAN", "MAY", "GET",
    "GOT", "HAS", "HAD", "HIS", "HER", "ITS", "OUR", "OWN", "RUN", "SAY", "SEE", "SET",
    "TRY", "USE", "WIN", "YES", "YET", "CALL", "PUTS", "LONG", "CASH", "FREE", "FOMO",
    "YOLO", "BULL", "BEAR", "PUMP", "DUMP", "MOON", "HOLD", "SELL", "GAIN", "LOSS",
    "RISK", "SAFE", "HIGH", "OPEN", "NEXT", "WEEK", "YEAR", "TIME", "GOOD", "BEST",
    "REAL", "TRUE", "JUST", "MORE", "MOST", "SOME", "VERY", "MUCH", "MANY", "ONLY",
    "ALSO", "BACK", "DOWN", "OVER", "INTO", "EDIT", "TLDR", "SHORT", "CALLS", "CLOSE",
})


def extract_us_cashtags(text: str) -> tuple[str, ...]:
    """Extract valid US $CASHTAG symbols, filtering common macro/slang stopwords."""
    if not text or "$" not in text:
        return ()
    found: list[str] = []
    seen: set[str] = set()
    for match in US_CASHTAG_RE.finditer(text):
        ticker = match.group(1).upper()
        if ticker in US_CASHTAG_STOPWORDS or ticker in seen:
            continue
        seen.add(ticker)
        found.append(ticker)
    return tuple(found)


def normalize_cn_symbol(symbol: str) -> str | None:
    """Normalize SH600519 / 600519.SH / SZ300750 / 300750.SZ / BJ920001 to PREFIX+6DIGITS."""
    raw = symbol.strip().upper()
    m = re.fullmatch(r"(SH|SZ|BJ)(\d{6})", raw)
    if m:
        return f"{m.group(1)}{m.group(2)}"
    m = re.fullmatch(r"(\d{6})\.(SH|SZ|BJ)", raw)
    if m:
        return f"{m.group(2)}{m.group(1)}"
    return None


def cn_symbol_variants(symbol: str) -> tuple[str, ...]:
    """Return both SH600519 and 600519.SH variants for cross-format matching."""
    raw = symbol.strip().upper()
    canonical = normalize_cn_symbol(raw)
    if canonical is None:
        return (raw,) if raw else ()
    prefix, digits = canonical[:2], canonical[2:]
    dotted = f"{digits}.{prefix}"
    return (canonical, dotted)


def _strip_cn_name_prefix(name: str) -> str:
    cleaned = "".join(name.split())
    stripped = _CN_NAME_PREFIX.sub("", cleaned)
    return stripped if len(stripped) >= 2 else cleaned


class CnTickerExtractor:
    """Trie-based pure-memory extractor for A-share, ETF, and index codes, names, and aliases."""

    __slots__ = (
        "_code6_to_canonicals",
        "_valid_canonical",
        "_trie",
        "_names_by_canonical",
        "_index_codes",
        "_prefixed_display_codes",
    )

    def __init__(self, catalog: Mapping[str, object]) -> None:
        stocks = catalog.get("stocks") if isinstance(catalog.get("stocks"), Mapping) else {}
        etfs = catalog.get("etfs") if isinstance(catalog.get("etfs"), Mapping) else {}
        indices = catalog.get("indices") if isinstance(catalog.get("indices"), Mapping) else {}
        aliases = catalog.get("aliases") if isinstance(catalog.get("aliases"), Mapping) else {}

        code6_map: dict[str, list[str]] = {}
        self._valid_canonical: set[str] = set()
        self._names_by_canonical: dict[str, str] = {}
        self._index_codes: set[str] = set()
        term_to_code: dict[str, str] = {}

        def _register(source: Mapping[object, object], *, is_index: bool = False) -> None:
            for raw_code, raw_name in source.items():
                if not isinstance(raw_code, str) or not isinstance(raw_name, str):
                    continue
                canonical = normalize_cn_symbol(raw_code)
                if canonical is None:
                    continue
                self._valid_canonical.add(canonical)
                if is_index:
                    self._index_codes.add(canonical)
                bucket = code6_map.setdefault(canonical[2:], [])
                if canonical not in bucket:
                    bucket.append(canonical)
                clean_name = "".join(raw_name.split())
                if clean_name:
                    self._names_by_canonical[canonical] = clean_name
                    for candidate in (clean_name, _strip_cn_name_prefix(clean_name)):
                        if self._is_indexable_name(candidate):
                            term_to_code.setdefault(candidate.casefold(), canonical)

        # Load stocks first, then ETFs, then indices (keeping all colliding 6-digit codes)
        _register(stocks)
        _register(etfs)
        _register(indices, is_index=True)

        # Curated high-frequency aliases (override or add)
        for alias, raw_code in aliases.items():
            if not isinstance(alias, str) or not isinstance(raw_code, str):
                continue
            canonical = normalize_cn_symbol(raw_code)
            clean_alias = "".join(alias.split())
            if canonical is None or not clean_alias:
                continue
            if clean_alias in CN_GENERIC_TERM_BLACKLIST:
                continue
            self._valid_canonical.add(canonical)
            bucket = code6_map.setdefault(canonical[2:], [])
            if canonical not in bucket:
                bucket.append(canonical)
            term_to_code[clean_alias.casefold()] = canonical

        self._code6_to_canonicals: dict[str, tuple[str, ...]] = {
            digits: tuple(codes) for digits, codes in code6_map.items()
        }
        colliding = {
            code
            for codes in self._code6_to_canonicals.values()
            if len(codes) > 1
            for code in codes
        }
        self._prefixed_display_codes: frozenset[str] = frozenset(self._index_codes | colliding)

        # Build compact nested-dict Trie for O(len(text)) longest-match scanning
        trie: dict[str, object] = {}
        for term, code in term_to_code.items():
            node = trie
            for ch in term:
                nxt = node.get(ch)
                if nxt is None:
                    nxt = {}
                    node[ch] = nxt
                node = nxt  # type: ignore[assignment]
            node[""] = code
        self._trie = trie

    @staticmethod
    def _is_indexable_name(name: str) -> bool:
        if len(name) < 2:
            return False
        if name in CN_GENERIC_TERM_BLACKLIST:
            return False
        # Avoid pure 2-char ASCII terms like "AI", "ST", "AB"
        if name.isascii() and len(name) <= 3:
            return False
        # Avoid 2-char names containing digits (e.g., "5G") unless ETF
        if len(name) == 2 and any(ch.isdigit() for ch in name):
            return False
        return True

    def name_for(self, canonical_code: str) -> str | None:
        return self._names_by_canonical.get(canonical_code)

    @property
    def prefixed_display_codes(self) -> frozenset[str]:
        return self._prefixed_display_codes

    def _resolve_bare_code6(self, digits: str, text: str, start: int, end: int) -> str | None:
        candidates = self._code6_to_canonicals.get(digits)
        if not candidates:
            return None
        if len(candidates) == 1:
            return candidates[0]

        configured = CN_BARE_CODE_DISAMBIGUATION_KEYWORDS.get(digits, {})
        hints: dict[str, tuple[str, ...]] = {}
        for code in candidates:
            terms: list[str] = list(configured.get(code, ()))
            name = self._names_by_canonical.get(code, "")
            if name:
                for cand in (name, _strip_cn_name_prefix(name)):
                    if cand and len(cand) >= 2:
                        terms.append(cand.casefold())
            hints[code] = tuple(dict.fromkeys(terms))

        def _match_candidates(scope: str) -> list[str]:
            lowered = scope.casefold()
            return [
                code for code in candidates
                if any(term in lowered for term in hints[code])
            ]

        tight_scope = text[max(0, start - 10):min(len(text), end + 10)]
        tight_hits = _match_candidates(tight_scope)
        if len(tight_hits) == 1:
            return tight_hits[0]
        if len(tight_hits) > 1:
            return None

        full_hits = _match_candidates(text)
        if len(full_hits) == 1:
            return full_hits[0]
        return None

    def extract(self, text: str) -> tuple[str, ...]:
        """Extract canonical CN stock/ETF/index codes (SH600519/SZ300750/BJ899050) from text."""
        if not text:
            return ()
        found: list[str] = []
        seen: set[str] = set()
        consumed_spans: list[tuple[int, int]] = []

        def add(code: str | None) -> None:
            if code and code not in seen:
                seen.add(code)
                found.append(code)

        def overlaps_consumed(start: int, end: int) -> bool:
            return any(start < c_end and end > c_start for c_start, c_end in consumed_spans)

        # 1. Prefixed codes: SH600519 / SZ300750 / BJ920001
        for m in _CN_PREFIX_CODE.finditer(text):
            consumed_spans.append(m.span())
            candidate = f"{m.group(1).upper()}{m.group(2)}"
            if not self._valid_canonical or candidate in self._valid_canonical:
                add(candidate)

        # 2. Suffixed codes: 600519.SH / 300750.SZ
        for m in _CN_SUFFIX_CODE.finditer(text):
            consumed_spans.append(m.span())
            candidate = f"{m.group(2).upper()}{m.group(1)}"
            if not self._valid_canonical or candidate in self._valid_canonical:
                add(candidate)

        # 3. Dollar-wrapped codes: $SH600519$ / $600519$
        if "$" in text:
            for m in _CN_DOLLAR_CODE.finditer(text):
                if overlaps_consumed(m.start(), m.end()):
                    continue
                consumed_spans.append(m.span())
                prefix = (m.group(1) or m.group(3) or "").upper()
                digits = m.group(2)
                if prefix:
                    candidate = f"{prefix}{digits}"
                    if not self._valid_canonical or candidate in self._valid_canonical:
                        add(candidate)
                else:
                    add(self._resolve_bare_code6(digits, text, m.start(), m.end()))

        # 4. Standalone 6-digit codes validated against catalog, disambiguated on collisions
        if self._code6_to_canonicals:
            for m in _CN_BARE_CODE.finditer(text):
                if overlaps_consumed(m.start(), m.end()):
                    continue
                tail = text[m.end():m.end() + 4]
                if _CN_CODE_UNIT_FOLLOW.match(tail):
                    continue
                digits = m.group(1)
                add(self._resolve_bare_code6(digits, text, m.start(), m.end()))

        # 5. Trie scan for official short names and aliases (longest-match-first)
        if self._trie:
            lowered = text.casefold()
            n = len(lowered)
            i = 0
            trie = self._trie
            while i < n:
                ch = lowered[i]
                node = trie.get(ch)
                if node is None:
                    i += 1
                    continue
                best_code: str | None = None
                best_end = i
                j = i + 1
                while True:
                    code = node.get("")  # type: ignore[union-attr]
                    if code is not None:
                        best_code = code  # type: ignore[assignment]
                        best_end = j
                    if j >= n:
                        break
                    nxt = node.get(lowered[j])  # type: ignore[union-attr]
                    if nxt is None:
                        break
                    node = nxt
                    j += 1
                if best_code is not None:
                    add(best_code)
                    i = best_end
                else:
                    i += 1

        return tuple(found)


def extract_cn_tickers(text: str, catalog: Mapping[str, object] | CnTickerExtractor) -> tuple[str, ...]:
    extractor = catalog if isinstance(catalog, CnTickerExtractor) else CnTickerExtractor(catalog)
    return extractor.extract(text)
