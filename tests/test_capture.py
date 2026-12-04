import base64
import hashlib
import io
import json
import subprocess
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

from emotion_index.app.cli import main
from emotion_index.domain.market import Market
from emotion_index.domain.models import ObservationWindow, parse_utc_timestamp
from emotion_index.integrations.capture import (
    capture_market, iter_platform_snapshot_paths, load_available_responses, load_capture_receipts, market_local_date,
)
from emotion_index.integrations.frozen_posts import load_apewisdom_heat, load_market_config
from emotion_index.integrations.providers.bluesky import feeds as bluesky_feeds
from emotion_index.integrations.providers.cn_flash import EASTMONEY_URL, SINA_URL, WSCN_URL
from emotion_index.integrations.providers.douyin import DOUYIN_AUTH_REQUIRED, feeds as douyin_feeds
from emotion_index.integrations.providers.feed_registry import load_feed_registry
from emotion_index.integrations.providers.http import HTTP_TIMEOUT, MAX_BODY_BYTES, Feed, PaginatedFeed
from emotion_index.integrations.providers.rss_feeds import feeds as rss_feeds
from emotion_index.integrations.providers.stocktwits import feeds as stocktwits_feeds
from emotion_index.integrations.providers.us_anchor import CBOE_VIX_URL
from emotion_index.integrations.providers.xhs_inbox import parse_posts
from emotion_index.integrations.storage import atomic_publish_bytes
from emotion_index.sources.filter import filter_point_in_time_posts

NOW = datetime(2026, 11, 27, 22, 30, tzinfo=timezone.utc)
DAY = NOW.date().isoformat()
RSS = b'<?xml version="1.0"?><rss version="2.0"><channel><title>Markets</title></channel></rss>\r\n'
ATOM = b'<feed xmlns="http://www.w3.org/2005/Atom"><title>Markets</title></feed>'
APES = b'{  "pages": 1, "results": [{"rank":1,"ticker":"SPY","mentions":9,"upvotes":2}] }\r\n'
STOCKTWITS = b'{"messages":[{"id":1,"entities":{"sentiment":{"basic":"Bullish"}}}]}'
US_FEEDS = load_feed_registry()["US"]
DOUYIN_ENV = {"EMOTION_INDEX_DOUYIN_ENABLED": " 1 ", "EMOTION_INDEX_DOUYIN_BIN": "fixture-douyin"}


def douyin_process(payload, stderr=b"", *, returncode=0):
    return subprocess.CompletedProcess([], returncode, json.dumps(payload, ensure_ascii=False).encode("utf-8"), stderr)


def response(body, status=200):
    stream = io.BytesIO(body)
    stream.code = status
    return stream


def public_api_stub(request, timeout):
    url = urlsplit(request.full_url)
    if url.netloc == "apewisdom.io" and url.path == "/api/v1.0/filter/all-stocks/page/1":
        return response(APES)
    if url.netloc == "public.api.bsky.app" and url.path.endswith("getFeed"):
        params = parse_qs(url.query)
        if params["feed"][0] not in US_FEEDS["bluesky"]["feeds"].values() or params["limit"] != ["100"]:
            raise AssertionError("Bluesky capture must use the bounded public market feeds")
        return response(b'{"feed":[]}')
    if url.netloc == "api.stocktwits.com" and url.path.startswith("/api/2/streams/symbol/"):
        return response(STOCKTWITS)
    if url.netloc == "cnn-fixture.invalid":
        return response(json.dumps({"fear_and_greed": {"score": 52.0, "timestamp": NOW.isoformat()}}).encode())
    if request.full_url == CBOE_VIX_URL:
        return response(b"DATE,OPEN,HIGH,LOW,CLOSE\n11/27/2026,16,18,15,17\n")
    if url.netloc == "query1.finance.yahoo.com":
        if parse_qs(url.query) != {"range": ["3mo"], "interval": ["1d"]}:
            raise AssertionError("Yahoo histories must include the prior trading sessions")
        return response(b'{"chart":{"result":[{"timestamp":[1],"indicators":{"quote":[{"close":[10]}]}}],"error":null}}')
    if url.netloc == "finnhub.io":
        if request.get_header("X-finnhub-token") != "synthetic-finnhub-token":
            raise AssertionError("Finnhub credential was not sent")
        if url.path == "/api/v1/news-sentiment":
            return response(b'{"sentiment":{"bullishPercent":0.55}}')
        if url.path in {"/api/v1/news", "/api/v1/company-news"}:
            return response(b"[]")
    if request.full_url in US_FEEDS["us_news_rss"].values():
        return response(RSS)
    if request.full_url.startswith(WSCN_URL + "?"):
        return response(b'{"data":{"items":[]}}')
    if request.full_url.startswith(SINA_URL + "?"):
        return response(b'{"result":{"data":{"feed":{"list":[]}}}}')
    if request.full_url.startswith(EASTMONEY_URL + "?"):
        return response(b'{"data":{"fastNewsList":[]}}')
    if url.netloc == "web.ifzq.gtimg.cn":
        symbol, period, _, _, count_, adjustment = parse_qs(url.query)["param"][0].split(",")
        if period != "day" or int(count_) <= 20 or adjustment != "qfq":
            raise AssertionError("Tencent histories require the adjustment mode and prior trading sessions")
        key = "qfqday" if symbol in {"sh510880", "sh563300"} else "day"
        body = {"code": 0, "data": {symbol: {key: [["2026-11-27", "1", "2", "2", "1", "100"]]}}}
        return response(json.dumps(body).encode())
    if url.netloc == "feeds.invalid":
        return response(ATOM if "jin10" in url.path else RSS)
    raise AssertionError(f"Unexpected network request: {url.netloc}{url.path}")


