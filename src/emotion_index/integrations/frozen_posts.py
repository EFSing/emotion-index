"""Read verified frozen public responses as timestamped social posts."""

from __future__ import annotations

import json
import re
from datetime import date, datetime, time, timedelta, timezone
from email.utils import parsedate_to_datetime
from functools import lru_cache, partial
from hashlib import sha256
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree

from emotion_index.domain.market import Market, MarketSectors, MarketWeights, Sector
from emotion_index.domain.models import SocialPost, parse_utc_timestamp
from emotion_index.domain.ticker_extractor import CnTickerExtractor, extract_us_cashtags, normalize_cn_symbol
from emotion_index.integrations.capture import (
    SNAPSHOT_ERRORS, exchange_utc_dates, is_batch_filename, iter_platform_snapshot_paths,
    load_capture_receipts, load_frozen_snapshot, market_local_date,
)
from emotion_index.integrations.cn_catalog_sync import load_cn_stock_catalog
from emotion_index.integrations.providers.cn_flash import EASTMONEY_ROWS, SINA_ROWS, WSCN_ROWS
from emotion_index.integrations.providers.douyin import douyin_rows
from emotion_index.integrations.providers.http import Response, read_json_rows
from emotion_index.integrations.providers.xhs_inbox import parse_posts as parse_xhs

ATOM = "http://www.w3.org/2005/Atom"
RSS1 = "http://purl.org/rss/1.0/"
CASHTAG = re.compile(r"\$([A-Za-z]{1,10}|\d{6}(?:\.[A-Za-z]+)?)\b")
TICKER_WORD = re.compile(r"\b[A-Z]{2,10}\b")
US_MARKET_TERMS = re.compile(
    r"\b(?:stocks?|equities|stock market|nasdaq|dow jones|russell 2000|wall street|etfs?|"
    r"treasur(?:y|ies)|federal reserve|fomc|vix|earnings|market cap|dividends?|"
    r"index funds?|rate cuts?|rate hikes?|bull market|bear market|megacap|mag(?:nificent)?\s*7)\b"
    r"|\bs\s*&\s*p\s*500\b", re.IGNORECASE,
)
US_DISCUSSION_SYMBOLS = frozenset({
    "DIA", "AAPL", "MSFT", "GOOG", "GOOGL", "AMZN", "META", "TSLA", "AVGO", "AMD", "NFLX",
    "JPM", "BAC", "XOM", "CVX", "PG", "NEE", "TLT", "XLV",
})
CHINA_TIME = timezone(timedelta(hours=8))
POST_ERRORS = (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError)


@lru_cache(maxsize=1)
def _cn_extractor() -> CnTickerExtractor:
    return CnTickerExtractor(load_cn_stock_catalog())


def load_market_config(market: Market) -> tuple[MarketWeights, MarketSectors]:
    weights = json.loads(Path("configs/weights.json").read_bytes())[market.value]
    sectors = json.loads(Path("configs/sectors.json").read_bytes())[market.value]
    keywords = json.loads(Path("configs/sector_keywords.json").read_bytes())[market.value]
    return (
        MarketWeights.from_mapping(
            market,
            weights["automatic"],
            weights["xhs_weight"],
            weights.get("peer_calibrated_platforms", ()),
        ),
        MarketSectors.from_mapping(market, sectors, keywords),
    )


def capture_dates(raw_market: Path) -> frozenset[date]:
    dates = []
    names = [path.stem for path in raw_market.glob("*/*.json") if path.is_file()]
    names.extend(
        path.parent.name for path in raw_market.glob("*/*/*.json")
        if path.is_file() and (path.parent.parent.name == "_receipts" or is_batch_filename(path.name))
    )
    for name in names:
        try:
            day = date.fromisoformat(name)
        except ValueError:
            continue
        if day.isoformat() == name:
            dates.append(day)
    return frozenset(dates)


