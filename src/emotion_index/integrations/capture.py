"""Capture providers into immutable snapshots and per-run receipts."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable, Iterator, Mapping
from uuid import uuid4

from emotion_index.domain.market import Market
from emotion_index.domain.models import parse_utc_timestamp
from emotion_index.integrations.file_lock import file_lock
from emotion_index.integrations.providers.apewisdom import feeds as apewisdom_feeds
from emotion_index.integrations.providers.bluesky import feeds as bluesky_feeds
from emotion_index.integrations.providers.cn_anchor import feeds as cn_anchor_feeds
from emotion_index.integrations.providers.cn_flash import feeds as cn_flash_feeds
from emotion_index.integrations.providers.feed_registry import load_feed_registry
from emotion_index.integrations.providers.finnhub_news import feeds as finnhub_news_feeds
from emotion_index.integrations.providers.http import XUEQIU_UNAUTHORIZED, Feed, Response
from emotion_index.integrations.providers.rss_feeds import feeds as rss_feeds
from emotion_index.integrations.providers.stocktwits import feeds as stocktwits_feeds
from emotion_index.integrations.providers.us_anchor import feeds as us_anchor_feeds
from emotion_index.integrations.providers.xhs_inbox import collect as collect_xhs
from emotion_index.integrations.storage import atomic_publish_bytes

SNAPSHOT_ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def scheduled_session_date(market: Market) -> date | None:
    # All deployed schedules occur on the same UTC and exchange calendar date.
    day = utc_now().date()
    closures = os.environ.get(f"EMOTION_INDEX_{market.value}_MARKET_HOLIDAYS", "")
    holidays = {date.fromisoformat(value.strip()) for value in closures.split(",") if value.strip()}
    return day if day.weekday() < 5 and day not in holidays else None


@dataclass(frozen=True)
class CaptureReceipt:
    finished_at: datetime
    flags: tuple[str, ...]
    checked_xueqiu: bool


def load_capture_receipts(raw_market: Path, market: Market, day: date) -> tuple[CaptureReceipt, ...]:
    """Read sanitized capture outcomes including failures that produced no raw snapshot."""
    receipts = []
    for path in (raw_market / "_receipts" / day.isoformat()).glob("*.json"):
        try:
            document = json.loads(path.read_bytes())
            if (document["schema_version"], document["market"], document["capture_date"]) != (
                1, market.value, day.isoformat(),
            ):
                continue
            start = parse_utc_timestamp(document["started_at"], "started_at")
            finish = parse_utc_timestamp(document["finished_at"], "finished_at")
            if start.date() != day or start > finish:
                continue
            xueqiu = [source for source in document["platforms"] if source["platform"] == "xueqiu"]
            flags = tuple(sorted({
                XUEQIU_UNAUTHORIZED
                for source in xueqiu
                for response in source["responses"] if response["reason"] == XUEQIU_UNAUTHORIZED
            }))
        except SNAPSHOT_ERRORS:
            continue
        receipts.append(CaptureReceipt(finish, flags, bool(xueqiu)))
    return tuple(sorted(receipts, key=lambda receipt: receipt.finished_at))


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
    platform: str, inputs: list[Feed], market: Market, runtime: Path, output: Path,
    capture_date: str, now: Callable[[], datetime], append: bool,
) -> dict:
    relative = Path(platform) / f"{capture_date}.json"
    identity = {"schema_version": 1, "market": market.value, "platform": platform, "capture_date": capture_date}
    summary = {"platform": platform, "snapshot": None, "responses": []}
    if not append:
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


def capture_market(
    market: Market, runtime: Path = Path(".runtime"), *, env: Mapping[str, str] | None = None,
    clock: Callable[[], datetime] = utc_now, append: bool = False, scope: str = "all",
) -> Path:
    if scope not in {"all", "social", "anchors"}:
        raise ValueError("scope must be all, social, or anchors")
    config = os.environ if env is None else env

    def now() -> datetime:
        timestamp = clock()
        if timestamp.utcoffset() is None:
            raise ValueError("capture clock must be timezone-aware")
        return timestamp.astimezone(timezone.utc)

    started_at = now()
    capture_date = started_at.date().isoformat()
    output = runtime / "data" / "raw" / market.value
    feeds = ()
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
    if scope != "social":
        anchors = us_anchor_feeds(config) if market is Market.US else cn_anchor_feeds()
        feeds = (*feeds, *anchors)
    by_platform: dict[str, list[Feed]] = {}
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

    return _write_json(output / "_receipts" / capture_date / f"{uuid4().hex}.json", {
        "schema_version": 1, "market": market.value, "capture_date": capture_date,
        "started_at": started_at.isoformat(), "finished_at": now().isoformat(), "platforms": platforms,
    })