class CaptureTests(unittest.TestCase):
    def setUp(self):
        temporary_root = Path(".runtime/tmp")
        temporary_root.mkdir(parents=True, exist_ok=True)
        temp = TemporaryDirectory(dir=temporary_root)
        self.addCleanup(temp.cleanup)
        self.runtime = Path(temp.name)
        self.network = self.enterContext(patch(
            "emotion_index.integrations.providers.http.urlopen", side_effect=public_api_stub,
        ))
        self.enterContext(patch("socket.create_connection", side_effect=AssertionError("Live network is forbidden")))

    def capture(self, market=Market.US, env=None, clock=None, **options):
        receipt = capture_market(market, self.runtime, env=env or {}, clock=clock or (lambda: NOW), **options)
        return json.loads(receipt.read_bytes())

    def snapshot_path(self, market, platform):
        return self.runtime / "data" / "raw" / market.value / platform / f"{DAY}.json"

    def snapshot(self, market, platform):
        return json.loads(self.snapshot_path(market, platform).read_bytes())

    def platforms(self, receipt):
        return {item["platform"]: item for item in receipt["platforms"]}

    def inbox(self, filename, market, posts):
        path = self.runtime / "inbox" / "xhs" / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        body = json.dumps({"market": market, "posts": posts}, ensure_ascii=False).encode()
        path.write_bytes(body)
        return body

    def test_us_capture_freezes_exact_bytes_and_routes_all_providers(self):
        env = {f"EMOTION_INDEX_RSS_US_{name.upper()}_URL": f"https://feeds.invalid/us/{name}"
               for name in ("xueqiu", "xueqiu_user", "cls", "wallstreetcn", "jin10")}
        env["EMOTION_INDEX_FINNHUB_TOKEN"] = "synthetic-finnhub-token"
        env["EMOTION_INDEX_CNN_FEAR_GREED_URL"] = "https://cnn-fixture.invalid/fear-and-greed"
        ticks = count()
        clock = lambda: NOW.astimezone(timezone(timedelta(hours=8))) + timedelta(seconds=next(ticks))
        receipt = self.capture(env=env, clock=clock)
        platforms = self.platforms(receipt)
        self.assertEqual(set(platforms), {
            "apewisdom", "bluesky", "stocktwits", "xueqiu", "chinese_news", "us_news", "us_anchor", "xhs", "douyin",
        })
        self.assertTrue(all(item["status"] == "CAPTURED" for name, item in platforms.items()
                            if name not in {"xhs", "us_anchor", "douyin"}))
        self.assertEqual([item["source"] for item in platforms["bluesky"]["responses"]],
                         [f"feed:{name}" for name in US_FEEDS["bluesky"]["feeds"]])
        self.assertEqual(len(platforms["stocktwits"]["responses"]), 30)
        self.assertEqual(len(platforms["us_news"]["responses"]), 19)
        self.assertEqual(len(platforms["us_anchor"]["responses"]), 9)
        self.assertEqual(platforms["us_anchor"]["responses"][-1]["reason"], "SOURCE_NOT_CONFIGURED")
        finnhub = [urlsplit(call.args[0].full_url) for call in self.network.call_args_list
                   if urlsplit(call.args[0].full_url).hostname == "finnhub.io"]
        self.assertEqual([parse_qs(url.query) for url in finnhub if url.path == "/api/v1/news"],
                         [{"category": ["general"]}])
        self.assertCountEqual([parse_qs(url.query) for url in finnhub if url.path == "/api/v1/company-news"], [
            {"symbol": [symbol], "from": ["2026-11-25"], "to": [DAY]}
            for symbol in ("NVDA", "MSFT", "JPM", "XOM", "PG", "NEE", "TSLA", "MU", "AVGO", "AMD")
        ])
        self.assertEqual(len(finnhub), 11)
        self.assertNotIn("synthetic-finnhub-token", str(self.snapshot(Market.US, "us_news")))

        snapshot = self.snapshot(Market.US, "apewisdom")
        captured = (NOW + timedelta(seconds=1)).isoformat()
        entry, = snapshot["responses"]
        self.assertEqual(snapshot["capture_date"], DAY)
        self.assertEqual(snapshot["available_at"], captured)
        self.assertEqual(entry["available_at"], captured)
        self.assertEqual(entry["fetched_at"], captured)
        self.assertEqual(base64.b64decode(entry["payload_base64"]), APES)
        self.assertEqual(entry["sha256"], hashlib.sha256(APES).hexdigest())
        self.assertNotIn("payload_base64", platforms["apewisdom"]["responses"][0])
        news = self.snapshot(Market.US, "chinese_news")["responses"]
        self.assertEqual({item["source"]: base64.b64decode(item["payload_base64"]) for item in news},
                         {"wallstreetcn": RSS, "jin10": ATOM, "cls": RSS})
        stocktwits = self.snapshot(Market.US, "stocktwits")["responses"][0]
        self.assertEqual(base64.b64decode(stocktwits["payload_base64"]), STOCKTWITS)

        path = self.snapshot_path(Market.US, "stocktwits")
        first = parse_utc_timestamp(stocktwits["available_at"], "available_at")
        self.assertEqual(load_available_responses(path, first - timedelta(microseconds=1)), ())
        only_first, = load_available_responses(path, first)
        self.assertEqual(only_first.source, "SPY")
        self.assertEqual(only_first.body, STOCKTWITS)
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            load_available_responses(path, first.replace(tzinfo=None))

    def test_cn_capture_has_all_routes_and_no_us_requests(self):
        names = ("xueqiu", "xueqiu_user", "cls", "wallstreetcn", "jin10", "sina", "jisilu", "taoguba")
        env = {f"EMOTION_INDEX_RSS_CN_{name.upper()}_URL": f"https://feeds.invalid/cn/{name}" for name in names}
        env["EMOTION_INDEX_RSS_US_CLS_URL"] = "https://feeds.invalid/us/cls"
        platforms = self.platforms(self.capture(Market.CN, env=env))
        self.assertEqual(set(platforms), {
            "xueqiu", "cls", "chinese_news", "jisilu", "taoguba", "cn_anchor", "xhs", "douyin",
        })
        self.assertEqual({row["source"] for row in platforms["cn_anchor"]["responses"]}, {
            "tencent:sh000001", "tencent:sh000300", "tencent:sz399006", "tencent:sh000688",
            "tencent:sh512800", "tencent:sh510880", "tencent:sh563300",
        })
        self.assertEqual(platforms["cn_anchor"]["status"], "CAPTURED")
        rss_calls = [call.args[0].full_url for call in self.network.call_args_list if "feeds.invalid" in call.args[0].full_url]
        self.assertCountEqual(rss_calls, [f"https://feeds.invalid/cn/{name}" for name in names])
        self.assertFalse((self.runtime / "data" / "raw" / "US").exists())
        self.assertEqual(platforms["xhs"]["responses"][0]["reason"], "XHS_NOT_PROVIDED")
        self.assertFalse(self.snapshot_path(Market.CN, "xhs").exists())

    def test_second_stocktwits_page_rate_limit_preserves_first_page(self):
        first_page = b'{"cursor":{"more":true,"max":101},"messages":[{"id":101}]}'

        def first_then_limited(request, timeout):
            url = urlsplit(request.full_url)
            if url.path.endswith("/SPY.json"):
                return response(b'{"error":"limited"}', 429) if url.query else response(first_page)
            return public_api_stub(request, timeout)

        self.network.side_effect = first_then_limited
        sleeper = Mock()
        inputs = tuple(replace(feed, sleeper=sleeper) for feed in stocktwits_feeds(US_FEEDS["stocktwits"]))
        with patch("emotion_index.integrations.capture.stocktwits_feeds", return_value=inputs):
            receipt = self.platforms(self.capture(append=True, scope="social"))["stocktwits"]
        sleeper.assert_called_once_with(0.3)
        self.assertEqual(receipt["status"], "PARTIAL")
        self.assertEqual([(row["source"], row["reason"]) for row in receipt["responses"][:2]],
                         [("SPY", None), ("SPY", "RATE_LIMITED")])
        urls = [call.args[0].full_url for call in self.network.call_args_list if "/SPY.json" in call.args[0].full_url]
        self.assertEqual([urlsplit(url).query for url in urls], ["", "max=101"])
        target = self.runtime / "data" / "raw" / "US" / receipt["snapshot"]
        verified = load_available_responses(target, NOW)
        self.assertEqual([row.body for row in verified if row.source == "SPY"], [first_page])
        self.assertEqual(len(verified), 30)

    def test_bluesky_pages_are_throttled_bounded_and_stop_at_empty_page(self):
        feed = bluesky_feeds(US_FEEDS["bluesky"])[0]
        full = lambda cursor: response(json.dumps({"feed": [{}], "cursor": cursor}).encode())
        for third_page, count in ((full("still-more"), 3), (None, 2)):
            with self.subTest(count=count):
                self.network.reset_mock()
                self.network.side_effect = [
                    full("a+&="),
                    full("next") if third_page is not None else response(b'{"feed":[],"cursor":"ignored"}'),
                    third_page,
                ]
                sleeper = Mock()
                pages = replace(feed, sleeper=sleeper).collect_responses(lambda: NOW)
                self.assertEqual(len(pages), count)
                self.assertEqual([call.args for call in sleeper.call_args_list], [(0.2,)] * (count - 1))
                queries = [parse_qs(urlsplit(call.args[0].full_url).query)
                           for call in self.network.call_args_list]
                self.assertEqual([query.get("cursor") for query in queries], [None, ["a+&="], ["next"]][:count])
                self.assertTrue(all(query["limit"] == ["100"] for query in queries))

    def test_apewisdom_collects_three_pages_in_one_ranked_heat_signal(self):
        def ape_pages(request, timeout):
            url = urlsplit(request.full_url)
            if url.hostname != "apewisdom.io":
                return public_api_stub(request, timeout)
            page = int(url.path.rsplit("/", 1)[1])
            start = 1 + (page - 1) * 100
            rows = [
                {"ticker": "SMH" if rank == 1 else f"T{rank}", "rank": rank, "mentions": 10,
                 "upvotes": 2, "mentions_24h_ago": 8}
                for rank in range(start, start + 100)
            ]
            return response(json.dumps({"pages": 7, "current_page": page, "results": rows}).encode())

        self.network.side_effect = ape_pages
        self.capture(append=True, scope="social")
        raw = self.runtime / "data" / "raw" / "US"
        _, sectors = load_market_config(Market.US)
        self.assertEqual(load_apewisdom_heat(raw, (NOW.date(),), NOW - timedelta(seconds=1), sectors)["ticker_count"], 0)
        heat = load_apewisdom_heat(raw, (NOW.date(),), NOW, sectors)
        self.assertEqual(heat["ticker_count"], 300)
        self.assertEqual(heat["tickers"][0]["sector"], "TECH_GROWTH")
        self.assertEqual(heat["tickers"][0]["mentions_change_24h"], 2)
        self.assertEqual(heat["tickers"][-1]["rank"], 300)
        self.assertEqual(heat["tickers"][-1]["available_at"], NOW.isoformat())
        urls = [urlsplit(call.args[0].full_url).path for call in self.network.call_args_list
                if urlsplit(call.args[0].full_url).hostname == "apewisdom.io"]
        self.assertEqual(urls, [f"/api/v1.0/filter/all-stocks/page/{i}" for i in range(1, 4)])

    def test_sina_pagination_and_public_flash_query_parameters(self):
        def flash(request, timeout):
            if request.full_url.startswith(SINA_URL + "?"):
                return response(b'{"result":{"data":{"feed":{"list":[{}]}}}}')
            return public_api_stub(request, timeout)

        self.network.side_effect = flash
        self.capture(Market.CN, scope="social")
        urls = [urlsplit(call.args[0].full_url) for call in self.network.call_args_list]
        self.assertEqual([parse_qs(url.query) for url in urls if url.hostname == urlsplit(SINA_URL).hostname], [
            {"zhibo_id": ["152"], "page": [page], "page_size": ["50"]} for page in ("1", "2")
        ])
        self.assertEqual([parse_qs(url.query) for url in urls if url.hostname == urlsplit(WSCN_URL).hostname], [
            {"channel": [channel], "client": ["pc"], "limit": ["50"]}
            for channel in ("a-stock-channel", "global-channel")
        ])
        eastmoney = [parse_qs(url.query) for url in urls if url.hostname == urlsplit(EASTMONEY_URL).hostname]
        self.assertEqual([(query["fastColumn"], query["pageSize"]) for query in eastmoney],
                         [(["102"], ["50"]), (["103"], ["50"])])

    def test_rsshub_defaults_expand_for_both_markets(self):
        base = "https://rsshub.invalid/prefix"
        env = {"EMOTION_INDEX_RSSHUB_BASE_URL": base + "/"}
        cn_xueqiu = ["/xueqiu/hots", "/xueqiu/today?limit=20"] + [
            f"/xueqiu/stock_info/{code}/discuss" for code in
            ("SH000001", "SZ399006", "SH588000", "SH512880", "SH510880", "SH563300",
             "SZ300308", "SZ300502", "SH603986", "SZ301308", "SH688256", "SH688981",
             "SZ300059", "SH601899", "SH600900", "SH601088", "SZ300033")
        ]
        us_xueqiu = [
            f"/xueqiu/stock_info/{code}/discuss"
            for code in ("SPY", "QQQ", "NVDA", "XLF", "XLU", "IWM", "TSLA", "MU", "AMD", "AVGO", "PLTR", "MSTR")
        ]
        for market, xueqiu, other in (
            (Market.US, us_xueqiu, {
                "/wallstreetcn/live/global", "/wallstreetcn/live/us-stock", "/cls/telegraph", "/jin10",
            }),
            (Market.CN, cn_xueqiu, {
                "/cls/telegraph", "/cls/depth/1000", "/cls/hot", "/wallstreetcn/news/a-stock", "/wallstreetcn/hot",
                "/jin10", "/sina/news/roll", "/gelonghui/live", "/taoguba/zongban?limit=20",
                "/taoguba/jinghua?limit=15", "/jisilu/explore",
            }),
        ):
            with self.subTest(market=market):
                feeds = rss_feeds(market, env)
                paths = [feed.url.removeprefix(base) for feed in feeds if feed.url.startswith(base)]
                self.assertCountEqual(paths, [*xueqiu, *other])
                self.assertEqual([feed.url for feed in feeds if feed.platform == "xueqiu" and feed.url],
                                 [base + path for path in xueqiu])
                self.assertTrue(all(feed.timeout == (30.0 if feed.platform == "taoguba" else HTTP_TIMEOUT)
                                    for feed in feeds))
        self.assertEqual({feed.url for feed in rss_feeds(Market.US, env) if feed.platform == "us_news"},
                         set(US_FEEDS["us_news_rss"].values()))

    def test_rsshub_legacy_overrides_replace_the_matching_defaults(self):
        base = "https://rsshub.invalid/prefix"
        env = {
            "EMOTION_INDEX_RSSHUB_BASE_URL": base + "/",
            "EMOTION_INDEX_RSS_CN_CLS_URL": " https://feeds.invalid/1,\r\nhttps://feeds.invalid/2 ",
            "EMOTION_INDEX_RSS_CN_CLS_COOKIE": "session=synthetic-cookie",
            "EMOTION_INDEX_RSS_CN_XUEQIU_URL": "https://feeds.invalid/custom/xueqiu",
            "EMOTION_INDEX_RSS_CN_TAOGUBA_URL": "https://feeds.invalid/custom/taoguba",
            "EMOTION_INDEX_RSS_CN_TAOGUBA_COOKIE": "session=synthetic-taoguba-cookie",
        }
        cn = rss_feeds(Market.CN, env)
        self.assertEqual([(feed.source, feed.url) for feed in cn if feed.platform == "cls"],
                         [("cls", "https://feeds.invalid/1"), ("cls:2", "https://feeds.invalid/2")])
        self.assertTrue(all(feed.headers == (("Cookie", "session=synthetic-cookie"),)
                            for feed in cn if feed.platform == "cls"))
        for platform in ("xueqiu", "taoguba"):
            self.assertEqual([feed.url for feed in cn if feed.platform == platform and feed.url],
                             [f"https://feeds.invalid/custom/{platform}"])
        taoguba, = (feed for feed in cn if feed.platform == "taoguba")
        self.assertEqual(taoguba.headers, (("Cookie", "session=synthetic-taoguba-cookie"),))
        self.assertEqual(taoguba.timeout, 30.0)

    def test_xueqiu_stock_info_503_keeps_successful_rsshub_routes(self):
        def feed_api(request, timeout):
            url = urlsplit(request.full_url)
            if url.path == "/xueqiu/stock_info/SH588000/discuss":
                raise HTTPError(request.full_url, 503, "unavailable", {}, io.BytesIO(b"Upstream unavailable"))
            return public_api_stub(request, timeout)

        self.network.side_effect = feed_api
        platforms = self.platforms(self.capture(Market.CN, scope="social", env={
            "EMOTION_INDEX_RSSHUB_BASE_URL": "https://feeds.invalid",
        }))
        self.assertEqual(platforms["xueqiu"]["status"], "PARTIAL")
        failed, = (row for row in platforms["xueqiu"]["responses"] if row["http_status"] == 503)
        self.assertEqual((failed["source"], failed["reason"]), ("xueqiu:5", "HTTP_503"))
        successful = load_available_responses(self.snapshot_path(Market.CN, "xueqiu"), NOW)
        self.assertEqual([row.source for row in successful], [
            "xueqiu", *(f"xueqiu:{i}" for i in range(2, 20) if i != 5),
        ])
        raw = self.snapshot_path(Market.CN, "xueqiu").parent.parent
        receipt, = load_capture_receipts(raw, Market.CN, market_local_date(Market.CN, NOW))
        self.assertTrue(receipt.checked_xueqiu)
        self.assertEqual(receipt.flags, ())

        self.assertEqual(platforms["taoguba"]["status"], "CAPTURED")
        rsshub_calls = {call.args[0].full_url: call.kwargs["timeout"] for call in self.network.call_args_list
                        if urlsplit(call.args[0].full_url).hostname == "feeds.invalid"}
        self.assertEqual({url: timeout for url, timeout in rsshub_calls.items() if "/taoguba/" in url}, {
            "https://feeds.invalid/taoguba/zongban?limit=20": 30.0,
            "https://feeds.invalid/taoguba/jinghua?limit=15": 30.0,
        })
        self.assertEqual(rsshub_calls["https://feeds.invalid/jisilu/explore"], HTTP_TIMEOUT)

    def test_unconfigured_taoguba_appears_in_cn_capture_receipt(self):
        taoguba = self.platforms(self.capture(Market.CN, scope="social"))["taoguba"]
        self.assertEqual(taoguba["status"], "UNAVAILABLE")
        row, = taoguba["responses"]
        self.assertEqual((row["source"], row["reason"]), ("taoguba", "SOURCE_NOT_CONFIGURED"))

    def test_douyin_is_opt_in_and_uses_market_specific_queries(self):
        empty = douyin_process({"ok": True, "data": {"err_no": 0, "data": {"video_list": None}}})
        with patch("emotion_index.integrations.providers.douyin.subprocess.run", return_value=empty) as runner:
            for market in Market:
                with self.subTest(market=market):
                    receipt = self.platforms(self.capture(market, scope="social"))["douyin"]
                    self.assertEqual(receipt["status"], "UNAVAILABLE")
                    row, = receipt["responses"]
                    self.assertEqual((row["source"], row["reason"]), ("douyin", "SOURCE_NOT_CONFIGURED"))
                    runner.assert_not_called()
                    anchors = self.platforms(self.capture(market, scope="anchors"))
                    self.assertNotIn("douyin", anchors)
                    runner.assert_not_called()

                    captured = self.platforms(self.capture(market, DOUYIN_ENV, scope="social"))["douyin"]
                    queries = load_feed_registry()[market.value]["douyin"]["queries"]
                    self.assertEqual(captured["status"], "CAPTURED")
                    self.assertEqual([item["source"] for item in captured["responses"]],
                                     [f"video:{name}" for name in queries])
                    self.assertEqual([call.args[0][4] for call in runner.call_args_list], list(queries.values()))
                    runner.reset_mock()
                    path = self.snapshot_path(market, "douyin")
                    before = path.read_bytes()
                    disabled = self.platforms(self.capture(market, scope="social"))["douyin"]
                    self.assertEqual(disabled["responses"][0]["reason"], "SOURCE_NOT_CONFIGURED")
                    self.assertEqual(path.read_bytes(), before)
                    runner.assert_not_called()

    def test_douyin_search_freezes_stdout_paginates_and_sanitizes_top_comments(self):
        registry = load_feed_registry()
        registry["US"]["douyin"].update(queries={"growth": "美股 光模块"}, max_pages=4)
        first_id, second_id, low_id = ("7715348833504382217", "7715348833504382218", "7715348833504382219")

        def video(video_id, likes):
            return {"item_id": video_id, "statistics": {"digg_count": likes}}

        def page(cursor, search_id, videos):
            return douyin_process({
                "ok": True, "data": {"err_no": 0, "data": {
                    "cursor": cursor, "has_more": True, "search_id": search_id, "video_list": videos,
                }},
            }, b"Upgrade available on stderr")

        pages = (
            page(3, "first-search-id", [video(low_id, 1), video(second_id, 12), video("0", 999)]),
            page(6, "different-search-id", [video(first_id, 12), video(second_id, 9), video("1.0", 999)]),
            page(9, "unused-search-id", []),
        )
        result = {"err_no": 0, "data": {"comments": [{"cid": "7715350241360724771", "text": "看多"}]}}
        comments = douyin_process({
            "ok": True, "data": {"http_responses": [{"X-Request-Ip": "192.0.2.10"}], "result": result},
            "meta": {"schema_version": "1"},
        })
        failure = douyin_process({"ok": False, "data": {"err_no": 401, "err_msg": "fixture-secret"}})
        with (
            patch("emotion_index.integrations.capture.load_feed_registry", return_value=registry),
            patch("emotion_index.integrations.providers.douyin.sleep") as sleeper,
            patch("emotion_index.integrations.providers.douyin.subprocess.run",
                  side_effect=[*pages, comments, failure]) as runner,
        ):
            captured = self.platforms(self.capture(env={**DOUYIN_ENV, "EMOTION_INDEX_DOUYIN_TIMEOUT": "2.5"},
                                                   scope="social"))["douyin"]
        self.assertEqual(captured["status"], "PARTIAL")
        self.assertEqual([(row["source"], row["reason"]) for row in captured["responses"]], [
            ("video:growth", None), ("video:growth", None), ("video:growth", None),
            (f"comment:growth:{first_id}", None), (f"comment:growth:{second_id}", DOUYIN_AUTH_REQUIRED),
        ])
        search = ["fixture-douyin", "search", "video", "--keyword", "美股 光模块",
                  "--count", "15", "--publish-time", "1", "--sort-type", "0"]
        suffix = ["--output", "json"]
        self.assertEqual([call.args[0] for call in runner.call_args_list], [
            search + suffix,
            search + ["--cursor", "3", "--search-id", "first-search-id", *suffix],
            search + ["--cursor", "6", "--search-id", "first-search-id", *suffix],
            *[["fixture-douyin", "comment", "list", "--video-id", video_id,
               "--page-size", "10", "--page-token", "0", *suffix] for video_id in (first_id, second_id)],
        ])
        self.assertTrue(all(call.kwargs["timeout"] == 2.5 for call in runner.call_args_list))
        self.assertEqual([call.args for call in sleeper.call_args_list], [(0.5,)] * 4)
        path = self.snapshot_path(Market.US, "douyin")
        frozen = load_available_responses(path, NOW)
        self.assertEqual([row.body for row in frozen[:3]], [page.stdout for page in pages])
        self.assertEqual(json.loads(frozen[3].body), {"ok": True, "data": result, "meta": {"schema_version": "1"}})
        self.assertNotIn(b"fixture-secret", path.read_bytes())
        receipt, = load_capture_receipts(path.parent.parent, Market.US, NOW.date())
        self.assertTrue(receipt.checked_douyin)
        self.assertEqual(receipt.douyin_flags, (DOUYIN_AUTH_REQUIRED,))

    def test_douyin_failures_emit_only_safe_reasons(self):
        config = US_FEEDS["douyin"]
        for process, reason in (
            (subprocess.TimeoutExpired("fixture", 30), "DOUYIN_TIMEOUT"),
            (FileNotFoundError("fixture-secret"), "DOUYIN_CLI_NOT_FOUND"),
            (subprocess.CompletedProcess([], 1, b"invalid", b"credentials_missing fixture-secret"), DOUYIN_AUTH_REQUIRED),
            (douyin_process({"ok": False, "error": {"code": "AUTH_DEVICE_UNAVAILABLE"}}), DOUYIN_AUTH_REQUIRED),
            (douyin_process({"ok": False, "error": {"code": "AUTH_REFRESH_FAILED"}}), DOUYIN_AUTH_REQUIRED),
            (douyin_process({"ok": True, "data": {"err_no": 123, "err_msg": "登录失效"}}), DOUYIN_AUTH_REQUIRED),
            (douyin_process({"ok": False, "error": {"code": "SCOPE_DENIED"}}), "DOUYIN_SCOPE_DENIED"),
            (douyin_process({"ok": False, "data": {"err_no": 429}}), "RATE_LIMITED"),
            (douyin_process({"ok": True, "data": {"err_no": 23, "err_msg": "fixture-secret"}}), "DOUYIN_API_ERROR"),
            (douyin_process({"ok": True, "data": {"err_no": 0, "data": {"video_list": {}}}}), "DOUYIN_INVALID_RESPONSE"),
            (subprocess.CompletedProcess([], 0, b"\xff", b""), "DOUYIN_INVALID_RESPONSE"),
            (subprocess.CompletedProcess([], 1, b"", b"fixture-secret"), "DOUYIN_COMMAND_FAILED"),
            (subprocess.CompletedProcess([], 0, b"x" * (MAX_BODY_BYTES + 1), b""), "RESPONSE_TOO_LARGE"),
        ):
            with self.subTest(reason=reason), patch("emotion_index.integrations.providers.douyin.subprocess.run") as runner:
                if isinstance(process, Exception):
                    runner.side_effect = process
                else:
                    runner.return_value = process
                row, = douyin_feeds(config, DOUYIN_ENV)[0].collect_responses(lambda: NOW)
                self.assertEqual((row.reason, row.body), (reason, None))
                runner.assert_called_once()

        with (
            patch("emotion_index.integrations.providers.douyin.shutil.which", return_value=None),
            patch("emotion_index.integrations.providers.douyin.Path.is_file", return_value=False),
            patch("emotion_index.integrations.providers.douyin.subprocess.run") as runner,
        ):
            row, = douyin_feeds(config, {"EMOTION_INDEX_DOUYIN_ENABLED": "1"})[0].collect_responses(lambda: NOW)
            self.assertEqual(row.reason, "DOUYIN_CLI_NOT_FOUND")
            runner.assert_not_called()

    def test_douyin_keeps_successful_page_if_next_page_fails_or_comments_disabled(self):
        good = douyin_process({"ok": True, "data": {"err_no": 0, "data": {
            "cursor": 3, "search_id": "search-id", "has_more": 1, "video_list": [{"item_id": "123"}],
        }}})
        limited = douyin_process({"ok": False, "error": {"message": "rate limit exceeded"}})
        for field in ("comment_videos_per_query", "comment_page_size"):
            config = {**US_FEEDS["douyin"], "max_pages": 3, "delay_seconds": 0, field: 0}
            with self.subTest(field=field), patch(
                "emotion_index.integrations.providers.douyin.subprocess.run", side_effect=[good, limited],
            ) as runner:
                rows = douyin_feeds(config, DOUYIN_ENV)[0].collect_responses(lambda: NOW)
                self.assertEqual([(row.body, row.reason) for row in rows], [(good.stdout, None), (None, "RATE_LIMITED")])
                self.assertEqual(runner.call_count, 2)

    def test_douyin_registry_requires_bounded_parameters_and_safe_queries(self):
        path = self.runtime / "feeds.json"
        registry = load_feed_registry()
        for market in Market:
            good = registry[market.value]["douyin"]
            for key, value in (
                ("queries", {}), ("queries", {"BAD-KEY": "x"}), ("queries", {"ok": " "}),
                ("queries", {"ok": "a" * 65}), ("queries", {"ok": "A股\n"}), ("queries", {"ok": "a\x00b"}),
                ("count", 0), ("count", 51), ("count", True), ("publish_time", 30), ("publish_time", 1.0),
                ("sort_type", 3), ("sort_type", -1), ("max_pages", 0), ("max_pages", 6),
                ("comment_videos_per_query", -1), ("comment_videos_per_query", 11),
                ("comment_page_size", -1), ("comment_page_size", 51), ("comment_page_size", False),
                ("delay_seconds", -0.1), ("delay_seconds", 60.1), ("delay_seconds", float("nan")),
                ("delay_seconds", float("inf")), ("delay_seconds", False),
            ):
                with self.subTest(market=market, key=key, value=value):
                    registry[market.value]["douyin"] = {**good, key: value}
                    path.write_text(json.dumps(registry), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "Invalid feed registry configuration"):
                        load_feed_registry(path)
            registry[market.value]["douyin"] = {
                **good, "queries": {"theme": " " + "光" * 64 + " "}, "count": 50, "publish_time": 180,
                "sort_type": 2, "max_pages": 5, "comment_videos_per_query": 10, "comment_page_size": 50,
                "delay_seconds": 60,
            }
            path.write_text(json.dumps(registry), encoding="utf-8")
            self.assertEqual(load_feed_registry(path), registry)
            del registry[market.value]["douyin"]
            path.write_text(json.dumps(registry), encoding="utf-8")
            self.assertEqual(load_feed_registry(path), registry)

    def test_http_timeout_must_be_finite_and_positive_for_all_feeds(self):
        feed = Feed("news", "feed", "https://feeds.invalid/feed", lambda body: None)
        paginated = PaginatedFeed("news", "feed", feed.url, feed.validate, max_pages=1,
                                  next_url=lambda url, body: None)
        for configured in (feed, paginated):
            self.assertEqual(configured.timeout, HTTP_TIMEOUT)
            for timeout in (0, -1, float("inf"), float("nan"), "10"):
                with self.subTest(feed=type(configured), timeout=timeout):
                    with self.assertRaisesRegex(ValueError, "timeout must be finite and positive"):
                        replace(configured, timeout=timeout)

    def test_rsshub_registry_accepts_only_canonical_bounded_limit_queries(self):
        path = self.runtime / "feeds.json"
        registry = load_feed_registry()
        for query in ("", "?limit=1", "?limit=20", "?limit=100"):
            with self.subTest(query=query):
                route = "/xueqiu/today" + query
                registry["CN"]["rsshub_default_paths"]["xueqiu"] = [route]
                path.write_text(json.dumps(registry), encoding="utf-8")
                self.assertEqual(load_feed_registry(path)["CN"]["rsshub_default_paths"]["xueqiu"], [route])
        for route in (
            "/feed?limit=0", "/feed?limit=101", "/feed?limit=-1", "/feed?limit=01", "/feed?limit=",
            "/feed?", "/feed?token=x", "/feed?foo=1", "/feed?limit=1&limit=20", "/feed?limit=1&token=x",
            "/feed?limit=%32%30", "/feed?limit=2２", "/feed?limit=2\n0", "/feed?limit=1#", "/feed#item",
            "//example.invalid/feed", "https://example.invalid/feed", "/feed/../other", "/feed with spaces",
        ):
            with self.subTest(route=route):
                registry["CN"]["rsshub_default_paths"]["xueqiu"] = [route]
                path.write_text(json.dumps(registry), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "Invalid feed registry configuration"):
                    load_feed_registry(path)

    def test_feed_registry_rejects_invalid_bounds_uris_and_credentials(self):
        path = self.runtime / "feeds.json"
        for section, key, value in (
            ("stocktwits", "max_pages", 0), ("bluesky", "limit", 101),
            ("bluesky", "feeds", {"sample": "https://example.invalid"}), ("bluesky", "delay_seconds", -0.1),
            ("us_news_rss", "sample", "https://example.invalid/feed?token=secret"),
        ):
            with self.subTest(section=section, key=key):
                registry = load_feed_registry()
                registry["US"][section][key] = value
                path.write_text(json.dumps(registry), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "Invalid feed registry configuration"):
                    load_feed_registry(path)

    def test_finnhub_anchor_requires_explicit_opt_in(self):
        self.capture(scope="anchors", env={
            "EMOTION_INDEX_FINNHUB_TOKEN": "synthetic-finnhub-token",
            "EMOTION_INDEX_FINNHUB_SENTIMENT_ENABLED": "1",
        })
        responses = self.snapshot(Market.US, "us_anchor")["responses"]
        finnhub = next(row for row in responses if row["source"] == "finnhub:SPY")
        self.assertIsNone(finnhub["reason"])
        self.assertNotIn("synthetic-finnhub-token", str(responses))

    def test_failures_remain_local_and_receipts_record_safe_reasons(self):
        def failures(request, timeout):
            url = urlsplit(request.full_url)
            if url.netloc == "apewisdom.io":
                raise HTTPError(request.full_url, 429, "rate limited", {}, io.BytesIO(b'{"error":"rate limit"}'))
            if url.netloc == "public.api.bsky.app":
                raise URLError(TimeoutError("socket timeout"))
            if url.path == "/cn/hots":
                self.assertEqual(request.get_header("Cookie"), "session=synthetic-cookie-secret")
                self.assertNotIn("Cookie", request.headers)
                body = b"RSSHub upstream error 400016: synthetic-cookie-secret"
                raise HTTPError(request.full_url, 500, "upstream unavailable", {}, io.BytesIO(body))
            if url.path == "/cn/jin10":
                return response(b"<html>temporary failure</html>")
            if url.path == "/api/2/streams/symbol/QQQ.json":
                return response(b"<html>not JSON</html>")
            return public_api_stub(request, timeout)

        self.network.side_effect = failures
        us = self.platforms(self.capture())
        self.assertEqual(us["apewisdom"]["status"], "UNAVAILABLE")
        self.assertEqual(us["apewisdom"]["responses"][0]["reason"], "RATE_LIMITED")
        self.assertEqual(us["apewisdom"]["responses"][0]["http_status"], 429)
        self.assertIsNone(us["apewisdom"]["snapshot"])
        self.assertFalse(self.snapshot_path(Market.US, "apewisdom").exists())
        self.assertEqual(us["bluesky"]["responses"][0]["reason"], "TIMEOUT")
        self.assertEqual(us["stocktwits"]["status"], "PARTIAL")
        self.assertEqual(us["stocktwits"]["responses"][1]["reason"], "INVALID_RESPONSE")
        self.assertEqual(len(load_available_responses(self.snapshot_path(Market.US, "stocktwits"), NOW)), 29)
        self.assertEqual(us["us_anchor"]["responses"][-1]["reason"], "SOURCE_NOT_CONFIGURED")
        self.assertEqual(us["us_anchor"]["responses"][0]["reason"], "SOURCE_NOT_CONFIGURED")
        self.assertFalse(self.snapshot_path(Market.US, "bluesky").exists())

        # All-failed platforms are not frozen, so a retry after recovery succeeds.
        self.network.side_effect = public_api_stub
        retried = self.platforms(self.capture())
        self.assertEqual(retried["apewisdom"]["status"], "CAPTURED")
        self.assertEqual(retried["bluesky"]["status"], "CAPTURED")
        self.assertEqual(retried["stocktwits"]["status"], "REUSED")

        self.network.side_effect = failures
        cn = self.platforms(self.capture(Market.CN, env={
            "EMOTION_INDEX_RSS_CN_XUEQIU_URL": "https://feeds.invalid/cn/hots",
            "EMOTION_INDEX_RSS_CN_XUEQIU_COOKIE": "session=synthetic-cookie-secret",
            "EMOTION_INDEX_RSS_CN_JIN10_URL": "https://feeds.invalid/cn/jin10",
            "EMOTION_INDEX_RSS_CN_CLS_URL": "https://feeds.invalid/cn/cls",
        }))
        error = cn["xueqiu"]["responses"][0]
        self.assertEqual(error["reason"], "XUEQIU_COOKIE_EXPIRED_OR_UNAUTHORIZED")
        self.assertEqual(error["http_status"], 500)
        self.assertNotIn("sha256", error)
        self.assertEqual(cn["cls"]["status"], "CAPTURED")
        self.assertEqual(cn["chinese_news"]["responses"][1]["reason"], "INVALID_FEED")
        self.assertFalse(self.snapshot_path(Market.CN, "xueqiu").exists())

        # Short cookie flags (e.g. xq_is_login=1) must not trigger false-positive credential reflection.
        self.network.side_effect = public_api_stub
        recovered_cn = self.platforms(self.capture(Market.CN, env={
            "EMOTION_INDEX_RSS_CN_XUEQIU_URL": "https://feeds.invalid/cn/xueqiu",
            "EMOTION_INDEX_RSS_CN_XUEQIU_COOKIE": "xq_is_login=1; session=synthetic-cookie-secret",
        }))
        self.assertEqual(recovered_cn["xueqiu"]["status"], "PARTIAL")
        self.assertIsNone(recovered_cn["xueqiu"]["responses"][0]["reason"])
        self.assertTrue(self.snapshot_path(Market.CN, "xueqiu").exists())

    def test_xhs_import_market_isolation_and_point_in_time_gate(self):
        published = NOW - timedelta(hours=1)
        good = {"post_id": "local-1", "text": "收盘情绪观察", "published_at": published.isoformat(),
                "available_at": (published + timedelta(minutes=1)).isoformat(), "tickers": ["000300.SH"]}
        body = self.inbox("cn.json", "CN", [good])
        self.inbox("future.json", "CN", [{**good, "published_at": (NOW + timedelta(minutes=1)).isoformat()}])
        self.inbox("forged.json", "CN", [{**good, "available_at": (published - timedelta(minutes=1)).isoformat()}])
        self.inbox("us.json", "US", [{**good, "post_id": "us-1", "tickers": ["SPY"]}])
        (self.runtime / "inbox" / "xhs" / "malformed.json").write_bytes(b"{")
        cn = self.platforms(self.capture(Market.CN))["xhs"]
        self.assertEqual(cn["status"], "PARTIAL")
        self.assertEqual({item["source"]: item["reason"] for item in cn["responses"]}, {
            "cn.json": None, "future.json": "XHS_INVALID_POST_OR_TIMESTAMP",
            "forged.json": "XHS_INVALID_POST_OR_TIMESTAMP", "malformed.json": "XHS_INVALID_ENVELOPE",
        })
        path = self.snapshot_path(Market.CN, "xhs")
        self.assertEqual(load_available_responses(path, NOW - timedelta(seconds=1)), ())
        stored, = load_available_responses(path, NOW)
        self.assertEqual(stored.body, body)
        self.assertEqual(cn["responses"][0]["sha256"], hashlib.sha256(body).hexdigest())
        market_post, = parse_posts(json.loads(stored.body), Market.CN, stored.fetched_at)
        self.assertEqual(market_post.market, Market.CN)
        self.assertEqual(market_post.post.available_at, NOW)
        window = ObservationWindow("test", "CN", DAY, "post_close", published - timedelta(hours=1),
                                   NOW - timedelta(seconds=1), ("xhs",))
        audit = filter_point_in_time_posts(window, (market_post.post,))
        self.assertEqual(audit.eligible_posts, ())
        self.assertEqual(audit.late_unavailable_count, 1)
        us = self.platforms(self.capture(Market.US))["xhs"]
        self.assertEqual([row["source"] for row in us["responses"] if row["reason"] is None], ["us.json"])

        # An invalid XHS-only inbox must not lock the day snapshot; fixing it allows capture on retry.
        (self.runtime / "inbox" / "xhs" / "bad_only.json").unlink(missing_ok=True)
        for item in (self.runtime / "inbox" / "xhs").iterdir():
            item.unlink()
        self.snapshot_path(Market.US, "xhs").unlink()
        self.inbox("broken.json", "US", [{**good, "published_at": (NOW + timedelta(minutes=1)).isoformat()}])
        failed_xhs = self.platforms(self.capture(Market.US))["xhs"]
        self.assertEqual(failed_xhs["status"], "UNAVAILABLE")
        self.assertFalse(self.snapshot_path(Market.US, "xhs").exists())
        self.inbox("broken.json", "US", [{**good, "post_id": "us-fixed", "tickers": ["SPY"]}])
        fixed_xhs = self.platforms(self.capture(Market.US))["xhs"]
        self.assertEqual(fixed_xhs["status"], "CAPTURED")
        self.assertTrue(self.snapshot_path(Market.US, "xhs").exists())

    def test_repeat_preserves_original_and_corruption_is_visible(self):
        self.capture()
        target = self.snapshot_path(Market.US, "apewisdom")
        original = target.read_bytes()
        self.network.reset_mock()
        platforms = self.platforms(self.capture(clock=lambda: NOW + timedelta(minutes=1)))
        self.network.assert_not_called()
        self.assertEqual(platforms["apewisdom"]["status"], "REUSED")
        self.assertEqual(target.read_bytes(), original)

        document = json.loads(original)
        document["responses"][0]["payload_base64"] = base64.b64encode(b"tampered").decode()
        target.write_text(json.dumps(document), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            load_available_responses(target, NOW)
        platforms = self.platforms(self.capture())
        self.assertEqual(platforms["apewisdom"]["reason"], "SNAPSHOT_UNREADABLE_OR_INVALID")
        self.assertEqual(platforms["stocktwits"]["status"], "REUSED")

    def test_append_retries_partial_platform_in_new_immutable_batch(self):
        def fail_qqq(request, timeout):
            if request.full_url.endswith("/QQQ.json"):
                return response(b"<html>not JSON</html>")
            return public_api_stub(request, timeout)

        self.network.side_effect = fail_qqq
        receipt = self.platforms(self.capture(append=True, scope="social"))
        self.assertNotIn("us_anchor", receipt)
        self.assertEqual(receipt["stocktwits"]["status"], "PARTIAL")
        raw = self.runtime / "data" / "raw" / "US"
        first = raw / receipt["stocktwits"]["snapshot"]
        original = first.read_bytes()
        self.assertRegex(first.name, r"^223000Z_[0-9a-f]{8}\.json$")
        self.assertEqual(first.parent.name, DAY)
        document = json.loads(original)
        self.assertEqual(document["schema_version"], 2)
        self.assertEqual(document["batch_id"], first.stem)
        self.assertEqual(document["fetched_at"], document["available_at"])
        self.assertEqual(len(load_available_responses(first, NOW)), 29)

        self.network.side_effect = public_api_stub
        retried = self.platforms(self.capture(append=True, scope="social"))["stocktwits"]
        self.assertEqual(retried["status"], "CAPTURED")
        second = raw / retried["snapshot"]
        self.assertNotEqual(second, first)
        self.assertEqual(first.read_bytes(), original)
        self.assertEqual(len(load_available_responses(second, NOW)), 30)
        self.assertFalse(self.snapshot_path(Market.US, "stocktwits").exists())
        self.assertCountEqual(iter_platform_snapshot_paths(raw, "stocktwits", NOW.date()), (first, second))

    def test_anchor_scope_and_batch_visibility_at_utc_rollover(self):
        start = NOW.replace(hour=23, minute=59, second=58)
        ticks = count()
        receipt = self.capture(Market.CN, clock=lambda: start + timedelta(seconds=next(ticks)),
                               append=True, scope="anchors")
        only_anchor, = receipt["platforms"]
        self.assertEqual(only_anchor["platform"], "cn_anchor")
        self.assertEqual(receipt["capture_date"], DAY)
        self.assertEqual(self.network.call_count, 7)
        batch = self.runtime / "data" / "raw" / "CN" / only_anchor["snapshot"]
        self.assertEqual(batch.parent.name, (NOW.date() + timedelta(days=1)).isoformat())
        self.assertEqual(load_available_responses(batch, start + timedelta(seconds=1)), ())
        self.assertEqual(len(load_available_responses(batch, start + timedelta(seconds=7))), 7)
        with self.assertRaisesRegex(ValueError, "scope"):
            self.capture(scope="unknown")

    def test_append_deduplicates_xhs_bytes_in_legacy_and_new_batches(self):
        published = (NOW - timedelta(hours=1)).isoformat()
        post = {"post_id": "local-1", "text": "First observation", "published_at": published}
        self.inbox("cn-legacy.json", "CN", [post])
        self.capture(Market.CN)
        self.inbox("cn-new.json", "CN", [{**post, "post_id": "local-2"}])
        self.inbox("cn-new-copy.json", "CN", [{**post, "post_id": "local-2"}])
        first = self.platforms(self.capture(Market.CN, append=True, scope="social"))["xhs"]
        self.assertEqual(first["status"], "CAPTURED")
        self.assertEqual([row["reason"] for row in first["responses"]],
                         ["ALREADY_FROZEN_TODAY", None, "ALREADY_FROZEN_TODAY"])
        raw = self.runtime / "data" / "raw" / "CN"
        stored, = load_available_responses(raw / first["snapshot"], NOW)
        self.assertEqual(json.loads(stored.body)["posts"][0]["post_id"], "local-2")

        repeated = self.platforms(self.capture(Market.CN, append=True, scope="social"))["xhs"]
        self.assertEqual(repeated["status"], "REUSED")
        self.assertEqual(repeated["reason"], "ALREADY_FROZEN_TODAY")
        self.assertIsNone(repeated["snapshot"])
        self.assertCountEqual(iter_platform_snapshot_paths(raw, "xhs", NOW.date()),
                              (self.snapshot_path(Market.CN, "xhs"), raw / first["snapshot"]))

    def test_write_failure_does_not_prevent_other_platforms(self):
        def publisher(path, content):
            if path.parent.name == "apewisdom":
                raise OSError("synthetic write failure")
            return atomic_publish_bytes(path, content)

        with patch("emotion_index.integrations.capture.atomic_publish_bytes", side_effect=publisher):
            platforms = self.platforms(self.capture())
        self.assertEqual(platforms["apewisdom"]["reason"], "SNAPSHOT_WRITE_FAILED")
        self.assertEqual(platforms["stocktwits"]["status"], "CAPTURED")

    def test_atomic_publish_never_overwrites_concurrent_writer(self):
        target = self.runtime / "rawwrite" / f"{DAY}.json"

        def attempt(payload):
            try:
                atomic_publish_bytes(target, payload)
            except FileExistsError:
                return None
            return payload

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(attempt, (b"first", b"second")))
        winner, = [item for item in results if item is not None]
        self.assertEqual(target.read_bytes(), winner)
        self.assertEqual(list(target.parent.iterdir()), [target])

    def test_cli_uses_market_and_prints_receipt_path(self):
        target = self.runtime / "receipt.json"
        with patch("emotion_index.app.cli.capture_market", return_value=target) as capture, redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main(["capture", "--market", "CN"]), 0)
        capture.assert_called_once_with(Market.CN, append=False, scope="all")
        self.assertEqual(output.getvalue().strip(), str(target))

        with patch("emotion_index.app.cli.capture_market", return_value=target) as capture, redirect_stdout(io.StringIO()):
            self.assertEqual(main(["capture", "--market", "US", "--append", "--scope", "anchors"]), 0)
        capture.assert_called_once_with(Market.US, append=True, scope="anchors")