def latest_capture_date(raw_market: Path) -> date:
    dates = capture_dates(raw_market)
    if not dates:
        raise ValueError("该市场暂无冻结快照。请先运行 capture。")
    return max(dates)


def has_session_capture(raw_market: Path, market: Market, day: date) -> bool:
    return any(_session_capture_evidence(raw_market, market, day))


def _session_capture_evidence(raw_market: Path, market: Market, day: date) -> tuple[bool, bool]:
    """Check for a verified capture, with a corrupt same-UTC-day snapshot as a fallback."""
    if load_capture_receipts(raw_market, market, day):
        return True, False
    invalid = False
    platforms = [path.name for path in raw_market.glob("*") if path.is_dir() and path.name != "_receipts"]
    for utc_day in exchange_utc_dates(market, day):
        for platform in platforms:
            identity = {"market": market.value, "platform": platform, "capture_date": utc_day.isoformat()}
            for path in iter_platform_snapshot_paths(raw_market, platform, utc_day):
                try:
                    snapshot = load_frozen_snapshot(path, identity=identity)
                except SNAPSHOT_ERRORS:
                    if utc_day == day:
                        invalid = True
                    continue
                if market_local_date(market, snapshot.fetched_at) == day:
                    return True, False
    return False, invalid


def latest_report_date(raw_market: Path, market: Market, session: str) -> date:
    """Resolve the latest report date from UTC storage and verified local observations."""
    utc_days = capture_dates(raw_market)
    local_days = {
        market_local_date(market, datetime.combine(day, boundary, timezone.utc))
        for day in utc_days for boundary in (time.min, time.max)
    }
    if session == "weekend":
        candidates = sorted((day for day in local_days if day.weekday() == 6), reverse=True)
    else:
        candidates = sorted((day for day in local_days if day.weekday() < 5), reverse=True)
    latest_invalid = None
    for day in candidates:
        verified, invalid = _session_capture_evidence(raw_market, market, day)
        if verified:
            return day
        if invalid and latest_invalid is None:
            latest_invalid = day
    if latest_invalid is not None:
        return latest_invalid
    raise ValueError("该市场暂无此会话的冻结快照。请先运行 capture。")


def utc_date_span(start_day: date, end_day: date) -> tuple[date, ...]:
    """Return the inclusive UTC dates intersecting a replay window."""
    return tuple(start_day + timedelta(days=offset) for offset in range((end_day - start_day).days + 1))


def load_apewisdom_heat(
    raw_market: Path, days: tuple[date, ...], cutoff_at: datetime, sectors: MarketSectors,
    *, window_start: datetime | None = None,
) -> dict:
    """Use the latest usable capture's pages as one point-in-time ranking."""
    empty = {"fetched_at": None, "ticker_count": 0, "tickers": []}
    if sectors.market is not Market.US:
        return {"status": "NOT_APPLICABLE", **empty}
    if cutoff_at.utcoffset() is None:
        raise ValueError("cutoff_at must be timezone-aware")
    sectors_by_symbol = dict(sectors.by_symbol)
    latest = None
    heat = []
    for day in sorted(set(days)):
        identity = {"market": "US", "platform": "apewisdom", "capture_date": day.isoformat()}
        for path in iter_platform_snapshot_paths(raw_market, "apewisdom", day):
            try:
                snapshot = load_frozen_snapshot(path, identity=identity)
            except SNAPSHOT_ERRORS:
                continue
            if snapshot.is_late_batch(cutoff_at):
                continue
            rows = []
            observed_at = None
            for response in snapshot.responses:
                stamp = response.fetched_at
                if (response.reason is not None or stamp > cutoff_at
                        or (window_start is not None and stamp < window_start)):
                    continue
                try:
                    page = read_json_rows(response.body, "results")
                except POST_ERRORS:
                    continue
                for row in page:
                    try:
                        rows.append(_apewisdom_ticker(row, stamp, sectors_by_symbol))
                    except POST_ERRORS:
                        continue
                observed_at = stamp if observed_at is None else max(observed_at, stamp)
            if rows and (latest is None or observed_at > latest):
                latest = observed_at
                heat = rows
    if latest is None:
        return {"status": "NO_USABLE_DATA", **empty}
    unique = {}
    for ticker in sorted(heat, key=lambda row: (row["rank"], row["ticker"])):
        unique.setdefault(ticker["ticker"], ticker)
    return {"status": "VERIFIED", "fetched_at": latest.isoformat(),
            "ticker_count": len(unique), "tickers": list(unique.values())}


