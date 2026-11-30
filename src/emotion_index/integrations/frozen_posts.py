"""Read verified frozen public responses as timestamped social posts."""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from functools import partial
from hashlib import sha256
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree

from emotion_index.domain.market import Market, MarketSectors, MarketWeights
from emotion_index.domain.models import SocialPost, parse_utc_timestamp
from emotion_index.integrations.capture import (
    SNAPSHOT_ERRORS, is_batch_filename, iter_platform_snapshot_paths, load_frozen_snapshot,
)
from emotion_index.integrations.providers.http import Response
from emotion_index.integrations.providers.xhs_inbox import parse_posts as parse_xhs

ATOM = "http://www.w3.org/2005/Atom"
RSS1 = "http://purl.org/rss/1.0/"
CASHTAG = re.compile(r"\$([A-Za-z]{1,10}|\d{6}(?:\.[A-Za-z]+)?)\b")
TICKER_WORD = re.compile(r"\b[A-Z]{2,10}\b")
US_MARKET_TERMS = re.compile(
    r"\b(?:stocks?|equities|nasdaq|dow jones|wall street|etfs?|treasur(?:y|ies)|"
    r"federal reserve|vix)\b|\bs&p\s*500\b", re.IGNORECASE,
)
POST_ERRORS = (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError)


def load_market_config(market: Market) -> tuple[MarketWeights, MarketSectors]:
    weights = json.loads(Path("configs/weights.json").read_bytes())[market.value]
    sectors = json.loads(Path("configs/sectors.json").read_bytes())[market.value]
    return (MarketWeights.from_mapping(market, weights["automatic"], weights["xhs_weight"]),
            MarketSectors.from_mapping(market, sectors))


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


def utc_date_span(start_day: date, end_day: date) -> tuple[date, ...]:
    """Return the inclusive UTC dates intersecting a replay window."""
    return tuple(start_day + timedelta(days=offset) for offset in range((end_day - start_day).days + 1))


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
    for platform in sorted(platforms):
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
                    if latest is None or observed_at > latest:
                        latest = observed_at
                    if platform != "apewisdom":
                        in_window = (
                            (window_start is None or window_start <= response.fetched_at)
                            and (cutoff_at is None or response.fetched_at <= cutoff_at)
                        )
                        _collect_posts(posts, counts, platform, market, response, tracked_symbols, in_window)
        if counts["batches_loaded"]:
            counts["status"] = "AGGREGATE_ONLY" if platform == "apewisdom" else "VERIFIED"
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
        parsed, rejected = _parse(platform, market, response, tracked_symbols)
    except (ElementTree.ParseError, LookupError, *POST_ERRORS):
        counts["invalid_responses"] += 1
        return
    counts["parsed_posts"] += len(parsed)
    counts["invalid_rows"] += rejected
    if in_window and (parsed or not rejected):
        observed_at = response.fetched_at.isoformat()
        counts["first_usable_at"] = min(counts.get("first_usable_at", observed_at), observed_at)
    posts.extend(parsed)


def _parse(
    platform: str, market: Market, response: Response, tracked_symbols: frozenset[str],
) -> tuple[tuple[SocialPost, ...], int]:
    if platform == "xhs":
        posts = tuple(item.post for item in parse_xhs(json.loads(response.body), market, response.fetched_at))
        for post in posts:
            post.text.encode("utf-8")
        return posts, 0
    if platform == "bluesky" and response.source.startswith(("author:", "feed:")):
        rows = json.loads(response.body)["feed"]
        parse = partial(_bluesky_feed_post, tracked_symbols=tracked_symbols)
    elif platform == "bluesky":
        rows = json.loads(response.body)["posts"]
        parse = _bluesky_post
    elif platform == "stocktwits":
        rows = json.loads(response.body)["messages"]
        parse = _stocktwits_post
    else:
        rows = _feed_rows(response.body)
        parse = _feed_post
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
) -> SocialPost:
    if not all(isinstance(value, str) for value in (post_id, author, text, *symbols)) or not text.strip():
        raise ValueError("invalid post text or identity")
    for value in (post_id, author, text, *symbols):
        value.encode("utf-8")
    if any(type(value) is not int for value in (likes, replies, reposts)):
        raise ValueError("invalid engagement counts")
    tickers = tuple(dict.fromkeys(symbol.upper() for symbol in (*symbols, *CASHTAG.findall(text))))
    return SocialPost(platform, post_id, author, published, response.fetched_at, tickers, text, likes, replies, reposts)


