"""Load the credential-free feed registry and expand site-local RSS settings."""

import json
import re
from math import isfinite
from pathlib import Path
from typing import Mapping
from urllib.parse import parse_qsl, urlsplit

from emotion_index.domain.market import Market

REGISTRY_PATH = Path("configs/feeds.json")
SYMBOL = re.compile(r"[A-Z][A-Z0-9.-]*")
NAME = re.compile(r"[a-z0-9_]+")
SLUG = re.compile(r"[a-z0-9-]+")
FEED_URI = re.compile(r"at://did:[A-Za-z0-9:._%-]+/app\.bsky\.feed\.generator/[A-Za-z0-9._~-]+")
ROUTE = re.compile(r"/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*")
ROUTE_QUERY = re.compile(r"limit=(?:[1-9][0-9]?|100)")
LEGACY_RSS_SOURCES = ("xueqiu", "xueqiu_user", "wallstreetcn", "jin10", "cls")
SECRET_QUERY_KEYS = {"key", "api_key", "apikey", "token", "access_key", "access_token", "code", "password"}


def _public_http_url(value: str) -> bool:
    parts = urlsplit(value)
    return (
        parts.scheme in {"https", "http"} and bool(parts.hostname) and parts.username is None
        and not parts.fragment
        and not any(key.casefold() in SECRET_QUERY_KEYS for key, _ in parse_qsl(parts.query, keep_blank_values=True))
    )


def _validate_rsshub_route(value: str) -> bool:
    path, separator, query = value.partition("?")
    return ROUTE.fullmatch(path) is not None and (not separator or ROUTE_QUERY.fullmatch(query) is not None)


def _items(values: list, check) -> None:
    if type(values) is not list or not values or not all(check(value) for value in values):
        raise ValueError
    if len(set(values)) != len(values):
        raise ValueError


def _mapping(values: dict, check) -> None:
    if type(values) is not dict or not values:
        raise ValueError
    for name, value in values.items():
        if not NAME.fullmatch(name):
            raise ValueError
        check(value)


def _pattern(value: str, pattern: re.Pattern) -> None:
    if not pattern.fullmatch(value):
        raise ValueError


def _integer(value: int, *, maximum: int, minimum: int = 1) -> None:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError


def _pagination(config: dict, *, max_pages: int = 10) -> None:
    _integer(config["max_pages"], maximum=max_pages)
    delay = config["delay_seconds"]
    if type(delay) not in {int, float} or not isfinite(delay) or not 0 <= delay <= 60:
        raise ValueError


def _validate_us(us: dict) -> None:
    twits, bsky, ape, news = (us[key] for key in ("stocktwits", "bluesky", "apewisdom", "finnhub_news"))
    _items(twits["symbols"], lambda value: SYMBOL.fullmatch(value))
    _pagination(twits)
    _mapping(bsky["feeds"], lambda value: _pattern(value, FEED_URI))
    _integer(bsky["limit"], maximum=100)
    _pagination(bsky)
    _pattern(ape["filter"], SLUG)
    _integer(ape["max_pages"], maximum=10)
    _items(news["symbols"], lambda value: SYMBOL.fullmatch(value))
    _pattern(news["category"], SLUG)
    _integer(news["lookback_days"], maximum=30)
    _mapping(us["us_news_rss"], _validate_public_url)


def _validate_public_url(value: str) -> None:
    if not _public_http_url(value):
        raise ValueError


def _validate_cn(cn: dict) -> None:
    wscn, sina, eastmoney = (cn["cn_flash"][key] for key in ("wscn_live", "sina_zhibo", "eastmoney_flash"))
    _items(wscn["channels"], lambda value: SLUG.fullmatch(value))
    _integer(wscn["limit"], maximum=100)
    _integer(sina["zhibo_id"], maximum=999999)
    _integer(sina["max_pages"], maximum=10)
    _integer(sina["page_size"], maximum=100)
    _items(eastmoney["fast_columns"], lambda value: type(value) is int and 1 <= value <= 999)
    _integer(eastmoney["page_size"], maximum=100)


def _douyin_keyword(value: str) -> None:
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 64 or not value.isprintable():
        raise ValueError


def _validate_douyin(config: dict) -> None:
    if not isinstance(config, dict) or config.keys() != {
        "queries", "count", "publish_time", "sort_type", "max_pages",
        "comment_videos_per_query", "comment_page_size", "delay_seconds",
    }:
        raise ValueError
    _mapping(config["queries"], _douyin_keyword)
    _integer(config["count"], maximum=50)
    _integer(config["sort_type"], minimum=0, maximum=2)
    _integer(config["comment_videos_per_query"], minimum=0, maximum=10)
    _integer(config["comment_page_size"], minimum=0, maximum=50)
    publish_time = config["publish_time"]
    if type(publish_time) is not int or publish_time not in {0, 1, 7, 180}:
        raise ValueError
    _pagination(config, max_pages=5)


def load_feed_registry(path: Path = REGISTRY_PATH) -> dict:
    try:
        registry = json.loads(path.read_bytes())
        if set(registry) != {market.value for market in Market}:
            raise ValueError
        _validate_us(registry["US"])
        _validate_cn(registry["CN"])
        for market in registry.values():
            _mapping(market["rsshub_default_paths"], lambda paths: _items(paths, _validate_rsshub_route))
            if "douyin" in market:
                _validate_douyin(market["douyin"])
    except (AttributeError, KeyError, OSError, OverflowError, TypeError, ValueError) as error:
        raise ValueError("Invalid feed registry configuration") from error
    return registry


def rss_routes(
    market: Market, defaults: dict[str, list[str]], env: Mapping[str, str],
) -> tuple[tuple[str, str, str], ...]:
    """Return source, URL, and optional cookie, preserving explicit legacy overrides."""
    base = env.get("EMOTION_INDEX_RSSHUB_BASE_URL", "").strip().rstrip("/")
    if base and (not _public_http_url(base) or urlsplit(base).query):
        raise ValueError("Invalid EMOTION_INDEX_RSSHUB_BASE_URL")
    legacy_sources = LEGACY_RSS_SOURCES + (("sina", "jisilu", "taoguba") if market is Market.CN else ())
    routes = []
    for source in dict.fromkeys((*legacy_sources, *defaults)):
        prefix = f"EMOTION_INDEX_RSS_{market.value}_{source.upper()}"
        explicit = tuple(dict.fromkeys(
            value.strip() for value in re.split(r"[,\n]", env.get(f"{prefix}_URL", "")) if value.strip()
        ))
        urls = explicit or tuple(base + path for path in defaults.get(source, ()) if base)
        if not urls and source in legacy_sources:
            urls = ("",)
        cookie = env.get(f"{prefix}_COOKIE", "") if explicit else ""
        routes.extend((source if i == 1 else f"{source}:{i}", url, cookie) for i, url in enumerate(urls, 1))
    return tuple(routes)