def _apewisdom_ticker(row: dict, stamp: datetime, sectors: dict[str, Sector]) -> dict:
    ticker = row["ticker"].strip().upper()
    name = row.get("name", "")
    if not ticker or not isinstance(name, str):
        raise ValueError("invalid ApeWisdom ticker")
    ticker.encode("utf-8")
    name.encode("utf-8")
    counts = {key: row[key] for key in ("rank", "mentions", "upvotes")}
    counts.update({key: row.get(key) for key in ("rank_24h_ago", "mentions_24h_ago")})
    for key, value in counts.items():
        if value is None and key.endswith("_24h_ago"):
            continue
        if type(value) is not int or (key != "upvotes" and value < 0) or (key == "rank" and value == 0):
            raise ValueError("invalid ApeWisdom count")
    prior = counts["mentions_24h_ago"]
    return {
        "ticker": ticker, "name": name, **counts,
        "mentions_change_24h": counts["mentions"] - prior if prior is not None else None,
        "sector": sectors[ticker].value if ticker in sectors else "UNCLASSIFIED",
        "available_at": stamp.isoformat(),
    }


def load_market_posts(
    raw_market: Path, market: Market, day: date, platforms: frozenset[str], sectors: MarketSectors,
    *, days: tuple[date, ...] | None = None, window_start: datetime | None = None,
    cutoff_at: datetime | None = None,
) -> tuple[tuple[SocialPost, ...], datetime | None, dict[str, dict[str, int | str]]]:
    posts = []
    latest = None
    diagnostics = {}
    tracked_symbols = frozenset(symbol for symbol, _ in sectors.by_symbol)
    load_days = (day,) if days is None else tuple(sorted(set(days)))
    for platform in sorted(platforms - {"apewisdom"}):
        counts = {
            "parsed_posts": 0, "invalid_rows": 0, "invalid_responses": 0,
            "batches_loaded": 0, "batches_invalid": 0, "batches_late": 0,
        }
        diagnostics[platform] = counts
        for snapshot_day in load_days:
            identity = {"market": market.value, "platform": platform, "capture_date": snapshot_day.isoformat()}
            for path in iter_platform_snapshot_paths(raw_market, platform, snapshot_day):
                try:
                    snapshot = load_frozen_snapshot(path, identity=identity)
                except SNAPSHOT_ERRORS:
                    counts["batches_invalid"] += 1
                    counts["invalid_responses"] += 1
                    continue
                if window_start is not None and snapshot.fetched_at < window_start:
                    continue
                if snapshot.is_late_batch(cutoff_at):
                    counts["batches_late"] += 1
                    continue
                counts["batches_loaded"] += 1
                for response in snapshot.responses:
                    if response.reason is not None:
                        counts["invalid_responses"] += 1
                        continue
                    observed_at = snapshot.fetched_at if snapshot.schema_version == 2 else response.fetched_at
                    in_window = (
                        (window_start is None or window_start <= response.fetched_at)
                        and (cutoff_at is None or response.fetched_at <= cutoff_at)
                    )
                    if in_window and (latest is None or observed_at > latest):
                        latest = observed_at
                    _collect_posts(posts, counts, platform, market, response, tracked_symbols, in_window)
        if counts["batches_loaded"]:
            counts["status"] = "VERIFIED"
        elif counts["batches_invalid"]:
            counts["status"] = "SNAPSHOT_UNREADABLE_OR_INVALID"
        elif counts["batches_late"]:
            counts["status"] = "SNAPSHOT_AFTER_CUTOFF"
        else:
            counts["status"] = "SNAPSHOT_MISSING"
    return tuple(posts), latest, diagnostics


