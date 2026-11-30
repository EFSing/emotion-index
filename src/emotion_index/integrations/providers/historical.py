"""Bounded requests to public historical market and discussion sources."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Iterator, Mapping
from urllib.parse import quote

from emotion_index.domain.market import Market
from emotion_index.integrations.providers import bluesky, cn_anchor, finnhub_news, us_anchor
from emotion_index.integrations.providers.http import Feed, PaginatedFeed, json_list, with_query

GDELT_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
HN_URL = "https://hn.algolia.com/api/v1/search_by_date"
GDELT_QUERY = {
    Market.US: '("stock market" OR "Wall Street" OR Nasdaq OR "S&P 500")',
    Market.CN: '("China stock market" OR "Shanghai Composite" OR "CSI 300" OR "Chinese stocks")',
}
HN_QUERIES = {
    Market.US: ("stock market", "Wall Street"),
    Market.CN: ("China stock market", "Chinese equities"),
}


@dataclass(frozen=True)
class HistoricalRequest:
    feed: Feed
    start: date
    end: date


def _ranges(start: date, end: date, length: int) -> Iterator[tuple[date, date]]:
    while start <= end:
        stop = min(end, start + timedelta(days=length - 1))
        yield start, stop
        start = stop + timedelta(days=1)


def _unix(day: date) -> int:
    return int(datetime.combine(day, time.min, timezone.utc).timestamp())


def _hn_next(url: str, body: bytes) -> str | None:
    page = json.loads(body)
    index, total = page.get("page"), page.get("nbPages")
    if type(index) is int and type(total) is int and page["hits"] and 0 <= index < total - 1:
        return with_query(url, page=index + 1)
    return None


def requests(
    market: Market, start: date, end: date, now: datetime, us_config: dict, env: Mapping[str, str], *,
    include_bluesky: bool,
) -> Iterator[HistoricalRequest]:
    today = now.date()
    if market is Market.US:
        for symbol in us_anchor.SYMBOLS:
            url = "https://query1.finance.yahoo.com/v8/finance/chart/" + quote(symbol, safe="")
            feed = Feed("yahoo", symbol, with_query(url, period1=_unix(start), period2=_unix(end + timedelta(days=1)),
                                                   interval="1d"), us_anchor._yahoo)
            yield HistoricalRequest(feed, start, end)
        yield HistoricalRequest(Feed("cboe", "^VIX", us_anchor.CBOE_VIX_URL, us_anchor._cboe), start, end)
    else:
        for first, last in _ranges(start, end, 320):
            for feed in cn_anchor.feeds():
                symbol = feed.source.partition(":")[2]
                url = with_query(feed.url, param=f"{symbol},day,{first},{last},320,qfq")
                yield HistoricalRequest(Feed("tencent", symbol, url, feed.validate), first, last)

    # The planned GDELT coverage is the most recent three months. Split searches to reduce
    # ArticleList truncation and keep the timeline resolution consistent.
    for first, last in _ranges(max(start, today - timedelta(days=89)), end, 7):
        first_at = datetime.combine(first, time.min, timezone.utc)
        last_at = min(now, datetime.combine(last, time.max, timezone.utc))
        if last_at - first_at < timedelta(minutes=15):
            continue
        params = {
            "query": GDELT_QUERY[market], "format": "json", "startdatetime": first_at.strftime("%Y%m%d%H%M%S"),
            "enddatetime": last_at.strftime("%Y%m%d%H%M%S"),
        }
        article_url = with_query(GDELT_URL, **params, mode="artlist", maxrecords=250, sort="DateDesc")
        tone_url = with_query(GDELT_URL, **params, mode="timelinetone")
        yield HistoricalRequest(Feed("gdelt", "artlist", article_url, json_list("articles")), first, last)
        yield HistoricalRequest(Feed("gdelt", "timelinetone", tone_url, json_list("timeline")), first, last)

    news_start = max(start, today - timedelta(days=364))
    if market is Market.US and news_start <= end:
        token = env.get("EMOTION_INDEX_FINNHUB_TOKEN", "").strip()
        if not token:
            yield HistoricalRequest(Feed("finnhub", "company-news", "", json_list()), news_start, end)
        else:
            for first, last in _ranges(news_start, end, 14):
                for symbol in us_config["finnhub_news"]["symbols"]:
                    url = with_query(f"{finnhub_news.BASE_URL}/company-news", symbol=symbol,
                                     **{"from": first.isoformat(), "to": last.isoformat()})
                    feed = Feed("finnhub", f"finnhub_news:{symbol}", url, json_list(), (("X-Finnhub-Token", token),))
                    yield HistoricalRequest(feed, first, last)

    for first, last in _ranges(start, end, 31):
        filters = f"created_at_i>={_unix(first)},created_at_i<{_unix(last + timedelta(days=1))}"
        for query in HN_QUERIES[market]:
            url = with_query(HN_URL, query=query, numericFilters=filters, tags="story", hitsPerPage=100)
            feed = PaginatedFeed("hn_algolia", query, url, json_list("hits"), max_pages=3, next_url=_hn_next,
                                 delay_seconds=0.3)
            yield HistoricalRequest(feed, first, last)

    if include_bluesky and market is Market.US:
        for feed in bluesky.feeds(us_config["bluesky"]):
            yield HistoricalRequest(feed, start, end)