def _bluesky_post(
    row: dict, platform: str, response: Response, symbols: tuple[str, ...] = (),
) -> SocialPost:
    record = row["record"]
    return _post(
        platform, response, row["uri"], row.get("author", {}).get("did", ""),
        parse_utc_timestamp(record["createdAt"], "createdAt"), record["text"], symbols,
        likes=row.get("likeCount", 0), replies=row.get("replyCount", 0),
        reposts=row.get("repostCount", 0),
    )


def _bluesky_feed_post(
    entry: dict, platform: str, response: Response, *, tracked_symbols: frozenset[str],
) -> SocialPost | None:
    post = entry["post"]
    if entry.get("reason") is not None:
        return None
    kind, _, handle = response.source.partition(":")
    if kind == "author" and post["author"]["handle"].lower() != handle:
        return None
    text = post["record"]["text"]
    symbols = tuple(symbol for symbol in TICKER_WORD.findall(text) if symbol in tracked_symbols)
    cashtags = {tag.upper() for tag in CASHTAG.findall(text)}
    if not (symbols or cashtags.intersection(tracked_symbols) or US_MARKET_TERMS.search(text)):
        return None
    return _bluesky_post(post, platform, response, symbols)


def _stocktwits_post(row: dict, platform: str, response: Response) -> SocialPost:
    post_id = row["id"]
    if type(post_id) is not int and not isinstance(post_id, str):
        raise ValueError("invalid Stocktwits ID")
    symbols = tuple(symbol["symbol"] for symbol in (row.get("symbols") or []))
    return _post(
        platform, response, str(post_id), str((row.get("user") or {}).get("id", "")),
        parse_utc_timestamp(row["created_at"], "created_at"), row["body"], symbols or (response.source,),
        likes=(row.get("likes") or {}).get("total", 0), replies=(row.get("conversation") or {}).get("replies", 0),
        reposts=(row.get("reshares") or {}).get("reshared_count", 0),
    )


def _feed_rows(body: bytes) -> list[ElementTree.Element]:
    if b"\x00" in body or b"<!DOCTYPE" in body.upper():
        raise ValueError("invalid XML feed")
    root = ElementTree.fromstring(body)
    if root.tag == "rss":
        return root.findall("channel/item")
    if root.tag == f"{{{ATOM}}}feed":
        return root.findall(f"{{{ATOM}}}entry")
    if root.tag == "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}RDF":
        return root.findall(f"{{{RSS1}}}item")
    raise ValueError("unknown XML feed")


class _FeedText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def _feed_post(row: ElementTree.Element, platform: str, response: Response) -> SocialPost:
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
        published = parsedate_to_datetime(stamp)
        if published.utcoffset() is None:
            raise ValueError("feed publication requires an explicit timezone")
        published = published.astimezone(timezone.utc)
    text_parts = []
    for field in ("title", "encoded", "content", "description", "summary"):
        parser = _FeedText()
        parser.feed(fields.get(field, ""))
        parser.close()
        text = " ".join(" ".join(parser.parts).split())
        if text and text not in text_parts:
            text_parts.append(text)
    text = " ".join(text_parts)
    # The per-market capture route provides the scope. Prefer the shared item link across overlapping feeds.
    post_id = fields.get("link") or fields.get("guid") or fields.get("id")
    if not post_id:
        post_id = sha256((published.isoformat() + "\n" + text).encode("utf-8")).hexdigest()
    return _post(platform, response, post_id, fields.get("author", fields.get("creator", "")), published, text)