def _collect_posts(
    posts: list[SocialPost], counts: dict[str, int | str], platform: str, market: Market,
    response: Response, tracked_symbols: frozenset[str], in_window: bool,
) -> None:
    try:
        parsed, rejected = parse_response_posts(platform, market, response, tracked_symbols)
    except (ElementTree.ParseError, LookupError, *POST_ERRORS):
        counts["invalid_responses"] += 1
        return
    counts["parsed_posts"] += len(parsed)
    counts["invalid_rows"] += rejected
    if in_window and (parsed or not rejected):
        observed_at = response.fetched_at.isoformat()
        counts["first_usable_at"] = min(counts.get("first_usable_at", observed_at), observed_at)
    posts.extend(parsed)


def parse_response_posts(
    platform: str, market: Market, response: Response, tracked_symbols: frozenset[str],
) -> tuple[tuple[SocialPost, ...], int]:
    cn_extractor = _cn_extractor() if market is Market.CN else None
    if platform == "xhs":
        posts = tuple(item.post for item in parse_xhs(json.loads(response.body), market, response.fetched_at))
        for post in posts:
            post.text.encode("utf-8")
        return posts, 0
    if platform == "bluesky" and response.source.startswith(("author:", "feed:")):
        rows = json.loads(response.body)["feed"]
        parse = partial(_bluesky_feed_post, tracked_symbols=tracked_symbols, market=market, cn_extractor=cn_extractor)
    elif platform == "bluesky":
        rows = json.loads(response.body)["posts"]
        parse = partial(_bluesky_post, market=market, cn_extractor=cn_extractor)
    elif platform == "stocktwits":
        rows = json.loads(response.body)["messages"]
        parse = partial(_stocktwits_post, market=market, cn_extractor=cn_extractor)
    elif platform == "douyin":
        data = json.loads(response.body)["data"]
        if response.source.startswith("comment:"):
            rows = douyin_rows(data.get("result", data)["data"], "comments")
            parse = partial(_douyin_comment, market=market, cn_extractor=cn_extractor)
        else:
            rows = douyin_rows(data["data"], "video_list")
            parse = partial(_douyin_video, market=market, cn_extractor=cn_extractor)
    else:
        source = response.source.partition(":")[0]
        if source in JSON_NEWS:
            fields, base_parse = JSON_NEWS[source]
            rows = read_json_rows(response.body, *fields)
            parse = partial(base_parse, market=market, cn_extractor=cn_extractor)
        else:
            rows, channel_link = _feed_rows(response.body)
            symbols = _xueqiu_channel_symbols(channel_link) if platform == "xueqiu" else ()
            if not symbols and platform == "xueqiu" and response.source.startswith("dynamic:xueqiu:"):
                dyn_code = response.source.removeprefix("dynamic:xueqiu:").strip().upper()
                if dyn_code:
                    symbols = (dyn_code,)
            parse = partial(_feed_post, symbols=symbols, market=market, cn_extractor=cn_extractor)
    if not isinstance(rows, list):
        raise ValueError("invalid frozen posts")
    posts = []
    rejected = 0
    for row in rows:
        try:
            post = parse(row, platform, response)
        except POST_ERRORS:
            rejected += 1
        else:
            if post is not None:
                posts.append(post)
    return tuple(posts), rejected


