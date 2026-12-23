"""Capture providers into immutable snapshots and per-run receipts."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
from collections import Counter
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Callable, Iterator, Mapping
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from emotion_index.domain.holidays import default_market_holidays, is_market_trading_day, parse_holiday_dates
from emotion_index.domain.market import Market
from emotion_index.domain.models import parse_utc_timestamp
from emotion_index.domain.ticker_extractor import CnTickerExtractor, normalize_cn_symbol
from emotion_index.integrations.cn_catalog_sync import load_cn_stock_catalog
from emotion_index.integrations.file_lock import file_lock
from emotion_index.integrations.providers.apewisdom import feeds as apewisdom_feeds
from emotion_index.integrations.providers.bluesky import feeds as bluesky_feeds
from emotion_index.integrations.providers.cn_anchor import feeds as cn_anchor_feeds
from emotion_index.integrations.providers.cn_flash import feeds as cn_flash_feeds
from emotion_index.integrations.providers.douyin import (
    DOUYIN_AUTH_REQUIRED, DouyinDisabledFeed, DouyinSearchFeed, feeds as douyin_feeds,
)
from emotion_index.integrations.providers.feed_registry import load_feed_registry
from emotion_index.integrations.providers.finnhub_news import feeds as finnhub_news_feeds
from emotion_index.integrations.providers.http import (
    HTTP_TIMEOUT, XUEQIU_UNAUTHORIZED, Feed, PaginatedFeed, Response, json_list, read_json_rows,
)
from emotion_index.integrations.providers.rss_feeds import _validate as validate_rss_feed, feeds as rss_feeds
from emotion_index.integrations.providers.stocktwits import _next_url as stocktwits_next_url, feeds as stocktwits_feeds
from emotion_index.integrations.providers.us_anchor import feeds as us_anchor_feeds
from emotion_index.integrations.providers.xhs_inbox import collect as collect_xhs
from emotion_index.integrations.storage import atomic_publish_bytes

SNAPSHOT_ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError)
REPORT_SESSIONS = frozenset({"close", "weekend"})
BEIJING = timezone(timedelta(hours=8))
CaptureFeed = Feed | DouyinDisabledFeed | DouyinSearchFeed
DEFAULT_MAX_DYNAMIC_TICKERS = 10
_US_TICKER_RE = re.compile(r"^[A-Z][A-Z0-9.-]{0,9}$")
_XUEQIU_ROUTE_SYMBOL_RE = re.compile(r"/xueqiu/stock_info/([A-Za-z0-9.-]+)/discuss", re.IGNORECASE)


class _UsEasternFallback(tzinfo):
    """US Eastern time under the DST rules in effect since 2007."""

    _STANDARD = timedelta(hours=-5)
    _HOUR = timedelta(hours=1)

    @staticmethod
    def _transitions(year: int) -> tuple[datetime, datetime]:
        march = datetime(year, 3, 8, 2)
        november = datetime(year, 11, 1, 2)
        return tuple(day + timedelta(days=(6 - day.weekday()) % 7) for day in (march, november))

    def dst(self, dt: datetime | None) -> timedelta:
        if dt is None or dt.year < 2007:
            return timedelta(0)
        start, end = self._transitions(dt.year)
        wall = dt.replace(tzinfo=None)
        if start <= wall < start + self._HOUR:
            return self._HOUR if dt.fold else timedelta(0)
        if end - self._HOUR <= wall < end:
            return timedelta(0) if dt.fold else self._HOUR
        return self._HOUR if start + self._HOUR <= wall < end else timedelta(0)

    def utcoffset(self, dt: datetime | None) -> timedelta:
        return self._STANDARD + self.dst(dt)

    def tzname(self, dt: datetime | None) -> str:
        return "EDT" if self.dst(dt) else "EST"

    def fromutc(self, dt: datetime) -> datetime:
        if dt.tzinfo is not self:
            raise ValueError("fromutc requires this timezone")
        standard = dt + self._STANDARD
        if standard.year < 2007:
            return standard
        start, end = self._transitions(standard.year)
        wall = standard.replace(tzinfo=None)
        if start <= wall < end - self._HOUR:
            return standard + self._HOUR
        return standard.replace(fold=int(end - self._HOUR <= wall < end))


def market_timezone(market: Market) -> tzinfo:
    if market is Market.CN:
        return BEIJING
    try:
        return ZoneInfo("America/New_York")
    except ZoneInfoNotFoundError:
        return _UsEasternFallback()


def market_local_date(market: Market, moment: datetime) -> date:
    if moment.utcoffset() is None:
        raise ValueError("moment must be timezone-aware")
    return moment.astimezone(market_timezone(market)).date()


def market_session_utc_bounds(market: Market, day: date) -> tuple[datetime, datetime]:
    """Return the inclusive UTC bounds of an exchange-local calendar day."""
    zone = market_timezone(market)
    start = datetime.combine(day, time.min, zone).astimezone(timezone.utc)
    next_start = datetime.combine(day + timedelta(days=1), time.min, zone).astimezone(timezone.utc)
    return start, next_start - timedelta(microseconds=1)


def exchange_utc_dates(market: Market, day: date) -> tuple[date, ...]:
    start, end = market_session_utc_bounds(market, day)
    return start.date(), end.date()


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def scheduled_session_date(
    market: Market, *, session: str = "close", holidays: frozenset[date] | None = None,
) -> date | None:
    if session not in REPORT_SESSIONS:
        raise ValueError("session must be close or weekend")
    day = market_local_date(market, utc_now())
    if session == "weekend":
        return day if day.weekday() == 6 else None
    if holidays is None:
        env_name = f"EMOTION_INDEX_{market.value}_MARKET_HOLIDAYS"
        extra = parse_holiday_dates(os.environ.get(env_name, ""), env_name)
        effective_holidays = default_market_holidays(market) | extra
    else:
        effective_holidays = holidays
    return day if is_market_trading_day(market, day, holidays=effective_holidays) else None


@dataclass(frozen=True)
class CaptureReceipt:
    finished_at: datetime
    flags: tuple[str, ...]
    checked_xueqiu: bool
    checked_douyin: bool = False
    douyin_flags: tuple[str, ...] = ()


def load_capture_receipts(raw_market: Path, market: Market, day: date) -> tuple[CaptureReceipt, ...]:
    """Read sanitized capture outcomes including failures that produced no raw snapshot."""
    receipts = []
    for utc_day in exchange_utc_dates(market, day):
        receipts.extend(_load_utc_capture_receipts(raw_market, market, utc_day, day))
    return tuple(sorted(receipts, key=lambda receipt: receipt.finished_at))


def _load_utc_capture_receipts(
    raw_market: Path, market: Market, utc_day: date, day: date,
) -> Iterator[CaptureReceipt]:
    for path in (raw_market / "_receipts" / utc_day.isoformat()).glob("*.json"):
        try:
            document = json.loads(path.read_bytes())
            if (document["schema_version"], document["market"], document["capture_date"]) != (
                1, market.value, utc_day.isoformat(),
            ):
                continue
            start = parse_utc_timestamp(document["started_at"], "started_at")
            finish = parse_utc_timestamp(document["finished_at"], "finished_at")
            if start.date() != utc_day or start > finish or market_local_date(market, start) != day:
                continue
            platforms = {source["platform"]: source["responses"] for source in document["platforms"]}
            xueqiu_flags = _auth_flags(platforms.get("xueqiu", []), XUEQIU_UNAUTHORIZED)
            douyin_flags = _auth_flags(platforms.get("douyin", []), DOUYIN_AUTH_REQUIRED)
        except SNAPSHOT_ERRORS:
            continue
        yield CaptureReceipt(finish, xueqiu_flags, "xueqiu" in platforms, "douyin" in platforms, douyin_flags)


def _auth_flags(responses: list[dict], alert: str) -> tuple[str, ...]:
    return (alert,) if any(response["reason"] == alert for response in responses) else ()


def _encode_response(response: Response) -> dict:
    observed = response.fetched_at
    timestamp = observed.isoformat() if observed is not None else None
    item = {
        "source": response.source, "reason": response.reason, "http_status": response.http_status,
        "fetched_at": timestamp, "available_at": timestamp,
    }
    if response.body is not None:
        item.update(
            sha256=hashlib.sha256(response.body).hexdigest(),
            payload_base64=base64.b64encode(response.body).decode("ascii"),
        )
    return item


def _write_json(path: Path, document: dict) -> Path:
    return atomic_publish_bytes(path, (json.dumps(document, ensure_ascii=True, indent=2) + "\n").encode("utf-8"))


def _receipt_entries(entries: list[dict]) -> list[dict]:
    return [{key: value for key, value in entry.items() if key != "payload_base64"} for entry in entries]


def _verified_payloads(document: dict, snapshot_time: datetime) -> Iterator[Response]:
    entries = document["responses"]
    if not isinstance(entries, list) or not any("payload_base64" in entry for entry in entries):
        raise ValueError("snapshot must contain a raw response")
    for entry in entries:
        if "payload_base64" in entry:
            available = parse_utc_timestamp(entry["available_at"], "available_at")
            fetched = parse_utc_timestamp(entry["fetched_at"], "fetched_at")
            if not fetched == available <= snapshot_time:
                raise ValueError("inconsistent response timestamps")
            body = base64.b64decode(entry["payload_base64"], validate=True)
            if hashlib.sha256(body).hexdigest() != entry["sha256"]:
                raise ValueError("frozen response SHA-256 mismatch")
            yield Response(entry["source"], entry["reason"], body, fetched, entry["http_status"])


def is_batch_filename(name: str) -> bool:
    return re.fullmatch(r"\d{6}Z_[0-9a-f]{8}\.json", name, flags=re.ASCII) is not None


def iter_platform_snapshot_paths(raw_market: Path, platform: str, day: date) -> tuple[Path, ...]:
    directory = raw_market / platform
    legacy = directory / f"{day}.json"
    batches = (directory / day.isoformat()).glob("*.json")
    return ((legacy,) if legacy.is_file() else ()) + tuple(sorted(
        path for path in batches if is_batch_filename(path.name) and path.is_file()
    ))


@dataclass(frozen=True)
class FrozenSnapshot:
    schema_version: int
    fetched_at: datetime
    responses: tuple[Response, ...]

    def is_late_batch(self, cutoff_at: datetime | None) -> bool:
        return self.schema_version == 2 and cutoff_at is not None and self.fetched_at > cutoff_at


def load_available_responses(path: Path, cutoff_at: datetime) -> tuple[Response, ...]:
    """Verify raw bytes and return the successful observations available by the replay cutoff."""
    if cutoff_at.utcoffset() is None:
        raise ValueError("cutoff_at must be timezone-aware")
    snapshot = load_frozen_snapshot(path)
    if snapshot.is_late_batch(cutoff_at):
        return ()
    return tuple(response for response in snapshot.responses
                 if response.reason is None and response.fetched_at <= cutoff_at)


def load_frozen_responses(path: Path, *, identity: dict | None = None) -> tuple[Response, ...]:
    """Verify the frozen envelope and payload hashes before exposing any observations."""
    return load_frozen_snapshot(path, identity=identity).responses


def _verify_snapshot(path: Path, document: dict, identity: dict | None) -> FrozenSnapshot:
    if document.get("provenance", "POINT_IN_TIME_VERIFIED") != "POINT_IN_TIME_VERIFIED":
        raise ValueError("only point-in-time observations can enter live replay")
    if identity is not None and any(document[field] != value for field, value in identity.items()):
        raise ValueError("frozen snapshot identity mismatch")
    version = document["schema_version"]
    if type(version) is not int or version not in {1, 2}:
        raise ValueError("unsupported snapshot schema_version")
    fetched = parse_utc_timestamp(document["fetched_at"], "fetched_at")
    if fetched != parse_utc_timestamp(document["available_at"], "available_at"):
        raise ValueError("inconsistent snapshot timestamps")
    if version == 2:
        day = fetched.date().isoformat()
        if (not is_batch_filename(path.name) or path.stem != document["batch_id"]
                or not path.stem.startswith(fetched.strftime("%H%M%SZ_"))
                or path.parent.name != day or document["capture_date"] != day):
            raise ValueError("frozen batch identity mismatch")
    elif is_batch_filename(path.name):
        raise ValueError("legacy snapshot cannot use a batch filename")
    return FrozenSnapshot(version, fetched, tuple(_verified_payloads(document, fetched)))


def load_frozen_snapshot(path: Path, *, identity: dict | None = None) -> FrozenSnapshot:
    return _verify_snapshot(path, json.loads(path.read_bytes()), identity)


def _existing_snapshot(target: Path, identity: dict) -> list[dict] | None:
    try:
        document = json.loads(target.read_bytes())
    except FileNotFoundError:
        return None
    _verify_snapshot(target, document, identity)
    return _receipt_entries(document["responses"])


def _deduplicate_xhs_entries(output: Path, market: Market, day: date, entries: list[dict]) -> None:
    identity = {"market": market.value, "platform": "xhs", "capture_date": day.isoformat()}
    seen = set()
    for path in iter_platform_snapshot_paths(output, "xhs", day):
        try:
            responses = load_frozen_responses(path, identity=identity)
        except SNAPSHOT_ERRORS:
            continue
        seen.update(hashlib.sha256(response.body).hexdigest() for response in responses if response.reason is None)
    for entry in entries:
        if entry["reason"] is not None:
            continue
        digest = entry["sha256"]
        if digest in seen:
            entry["reason"] = "ALREADY_FROZEN_TODAY"
            del entry["payload_base64"]
        seen.add(digest)


def _capture_platform(
    platform: str, inputs: list[CaptureFeed], market: Market, runtime: Path, output: Path,
    capture_date: str, now: Callable[[], datetime], append: bool,
) -> dict:
    relative = Path(platform) / f"{capture_date}.json"
    identity = {"schema_version": 1, "market": market.value, "platform": platform, "capture_date": capture_date}
    summary = {"platform": platform, "snapshot": None, "responses": []}
    if not append and not any(isinstance(feed, DouyinDisabledFeed) for feed in inputs):
        try:
            existing = _existing_snapshot(output / relative, identity)
        except SNAPSHOT_ERRORS:
            return {**summary, "status": "FAILED", "reason": "SNAPSHOT_UNREADABLE_OR_INVALID"}
        if existing is not None:
            return {**summary, "status": "REUSED", "snapshot": relative.as_posix(), "responses": existing}

    responses = (collect_xhs(runtime / "inbox" / "xhs", market, now) if platform == "xhs"
                 else tuple(response for feed in inputs for response in feed.collect_responses(now)))
    entries = [_encode_response(response) for response in responses]
    observed = [response.fetched_at for response in responses if response.body is not None]
    fetched_at = max(observed, default=None)
    if append and fetched_at is not None:
        day = fetched_at.date()
        batch_id = f"{fetched_at:%H%M%SZ}_{uuid4().hex[:8]}"
        relative = Path(platform) / day.isoformat() / f"{batch_id}.json"
        identity.update(schema_version=2, capture_date=day.isoformat(), batch_id=batch_id)
        if platform == "xhs" and any(entry["reason"] is None for entry in entries):
            _deduplicate_xhs_entries(output, market, day, entries)

    summary["responses"] = _receipt_entries(entries)
    successes = sum(entry["reason"] is None for entry in entries)
    duplicates = sum(entry["reason"] == "ALREADY_FROZEN_TODAY" for entry in entries)
    if not successes or fetched_at is None:
        if duplicates:
            return {**summary, "status": "REUSED" if duplicates == len(entries) else "UNAVAILABLE",
                    "reason": "ALREADY_FROZEN_TODAY"}
        return {**summary, "status": "UNAVAILABLE"}

    available_at = fetched_at.isoformat()
    try:
        _write_json(output / relative, {
            **identity, "fetched_at": available_at, "available_at": available_at, "responses": entries,
        })
    except FileExistsError:
        return {**summary, "status": "FAILED", "reason": "SNAPSHOT_IDENTITY_CONFLICT"}
    except OSError:
        return {**summary, "status": "FAILED", "reason": "SNAPSHOT_WRITE_FAILED"}
    return {**summary, "snapshot": relative.as_posix(),
            "status": "CAPTURED" if successes + duplicates == len(entries) else "PARTIAL"}


def configured_max_dynamic_tickers(env: Mapping[str, str] | None = None) -> int:
    source = os.environ if env is None else env
    raw = source.get("EMOTION_INDEX_MAX_DYNAMIC_TICKERS")
    if raw is None or not raw.strip():
        return DEFAULT_MAX_DYNAMIC_TICKERS
    try:
        value = int(raw.strip())
        if value >= 0:
            return value
    except ValueError:
        pass
    raise ValueError("EMOTION_INDEX_MAX_DYNAMIC_TICKERS 必须为非负整数。")


def _fixed_xueqiu_symbols(routes: list[str], market: Market) -> set[str]:
    fixed: set[str] = set()
    for route in routes:
        match = _XUEQIU_ROUTE_SYMBOL_RE.search(route)
        if not match:
            continue
        sym = match.group(1).upper()
        if market is Market.CN:
            norm = normalize_cn_symbol(sym)
            if norm:
                fixed.add(norm)
        else:
            fixed.add(sym)
    return fixed


def select_dynamic_us_tickers(
    output: Path, capture_day: date, fixed_symbols: frozenset[str], max_tickers: int = DEFAULT_MAX_DYNAMIC_TICKERS,
) -> tuple[str, ...]:
    """Pick up to max_tickers from ApeWisdom Top 20 not covered by fixed US symbols."""
    if max_tickers <= 0:
        return ()
    ranked: list[tuple[int, str]] = []
    identity = {"market": "US", "platform": "apewisdom", "capture_date": capture_day.isoformat()}
    for path in iter_platform_snapshot_paths(output, "apewisdom", capture_day):
        try:
            snapshot = load_frozen_snapshot(path, identity=identity)
        except SNAPSHOT_ERRORS:
            continue
        for resp in snapshot.responses:
            if resp.reason is not None or resp.body is None:
                continue
            try:
                rows = read_json_rows(resp.body, "results")
            except SNAPSHOT_ERRORS:
                continue
            for row in rows:
                if not isinstance(row, dict):
                    continue
                ticker = str(row.get("ticker", "")).strip().upper()
                rank = row.get("rank")
                if isinstance(rank, int) and 1 <= rank <= 20 and _US_TICKER_RE.fullmatch(ticker):
                    ranked.append((rank, ticker))
    selected: list[str] = []
    seen: set[str] = set()
    for _, ticker in sorted(ranked, key=lambda item: (item[0], item[1])):
        if ticker in fixed_symbols or ticker in seen:
            continue
        seen.add(ticker)
        selected.append(ticker)
        if len(selected) >= max_tickers:
            break
    return tuple(selected)


def select_dynamic_cn_tickers(
    output: Path, capture_day: date, fixed_codes: frozenset[str],
    extractor: CnTickerExtractor | None = None, max_tickers: int = DEFAULT_MAX_DYNAMIC_TICKERS,
) -> tuple[str, ...]:
    """Pick up to max_tickers hottest CN stocks mentioned in Stage 1 streams outside fixed Xueqiu list."""
    if max_tickers <= 0:
        return ()
    cn_extractor = extractor if extractor is not None else CnTickerExtractor(load_cn_stock_catalog())
    counts: Counter[str] = Counter()
    for platform in ("taoguba", "xueqiu", "cls", "jisilu", "chinese_news", "douyin"):
        identity = {"market": "CN", "platform": platform, "capture_date": capture_day.isoformat()}
        for path in iter_platform_snapshot_paths(output, platform, capture_day):
            try:
                snapshot = load_frozen_snapshot(path, identity=identity)
            except SNAPSHOT_ERRORS:
                continue
            for resp in snapshot.responses:
                if resp.reason is not None or resp.body is None or resp.source.startswith("dynamic:"):
                    continue
                try:
                    raw_text = resp.body.decode("utf-8", errors="ignore")
                except Exception:
                    continue
                for code in cn_extractor.extract(raw_text):
                    if code not in fixed_codes:
                        counts[code] += 1
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return tuple(code for code, _ in ranked[:max_tickers])


def _dynamic_stage_feeds(
    market: Market, registry: dict, config: Mapping[str, str], output: Path, capture_day: date,
    max_dynamic: int,
) -> tuple[tuple[str, ...], dict[str, list[CaptureFeed]]]:
    if max_dynamic <= 0:
        return (), {}
    base = config.get("EMOTION_INDEX_RSSHUB_BASE_URL", "").strip().rstrip("/")
    rsshub_routes = registry.get("rsshub_default_paths", {}).get("xueqiu", [])
    dynamic_by_platform: dict[str, list[CaptureFeed]] = {}

    if market is Market.US:
        fixed = frozenset(s.upper() for s in registry["stocktwits"]["symbols"]) | _fixed_xueqiu_symbols(rsshub_routes, market)
        tickers = select_dynamic_us_tickers(output, capture_day, fixed, max_tickers=max_dynamic)
        if not tickers:
            return (), {}
        delay = registry["stocktwits"].get("delay_seconds", 0.3)
        validate = json_list("messages")
        dynamic_by_platform["stocktwits"] = [
            PaginatedFeed(
                "stocktwits", f"dynamic:{sym}",
                f"https://api.stocktwits.com/api/2/streams/symbol/{sym}.json",
                validate, max_pages=1, delay_seconds=delay, next_url=stocktwits_next_url,
            )
            for sym in tickers
        ]
        if base:
            dynamic_by_platform["xueqiu"] = [
                Feed(
                    "xueqiu", f"dynamic:xueqiu:{sym}",
                    f"{base}/xueqiu/stock_info/{sym}/discuss",
                    validate_rss_feed, xueqiu=True, timeout=HTTP_TIMEOUT,
                )
                for sym in tickers
            ]
        return tickers, dynamic_by_platform

    fixed = frozenset(_fixed_xueqiu_symbols(rsshub_routes, market))
    tickers = select_dynamic_cn_tickers(output, capture_day, fixed, max_tickers=max_dynamic)
    if not tickers or not base:
        return tickers, {}
    dynamic_by_platform["xueqiu"] = [
        Feed(
            "xueqiu", f"dynamic:xueqiu:{code}",
            f"{base}/xueqiu/stock_info/{code}/discuss",
            validate_rss_feed, xueqiu=True, timeout=HTTP_TIMEOUT,
        )
        for code in tickers
    ]
    return tickers, dynamic_by_platform


def capture_market(
    market: Market, runtime: Path = Path(".runtime"), *, env: Mapping[str, str] | None = None,
    clock: Callable[[], datetime] = utc_now, append: bool = False, scope: str = "all",
    max_dynamic_tickers: int | None = None,
) -> Path:
    if scope not in {"all", "social", "anchors"}:
        raise ValueError("scope must be all, social, or anchors")
    config = os.environ if env is None else env
    dynamic_limit = (
        configured_max_dynamic_tickers(config) if max_dynamic_tickers is None else max_dynamic_tickers
    )

    def now() -> datetime:
        timestamp = clock()
        if timestamp.utcoffset() is None:
            raise ValueError("capture clock must be timezone-aware")
        return timestamp.astimezone(timezone.utc)

    started_at = now()
    capture_date = started_at.date().isoformat()
    output = runtime / "data" / "raw" / market.value
    feeds = ()
    registry: dict = {}
    if scope != "anchors":
        registry = load_feed_registry()[market.value]
        feeds = rss_feeds(market, config, registry)
        if market is Market.US:
            feeds = (
                *apewisdom_feeds(registry["apewisdom"]), *bluesky_feeds(registry["bluesky"]),
                *stocktwits_feeds(registry["stocktwits"]), *feeds,
                *finnhub_news_feeds(registry["finnhub_news"], config, started_at.date()),
            )
        else:
            feeds = (*feeds, *cn_flash_feeds(registry["cn_flash"]))
        feeds = (*feeds, *douyin_feeds(registry.get("douyin"), config))
    if scope != "social":
        anchors = us_anchor_feeds(config) if market is Market.US else cn_anchor_feeds()
        feeds = (*feeds, *anchors)
    by_platform: dict[str, list[CaptureFeed]] = {}
    for feed in feeds:
        by_platform.setdefault(feed.platform, []).append(feed)
    if scope != "anchors":
        by_platform["xhs"] = []

    platforms = []
    for platform, inputs in by_platform.items():
        lock = file_lock(runtime / "tmp" / f"capture-xhs-{market.value}.lock") if platform == "xhs" else nullcontext()
        try:
            with lock:
                summary = _capture_platform(platform, inputs, market, runtime, output, capture_date, now, append)
        except OSError:
            summary = {"platform": platform, "snapshot": None, "responses": [],
                       "status": "FAILED", "reason": "SNAPSHOT_UNREADABLE_OR_INVALID"}
        platforms.append(summary)

    dynamic_tickers: tuple[str, ...] = ()
    dynamic_platforms: list[dict] = []
    if scope != "anchors" and dynamic_limit > 0 and registry:
        dynamic_tickers, dyn_feeds = _dynamic_stage_feeds(
            market, registry, config, output, started_at.date(), dynamic_limit,
        )
        for platform, inputs in dyn_feeds.items():
            try:
                dyn_summary = _capture_platform(
                    platform, inputs, market, runtime, output, capture_date, now, append=True,
                )
            except OSError:
                dyn_summary = {"platform": platform, "snapshot": None, "responses": [],
                               "status": "FAILED", "reason": "SNAPSHOT_UNREADABLE_OR_INVALID"}
            dynamic_platforms.append(dyn_summary)

    receipt_doc: dict = {
        "schema_version": 1, "market": market.value, "capture_date": capture_date,
        "started_at": started_at.isoformat(), "finished_at": now().isoformat(), "platforms": platforms,
    }
    if dynamic_tickers or dynamic_platforms:
        receipt_doc["dynamic_tickers"] = list(dynamic_tickers)
        receipt_doc["dynamic_platforms"] = dynamic_platforms
    return _write_json(output / "_receipts" / capture_date / f"{uuid4().hex}.json", receipt_doc)
