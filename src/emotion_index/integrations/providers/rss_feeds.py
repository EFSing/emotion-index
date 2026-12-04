"""Market-scoped standard RSS/Atom and self-hosted RSSHub routes."""

from typing import Mapping
from xml.etree import ElementTree

from emotion_index.domain.market import Market
from emotion_index.integrations.providers.feed_registry import load_feed_registry, rss_routes
from emotion_index.integrations.providers.http import HTTP_TIMEOUT, Feed


def _validate(body: bytes) -> str | None:
    # Standard feeds do not need a DTD or entity declarations.
    if b"\x00" in body or b"<!DOCTYPE" in body.upper():
        return "INVALID_FEED"
    try:
        root = ElementTree.fromstring(body)
    except (ElementTree.ParseError, LookupError):
        return "INVALID_FEED"
    if root.tag == "rss" and root.find("channel") is not None:
        return None
    if root.tag in {"{http://www.w3.org/2005/Atom}feed", "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}RDF"}:
        return None
    return "INVALID_FEED"


def feeds(market: Market, env: Mapping[str, str], config: dict | None = None) -> tuple[Feed, ...]:
    if config is None:
        config = load_feed_registry()[market.value]
    result = [Feed("us_news", name, url, _validate) for name, url in config.get("us_news_rss", {}).items()]
    for source, url, cookie in rss_routes(market, config["rsshub_default_paths"], env):
        name = source.partition(":")[0]
        if name in {"xueqiu", "xueqiu_user"}:
            platform = "xueqiu"
        elif market is Market.CN and name in {"cls", "jisilu", "taoguba"}:
            platform = name
        else:
            platform = "chinese_news"
        headers = (("Cookie", cookie),) if cookie else ()
        timeout = 30.0 if platform == "taoguba" else HTTP_TIMEOUT
        result.append(Feed(platform, source, url, _validate, headers, xueqiu=platform == "xueqiu", timeout=timeout))
    return tuple(result)