def _post(
    platform: str, response: Response, post_id: str, author: str, published: datetime, text: str,
    symbols: tuple[str, ...] = (), likes: int = 0, replies: int = 0, reposts: int = 0,
    native_sentiment: str | None = None, *, market: Market = Market.US,
    cn_extractor: CnTickerExtractor | None = None,
) -> SocialPost:
    if not all(isinstance(value, str) for value in (post_id, author, text, *symbols)) or not text.strip():
        raise ValueError("invalid post text or identity")
    for value in (post_id, author, text, *symbols):
        value.encode("utf-8")
    if any(type(value) is not int for value in (likes, replies, reposts)):
        raise ValueError("invalid engagement counts")
    if market is Market.CN:
        extracted = cn_extractor.extract(text) if cn_extractor is not None else ()
        merged: list[str] = []
        seen_norm: set[str] = set()
        for sym in symbols:
            if not sym:
                continue
            upper = sym.upper()
            key = normalize_cn_symbol(upper) or upper
            if key not in seen_norm:
                seen_norm.add(key)
                merged.append(upper)
        for sym in extracted:
            key = normalize_cn_symbol(sym) or sym.upper()
            if key not in seen_norm:
                seen_norm.add(key)
                merged.append(sym)
        tickers = tuple(merged)
    else:
        tickers = tuple(dict.fromkeys(
            symbol.upper() for symbol in (*symbols, *extract_us_cashtags(text)) if symbol
        ))
    is_dynamic = response.source.startswith("dynamic:")
    return SocialPost(
        platform, post_id, author, published, response.fetched_at, tickers, text, likes, replies, reposts,
        native_sentiment,
        exclude_from_market_index=is_dynamic,
        channel_scope="ticker_dynamic" if is_dynamic else "market",
    )


def _bluesky_post(
    row: dict, platform: str, response: Response, symbols: tuple[str, ...] = (),
    *, market: Market = Market.US, cn_extractor: CnTickerExtractor | None = None,
) -> SocialPost:
    record = row["record"]
    return _post(
        platform, response, row["uri"], row.get("author", {}).get("did", ""),
        parse_utc_timestamp(record["createdAt"], "createdAt"), record["text"], symbols,
        likes=row.get("likeCount", 0), replies=row.get("replyCount", 0),
        reposts=row.get("repostCount", 0), market=market, cn_extractor=cn_extractor,
    )


def _bluesky_feed_post(
    entry: dict, platform: str, response: Response, *, tracked_symbols: frozenset[str],
    market: Market = Market.US, cn_extractor: CnTickerExtractor | None = None,
) -> SocialPost | None:
    post = entry["post"]
    if entry.get("reason") is not None:
        return None
    kind, _, handle = response.source.partition(":")
    if kind == "author" and post["author"]["handle"].lower() != handle:
        return None
    text = post["record"]["text"]
    relevant_symbols = tracked_symbols | US_DISCUSSION_SYMBOLS
    symbols = tuple(symbol for symbol in TICKER_WORD.findall(text) if symbol in relevant_symbols)
    cashtags = extract_us_cashtags(text)
    if not (symbols or cashtags or US_MARKET_TERMS.search(text)):
        return None
    return _bluesky_post(post, platform, response, symbols, market=market, cn_extractor=cn_extractor)


def _stocktwits_post(
    row: dict, platform: str, response: Response,
    *, market: Market = Market.US, cn_extractor: CnTickerExtractor | None = None,
) -> SocialPost:
    post_id = row["id"]
    if type(post_id) is not int and not isinstance(post_id, str):
        raise ValueError("invalid Stocktwits ID")
    symbols = tuple(symbol["symbol"] for symbol in (row.get("symbols") or []))
    fallback_symbol = response.source.removeprefix("dynamic:") if response.source.startswith("dynamic:") else response.source
    entities = row.get("entities")
    sentiment = entities.get("sentiment") if isinstance(entities, dict) else None
    basic = sentiment.get("basic") if isinstance(sentiment, dict) else None
    label = basic.strip().upper() if isinstance(basic, str) else None
    return _post(
        platform, response, str(post_id), str((row.get("user") or {}).get("id", "")),
        parse_utc_timestamp(row["created_at"], "created_at"), row["body"], symbols or (fallback_symbol,),
        likes=(row.get("likes") or {}).get("total", 0), replies=(row.get("conversation") or {}).get("replies", 0),
        reposts=(row.get("reshares") or {}).get("reshared_count", 0),
        native_sentiment=label if label in {"BULLISH", "BEARISH"} else None,
        market=market, cn_extractor=cn_extractor,
    )


def _feed_rows(body: bytes) -> tuple[list[ElementTree.Element], str | None]:
    if b"\x00" in body or b"<!DOCTYPE" in body.upper():
        raise ValueError("invalid XML feed")
    root = ElementTree.fromstring(body)
    if root.tag == "rss":
        return root.findall("channel/item"), root.findtext("channel/link")
    if root.tag == f"{{{ATOM}}}feed":
        return root.findall(f"{{{ATOM}}}entry"), None
    if root.tag == "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}RDF":
        return root.findall(f"{{{RSS1}}}item"), None
    raise ValueError("unknown XML feed")


def _xueqiu_channel_symbols(channel_link: str | None) -> tuple[str, ...]:
    match = re.fullmatch(r"https?://(?:www\.)?xueqiu\.com/S/([A-Za-z0-9.-]+)/?",
                         (channel_link or "").strip(), flags=re.IGNORECASE | re.ASCII)
    if match is None:
        return ()
    code = match[1].upper()
    mainland = re.fullmatch(r"(SH|SZ)([0-9]{6})", code)
    if mainland:
        return (f"{mainland[2]}.{mainland[1]}",)
    return (code,) if re.fullmatch(r"[A-Z][A-Z0-9.-]{0,9}", code) else ()


class _FeedText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def _news_text(*values: str) -> str:
    text_parts = []
    for value in values:
        if not isinstance(value, str):
            continue
        parser = _FeedText()
        parser.feed(value)
        parser.close()
        text = " ".join(" ".join(parser.parts).split())
        if text and text not in text_parts:
            text_parts.append(text)
    return " ".join(text_parts)


def _unix_publication(seconds: int) -> datetime:
    if type(seconds) is not int or seconds <= 0:
        raise ValueError("publication time must be positive Unix seconds")
    return datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=seconds)


def _china_publication(stamp: str) -> datetime:
    if not isinstance(stamp, str):
        raise ValueError("Chinese flash publication time must be a string")
    try:
        return parse_utc_timestamp(stamp, "Chinese flash publication")
    except ValueError:
        local = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S")
        return local.replace(tzinfo=CHINA_TIME).astimezone(timezone.utc)


def _news_id(value: str | int) -> str:
    if type(value) not in {str, int} or not str(value).strip():
        raise ValueError("invalid news ID")
    return str(value).strip()


def _douyin_video(
    row: dict, platform: str, response: Response,
    *, market: Market = Market.CN, cn_extractor: CnTickerExtractor | None = None,
) -> SocialPost:
    title = _news_text(row.get("title"))
    transcript = _news_text(row.get("high_quality_text"))
    text = f"{title} {transcript}".strip() if transcript and transcript not in title else title
    stats = row.get("statistics", {})
    return _post(
        platform, response, "video:" + _news_id(row["item_id"]), row.get("nickname") or "",
        _unix_publication(row["create_time"]), text[:500],
        likes=stats.get("digg_count", 0), replies=stats.get("comment_count", 0), reposts=stats.get("share_count", 0),
        market=market, cn_extractor=cn_extractor,
    )


def _douyin_comment(
    row: dict, platform: str, response: Response,
    *, market: Market = Market.CN, cn_extractor: CnTickerExtractor | None = None,
) -> SocialPost:
    user = row.get("user") or {}
    author = user.get("open_uid") or user.get("nickname") or ""
    return _post(
        platform, response, "comment:" + _news_id(row["cid"]), author,
        _unix_publication(row["create_time"]), _news_text(row["text"]), likes=row.get("digg_count", 0),
        market=market, cn_extractor=cn_extractor,
    )


def _finnhub_post(
    row: dict, platform: str, response: Response,
    *, market: Market = Market.US, cn_extractor: CnTickerExtractor | None = None,
) -> SocialPost:
    related = row.get("related") or ""
    symbols = tuple(value.strip() for value in related.split(",") if value.strip())
    source = response.source.partition(":")[2]
    if not symbols and source and source.isupper():
        symbols = (source,)
    post_id = row.get("url") or "finnhub:" + _news_id(row["id"])
    return _post(platform, response, post_id, row.get("source") or "finnhub",
                 _unix_publication(row["datetime"]), _news_text(row["headline"], row.get("summary")), symbols,
                 market=market, cn_extractor=cn_extractor)


def _wscn_post(
    row: dict, platform: str, response: Response,
    *, market: Market = Market.CN, cn_extractor: CnTickerExtractor | None = None,
) -> SocialPost:
    return _post(
        platform, response, "wscn:" + _news_id(row["id"]), "wallstreetcn",
        _unix_publication(row["display_time"]),
        _news_text(row.get("title"), row.get("content_text") or row.get("content")),
        market=market, cn_extractor=cn_extractor,
    )


def _sina_post(
    row: dict, platform: str, response: Response,
    *, market: Market = Market.CN, cn_extractor: CnTickerExtractor | None = None,
) -> SocialPost:
    return _post(
        platform, response, "sina:" + _news_id(row["id"]), "sina",
        _china_publication(row["create_time"]), _news_text(row["rich_text"]),
        market=market, cn_extractor=cn_extractor,
    )


def _eastmoney_post(
    row: dict, platform: str, response: Response,
    *, market: Market = Market.CN, cn_extractor: CnTickerExtractor | None = None,
) -> SocialPost:
    return _post(
        platform, response, "eastmoney:" + _news_id(row["code"]), "eastmoney",
        _china_publication(row["showTime"]), _news_text(row["title"], row.get("summary")),
        market=market, cn_extractor=cn_extractor,
    )


JSON_NEWS = {
    "finnhub_news": ((), _finnhub_post),
    "wscn_live": (WSCN_ROWS, _wscn_post),
    "sina_zhibo": (SINA_ROWS, _sina_post),
    "eastmoney_flash": (EASTMONEY_ROWS, _eastmoney_post),
}


def _feed_post(
    row: ElementTree.Element, platform: str, response: Response, *, symbols: tuple[str, ...] = (),
    market: Market = Market.US, cn_extractor: CnTickerExtractor | None = None,
) -> SocialPost:
    fields = {}
    for child in row:
        key = child.tag.rsplit("}", 1)[-1]
        value = "".join(child.itertext()).strip() or child.get("href", "")
        if value:
            fields.setdefault(key, value)
    stamp = next((fields[key] for key in ("pubDate", "published", "date", "updated") if key in fields), "")
    try:
        published = parse_utc_timestamp(stamp, "feed publication")
    except ValueError:
        if (platform == "us_news" and response.source == "investing_stocks"
                and re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", stamp)):
            # The Investing.com Stocks feed omits the UTC offset in its publication timestamps.
            published = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        else:
            published = parsedate_to_datetime(stamp)
            if published.utcoffset() is None:
                raise ValueError("feed publication requires an explicit timezone")
            published = published.astimezone(timezone.utc)
    text = _news_text(*(fields.get(key, "") for key in ("title", "encoded", "content", "description", "summary")))
    if platform == "taoguba":
        text = " ".join(text.replace("登录后可查看完整文章", "").split())
    # Xueqiu comments can share a quoted article link but have distinct GUIDs.
    preferred, fallback = ("guid", "link") if platform == "xueqiu" else ("link", "guid")
    post_id = fields.get(preferred) or fields.get(fallback) or fields.get("id")
    if not post_id:
        post_id = sha256((published.isoformat() + "\n" + text).encode("utf-8")).hexdigest()
    return _post(platform, response, post_id, fields.get("author", fields.get("creator", "")), published, text,
                 symbols=symbols, market=market, cn_extractor=cn_extractor)
