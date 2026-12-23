"""Tests for dynamic full-market industry classification, zero-drift index isolation,
CN 5-day dragon-tiger list caching/formatting, and upgraded dashboard rendering.
"""

from __future__ import annotations

import io
import json
import unittest
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlsplit

from emotion_index.app.daily_report import _build_summary, report_market
from emotion_index.app.scoring import collect_market_scores
from emotion_index.domain.catalog import SECTOR_META, SECTOR_ORDER
from emotion_index.domain.industry_mapping import (
    CN_INDUSTRY_TO_SECTOR,
    CN_SINA_INDUSTRY_NAMES,
    US_INDUSTRY_TO_SECTOR,
    classify_cn_etf_name,
    format_dragon_tiger_display,
    format_zh_net_amount,
    map_english_industry_to_zh,
    resolve_symbol_industry,
    resolve_symbol_sector,
    sic_to_zh_industry,
)
from emotion_index.domain.ledger import LedgerEntry
from emotion_index.domain.market import (
    CalibrationStatus,
    EmotionState,
    Market,
    MarketAnchor,
    MarketPost,
    MarketSourceAudit,
    MarketWeights,
    PlatformPolarityObservation,
    PostSentiment,
    Sector,
)
from emotion_index.domain.models import ObservationWindow, SocialPost
from emotion_index.domain.ticker_extractor import CnTickerExtractor
from emotion_index.integrations.capture import capture_market
from emotion_index.integrations.cn_catalog_sync import load_cn_stock_catalog
from emotion_index.integrations.cn_industry_sync import (
    build_cn_industry_catalog,
    fetch_cn_industries_ths,
    load_cn_industry_catalog,
    maybe_refresh_cn_industry_catalog,
)
from emotion_index.integrations.deepseek_client import DeepSeekClient
from emotion_index.integrations.frozen_anchors import load_market_anchors
from emotion_index.integrations.frozen_posts import load_market_config
from emotion_index.integrations.ledger import EmotionLedger
from emotion_index.integrations.pages_publish import validate_site_bundle
from emotion_index.integrations.providers.cn_dragon_tiger import (
    _fetch_eastmoney_day,
    _load_cached_day,
    _parse_ths_items,
    aggregate_dragon_tiger_window,
    configured_cn_extra_holidays,
    deduplicate_dragon_tiger_day_items,
    fetch_cn_dragon_tiger_day,
    load_cn_dragon_tiger_window,
    recent_cn_trading_days,
)
from emotion_index.integrations.providers.feed_registry import load_feed_registry
from emotion_index.integrations.us_industry_sync import (
    build_us_industry_catalog,
    load_us_industry_catalog,
    parse_wikipedia_constituents,
    resolve_dynamic_us_industries,
)
from emotion_index.reporting.html_report import render_daily_html
from emotion_index.reporting.site_assets import SITE_JS
from emotion_index.reporting.site_html import render_site_html
from emotion_index.research.consensus import (
    ConsensusPostRecord,
    build_bull_bear_consensus,
    compute_sector_top_tickers,
)
from emotion_index.research.market_anchor import build_market_anchors
from emotion_index.research.site_projection import build_public_site_summary, build_site_view_model
from emotion_index.research.three_track import build_market_snapshot
from emotion_index.sentiment.market import aggregate_market_text
from emotion_index.sources.filter import route_market_post, route_sector_by_industry

T0 = datetime(2026, 12, 22, 6, 0, tzinfo=timezone.utc)
T1 = datetime(2026, 12, 22, 7, 0, tzinfo=timezone.utc)
CUTOFF = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)


def _post(
    platform: str,
    post_id: str,
    tickers: tuple[str, ...],
    text: str,
    *,
    exclude: bool = False,
) -> SocialPost:
    return SocialPost(
        platform=platform,
        post_id=post_id,
        author_id="u1",
        published_at=T0,
        available_at=T1,
        tickers=tickers,
        text=text,
        likes=10,
        replies=2,
        reposts=1,
        exclude_from_market_index=exclude,
        channel_scope="ticker_dynamic" if exclude else "market",
    )


class IndustryCatalogAndMappingTests(unittest.TestCase):
    def test_committed_cn_and_us_catalogs_have_100_percent_style_coverage(self):
        cn = load_cn_industry_catalog()
        self.assertEqual(cn["source"], "ths_fuyao")
        self.assertEqual(len(cn["industries"]), 90)
        self.assertGreaterEqual(len(cn["stock_industries"]), 5000)

        unmapped_ths = sorted(set(cn["industries"].values()) - set(CN_INDUSTRY_TO_SECTOR))
        unmapped_stocks = sorted({v for v in cn["stock_industries"].values() if v not in CN_INDUSTRY_TO_SECTOR})
        unmapped_sina = sorted(CN_SINA_INDUSTRY_NAMES - set(CN_INDUSTRY_TO_SECTOR))
        self.assertEqual(unmapped_ths, [])
        self.assertEqual(unmapped_stocks, [])
        self.assertEqual(unmapped_sina, [])

        us = load_us_industry_catalog()
        self.assertGreaterEqual(len(us), 550)
        unmapped_us = sorted({v for v in us.values() if v not in US_INDUSTRY_TO_SECTOR})
        self.assertEqual(unmapped_us, [])
        for sym in (
            "PLTR", "MSTR", "COIN", "HOOD", "RKLB", "SMCI", "TSM", "CRDO", "ALAB", "WDC",
            "STX", "SNDK", "COHR", "LITE", "ANET", "NFLX", "SOFI", "HIMS", "APP", "IONQ",
            "OKLO", "ASTS", "GME", "AMC", "BABA", "PDD", "JD", "NIO", "XPEV", "LI",
            "TQQQ", "SQQQ", "SOXL",
        ):
            self.assertIn(sym, us, f"Missing curated US ticker {sym}")

    def test_sector_meta_removes_hardcoded_tickers(self):
        for market_code in ("CN", "US"):
            for sec_code in SECTOR_ORDER:
                self.assertNotIn("tickers", SECTOR_META[market_code][sec_code])
                self.assertTrue(SECTOR_META[market_code][sec_code]["scope"])
                self.assertTrue(SECTOR_META[market_code][sec_code]["anchor"])

    def test_cn_etf_bse_and_us_crypto_dual_class_resolution(self):
        self.assertEqual(classify_cn_etf_name("创业板人工智能ETF"), ("科技ETF", Sector.TECH_GROWTH))
        self.assertEqual(classify_cn_etf_name("沪深300红利ETF"), ("红利ETF", Sector.DEFENSIVE_DIVIDEND))
        self.assertEqual(classify_cn_etf_name("上证券商ETF汇安"), ("证券ETF", Sector.CYCLICAL_FINANCE))
        self.assertEqual(classify_cn_etf_name("中证1000ETF南方"), ("小盘ETF", Sector.HIGH_BETA_THEME))
        self.assertEqual(classify_cn_etf_name("沪深300ETF华夏"), ("宽基ETF", Sector.BROAD_MARKET))

        # BSE stock defaults to HIGH_BETA_THEME even when absent from THS dictionary
        self.assertEqual(resolve_symbol_sector(Market.CN, "BJ920999"), Sector.HIGH_BETA_THEME)
        self.assertEqual(resolve_symbol_industry(Market.CN, "BJ920999"), "北交所")

        # US .X crypto & dual-class normalization
        us_lookup = load_us_industry_catalog()
        self.assertEqual(resolve_symbol_industry(Market.US, "BTC.X", industry_lookup=us_lookup), "加密货币")
        self.assertEqual(resolve_symbol_sector(Market.US, "DOGE.X", industry_lookup=us_lookup), Sector.HIGH_BETA_THEME)
        self.assertEqual(resolve_symbol_industry(Market.US, "GOOG", industry_lookup=us_lookup), "互联网平台")
        self.assertEqual(resolve_symbol_sector(Market.US, "BRK.A", industry_lookup=us_lookup), Sector.DEFENSIVE_DIVIDEND)

        # English GICS / SIC fallback mapping
        self.assertEqual(map_english_industry_to_zh("Semiconductors"), "半导体")
        self.assertEqual(sic_to_zh_industry("3674"), "半导体")
        self.assertEqual(sic_to_zh_industry(6021), "多元银行")
        self.assertEqual(sic_to_zh_industry(None), None)


class ZeroDriftAndDynamicRoutingTests(unittest.TestCase):
    def test_main_market_index_has_exact_zero_drift_with_dynamic_routing_and_hot_posts(self):
        for market in (Market.US, Market.CN):
            with self.subTest(market=market):
                weights, sectors = load_market_config(market)
                allowed = tuple(sorted(weights.platforms))
                window = ObservationWindow(
                    f"{market.value}-2026-12-22", market.value, "2026-12-22", "close",
                    T0 - timedelta(hours=2), CUTOFF, allowed,
                )
                if market is Market.US:
                    main_items = (
                        route_market_post(_post("stocktwits", "u1", ("SPY",), "SPY steady"), sectors),
                        route_market_post(_post("bluesky", "u2", ("NVDA",), "NVDA rally"), sectors),
                        route_market_post(_post("xueqiu", "u3", ("JPM",), "JPM solid"), sectors),
                    )
                    dyn_items = (
                        route_market_post(_post("stocktwits", "d1", ("HIMS",), "HIMS crash", exclude=True), sectors),
                        route_market_post(_post("xueqiu", "d2", ("RKLB",), "RKLB moon", exclude=True), sectors),
                    )
                    ind_lookup = load_us_industry_catalog()
                    cn_etfs = cn_indices = cn_extractor = None
                else:
                    catalog = load_cn_stock_catalog()
                    ind_lookup = load_cn_industry_catalog()["stock_industries"]
                    cn_etfs = catalog["etfs"]
                    cn_indices = catalog["indices"]
                    cn_extractor = CnTickerExtractor(catalog)
                    main_items = (
                        route_market_post(_post("xueqiu", "c1", ("SH000001",), "上证震荡"), sectors),
                        route_market_post(_post("taoguba", "c2", ("SZ300308",), "中际旭创放量"), sectors),
                        route_market_post(_post("cls", "c3", ("SH600519",), "贵州茅台企稳"), sectors),
                    )
                    dyn_items = (
                        route_market_post(_post("xueqiu", "cd1", ("SZ002642",), "荣联科技大涨", exclude=True), sectors),
                        route_market_post(_post("taoguba", "cd2", ("SZ000158",), "常山北明涨停", exclude=True), sectors),
                    )

                main_scores = (
                    PostSentiment(main_items[0], 0.15, EmotionState.NEUTRAL, sector=Sector.BROAD_MARKET),
                    PostSentiment(main_items[1], 0.72, EmotionState.OPTIMISTIC, sector=Sector.TECH_GROWTH),
                    PostSentiment(main_items[2], -0.25, EmotionState.ANXIOUS, sector=Sector.CYCLICAL_FINANCE),
                )
                dyn_scores = (
                    PostSentiment(dyn_items[0], -1.0, EmotionState.PANIC_CAPITULATION, sector=Sector.HIGH_BETA_THEME),
                    PostSentiment(dyn_items[1], 1.0, EmotionState.EUPHORIA_FOMO, sector=Sector.HIGH_BETA_THEME),
                )
                anchor = MarketAnchor(market, date(2026, 12, 22), T1, 52.0, Sector.BROAD_MARKET)

                # Legacy baseline
                old_text = aggregate_market_text(
                    MarketSourceAudit(window, main_items, 0, 0, 0), main_scores, weights,
                )
                old_snap = build_market_snapshot(old_text, anchors=(anchor,))

                # New dynamic sector router + dynamic hot-stock posts
                def router(item: MarketPost, score: PostSentiment | None) -> Sector:
                    return route_sector_by_industry(
                        item.post, market, sectors,
                        industry_lookup=ind_lookup,
                        cn_etfs=cn_etfs,
                        cn_indices=cn_indices,
                        cn_extractor=cn_extractor,
                        llm_sector=score.sector if score else None,
                    )

                new_text = aggregate_market_text(
                    MarketSourceAudit(window, (*main_items, *dyn_items), 0, 0, 0),
                    main_scores,
                    weights,
                    sector_scores=dyn_scores,
                    sector_router=router,
                )
                new_snap = build_market_snapshot(new_text, anchors=(anchor,))

                # STRICT 0.000000 zero drift on broad market index, composite, weights, calibrations, counts
                self.assertEqual(
                    new_snap.broad_market.text.text_emotion_index - old_snap.broad_market.text.text_emotion_index,
                    0.0,
                )
                self.assertEqual(
                    new_snap.broad_market.composite_score - old_snap.broad_market.composite_score,
                    0.0,
                )
                self.assertEqual(new_snap.broad_market.text, old_snap.broad_market.text)

                # Dynamic hot posts DID flow into their industry-mapped style sector
                if market is Market.US:
                    target_sector = Sector.HIGH_BETA_THEME
                else:
                    target_sector = Sector.TECH_GROWTH
                old_sec = next(s for s in old_snap.sectors if s.text.sector is target_sector)
                new_sec = next(s for s in new_snap.sectors if s.text.sector is target_sector)
                self.assertGreater(new_sec.text.post_count, old_sec.text.post_count)

    def test_new_hot_stocks_route_automatically_and_conflicts_fall_back_to_broad(self):
        _, us_sectors = load_market_config(Market.US)
        us_lookup = load_us_industry_catalog()

        # Non-sectors.json tickers automatically route via industry dictionary
        self.assertEqual(
            route_sector_by_industry(_post("stocktwits", "1", ("HIMS",), "HIMS breakout"), Market.US, us_sectors, industry_lookup=us_lookup),
            Sector.HIGH_BETA_THEME,
        )
        self.assertEqual(
            route_sector_by_industry(_post("stocktwits", "2", ("WMT",), "WMT steady"), Market.US, us_sectors, industry_lookup=us_lookup),
            Sector.DEFENSIVE_DIVIDEND,
        )
        # Broad ETF + single style ticker -> ignores broad ETF and keeps style
        self.assertEqual(
            route_sector_by_industry(_post("stocktwits", "3", ("SPY", "DUK"), "SPY vs DUK"), Market.US, us_sectors, industry_lookup=us_lookup),
            Sector.DEFENSIVE_DIVIDEND,
        )
        # Cross-style conflict -> BROAD_MARKET (anti-cross-talk)
        self.assertEqual(
            route_sector_by_industry(_post("stocktwits", "4", ("NVDA", "JPM"), "rotating tech to banks"), Market.US, us_sectors, industry_lookup=us_lookup),
            Sector.BROAD_MARKET,
        )
        # Pure macro/theme text without tickers -> keyword fallback
        self.assertEqual(
            route_sector_by_industry(_post("bluesky", "5", (), "high dividend utilities stay strong"), Market.US, us_sectors, industry_lookup=us_lookup),
            Sector.DEFENSIVE_DIVIDEND,
        )

        # CN full-market stock outside sectors.json
        _, cn_sectors = load_market_config(Market.CN)
        cn_catalog = load_cn_stock_catalog()
        cn_lookup = load_cn_industry_catalog()["stock_industries"]
        cn_extractor = CnTickerExtractor(cn_catalog)
        # Find a real non-sectors.json semiconductor stock
        sample_semi = next(
            code for code, ind in cn_lookup.items()
            if ind == "半导体" and code.startswith("SH688") and f"{code[2:]}.{code[:2]}" not in dict(cn_sectors.by_symbol)
        )
        self.assertEqual(
            route_sector_by_industry(
                _post("xueqiu", "6", (sample_semi,), "芯片板块反弹"),
                Market.CN, cn_sectors,
                industry_lookup=cn_lookup, cn_etfs=cn_catalog["etfs"], cn_indices=cn_catalog["indices"],
                cn_extractor=cn_extractor,
            ),
            Sector.TECH_GROWTH,
        )

    def test_dynamic_top_tickers_derivation(self):
        us_lookup = load_us_industry_catalog()
        records = [
            ConsensusPostRecord("2026-12-22", f"h-{i}", ("HIMS",), EmotionState.OPTIMISTIC, 0.8, "x")
            for i in range(6)
        ] + [
            ConsensusPostRecord("2026-12-22", f"r-{i}", ("RKLB",), EmotionState.OPTIMISTIC, 0.8, "x")
            for i in range(4)
        ] + [
            ConsensusPostRecord("2026-12-22", "dup", ("SPY", "HIMS"), EmotionState.OPTIMISTIC, 0.8, "x"),
            ConsensusPostRecord("2026-12-22", "dup", ("SPY", "HIMS"), EmotionState.OPTIMISTIC, 0.8, "x"),
        ]
        top = compute_sector_top_tickers(
            Market.US, records, as_of_date="2026-12-22", window_days=5, industry_lookup=us_lookup, limit=5,
        )
        hb = top["HIGH_BETA_THEME"]
        self.assertEqual([item["symbol"] for item in hb], ["HIMS", "RKLB"])
        self.assertEqual(hb[0]["post_count"], 7)
        self.assertEqual(hb[0]["industry"], "在线医疗")
        self.assertEqual(hb[1]["industry"], "商业航天")

    def test_main_market_index_zero_drift_with_bluesky_20d_pit_calibration(self):
        weights, sectors = load_market_config(Market.US)
        allowed = tuple(sorted(weights.platforms))
        report_day = date(2026, 12, 22)
        cutoff = datetime(2026, 12, 22, 22, 30, tzinfo=timezone.utc)
        window = ObservationWindow(
            f"US-{report_day}", "US", report_day.isoformat(), "close",
            cutoff - timedelta(hours=24), cutoff, allowed,
        )
        main_items = (
            route_market_post(_post("bluesky", "bs-1", ("SPY",), "SPY breakout"), sectors),
            route_market_post(_post("stocktwits", "st-1", ("NVDA",), "NVDA steady"), sectors),
            route_market_post(_post("xueqiu", "xq-1", ("JPM",), "JPM solid"), sectors),
        )
        dyn_items = (
            route_market_post(_post("stocktwits", "dyn-1", ("HIMS",), "HIMS crash", exclude=True), sectors),
            route_market_post(_post("stocktwits", "dyn-2", ("RKLB",), "RKLB plunge", exclude=True), sectors),
        )
        main_scores = (
            PostSentiment(main_items[0], 0.65, EmotionState.OPTIMISTIC, sector=Sector.BROAD_MARKET),
            PostSentiment(main_items[1], 0.10, EmotionState.NEUTRAL, sector=Sector.TECH_GROWTH),
            PostSentiment(main_items[2], -0.15, EmotionState.ANXIOUS, sector=Sector.CYCLICAL_FINANCE),
        )
        dyn_scores = (
            PostSentiment(dyn_items[0], -1.0, EmotionState.PANIC_CAPITULATION, sector=Sector.HIGH_BETA_THEME),
            PostSentiment(dyn_items[1], -1.0, EmotionState.PANIC_CAPITULATION, sector=Sector.HIGH_BETA_THEME),
        )
        anchor = MarketAnchor(Market.US, report_day, cutoff, 50.0, Sector.BROAD_MARKET)
        us_lookup = load_us_industry_catalog()

        # Build 20 historical trading-day observations where bluesky runs +0.35 hotter than peers,
        # plus one same-day/future observation that must be excluded strictly by PIT.
        prior_days = recent_cn_trading_days(report_day - timedelta(days=1), count=20)
        history_20 = tuple(
            PlatformPolarityObservation(
                Market.US,
                d,
                datetime.combine(d, dtime(22, 0), timezone.utc),
                (("bluesky", 0.55), ("stocktwits", 0.20), ("xueqiu", 0.20)),
            )
            for d in prior_days
        ) + (
            PlatformPolarityObservation(
                Market.US,
                report_day,
                cutoff,
                (("bluesky", -0.99), ("stocktwits", 0.99), ("xueqiu", 0.99)),
            ),
        )

        def router(item: MarketPost, score: PostSentiment | None) -> Sector:
            return route_sector_by_industry(
                item.post, Market.US, sectors,
                industry_lookup=us_lookup, llm_sector=score.sector if score else None,
            )

        for label, history, expected_status in (
            ("warmup", history_20[:3], CalibrationStatus.WARMUP_EXCLUDED),
            ("calibrated_20d", history_20, CalibrationStatus.CALIBRATED),
        ):
            with self.subTest(regime=label):
                old_text = aggregate_market_text(
                    MarketSourceAudit(window, main_items, 0, 0, 0),
                    main_scores, weights, platform_history=history,
                )
                old_snap = build_market_snapshot(old_text, anchors=(anchor,))
                new_text = aggregate_market_text(
                    MarketSourceAudit(window, (*main_items, *dyn_items), 0, 0, 0),
                    main_scores, weights, platform_history=history,
                    sector_scores=dyn_scores, sector_router=router,
                )
                new_snap = build_market_snapshot(new_text, anchors=(anchor,))
                bs_cal = next(c for c in new_snap.broad_market.text.platform_calibrations if c.platform == "bluesky")
                self.assertEqual(bs_cal.status, expected_status)
                if expected_status is CalibrationStatus.CALIBRATED:
                    self.assertEqual(bs_cal.window_days, 20)
                    self.assertAlmostEqual(bs_cal.offset_polarity, 0.35, places=6)
                self.assertEqual(
                    new_snap.broad_market.text.text_emotion_index - old_snap.broad_market.text.text_emotion_index,
                    0.0,
                )
                self.assertEqual(
                    new_snap.broad_market.composite_score - old_snap.broad_market.composite_score,
                    0.0,
                )
                self.assertEqual(new_snap.broad_market.text, old_snap.broad_market.text)
                old_hb = next(s for s in old_snap.sectors if s.text.sector is Sector.HIGH_BETA_THEME)
                new_hb = next(s for s in new_snap.sectors if s.text.sector is Sector.HIGH_BETA_THEME)
                self.assertEqual(new_hb.text.post_count, old_hb.text.post_count + 2)

    def test_daily_report_end_to_end_zero_drift_with_dynamic_hot_posts_and_bluesky_history(self):
        report_day = date(2026, 12, 22)
        capture_at = datetime(2026, 12, 22, 22, 30, tzinfo=timezone.utc)
        now = capture_at + timedelta(minutes=10)
        us_rss = frozenset(load_feed_registry()["US"]["us_news_rss"].values())
        hist_days = recent_cn_trading_days(report_day - timedelta(days=1), count=10)
        anchor_days = (*hist_days[-5:], report_day)

        def _json_resp(body: dict, status: int = 200):
            stream = io.BytesIO(json.dumps(body).encode("utf-8"))
            stream.code = stream.status = status
            return stream

        def fake_public_api(request, timeout):
            url = urlsplit(request.full_url)
            if url.hostname == "public.api.bsky.app":
                posts = [
                    {
                        "uri": f"at://did:bs{i}/post/{i}",
                        "author": {"did": f"did:bs{i}", "handle": f"bs{i}.example"},
                        "record": {
                            "createdAt": (capture_at - timedelta(minutes=20)).isoformat(),
                            "text": f"Bullish $SPY setup {i}",
                        },
                        "likeCount": 5,
                    }
                    for i in range(4)
                ]
                return _json_resp({"feed": [{"post": p} for p in posts]})
            if url.hostname == "api.stocktwits.com":
                if "/HIMS.json" in url.path:
                    return _json_resp({"messages": [{
                        "id": 9001, "body": "$HIMS panic crash plunge",
                        "created_at": (capture_at - timedelta(minutes=15)).isoformat(),
                        "user": {"id": 51}, "entities": {"sentiment": {"basic": "Bearish"}},
                    }]})
                if "/RKLB.json" in url.path:
                    return _json_resp({"messages": [{
                        "id": 9002, "body": "$RKLB panic crash selloff",
                        "created_at": (capture_at - timedelta(minutes=15)).isoformat(),
                        "user": {"id": 52}, "entities": {"sentiment": {"basic": "Bearish"}},
                    }]})
                if "/SPY.json" in url.path:
                    return _json_resp({"messages": [{
                        "id": 1001, "body": "$SPY neutral range",
                        "created_at": (capture_at - timedelta(minutes=15)).isoformat(),
                        "user": {"id": 11}, "entities": {"sentiment": {"basic": "Bullish"}},
                    }]})
                return _json_resp({"messages": []})
            if url.hostname == "apewisdom.io":
                return _json_resp({"pages": 1, "results": [
                    {"rank": 1, "ticker": "HIMS", "mentions": 40, "upvotes": 10},
                    {"rank": 2, "ticker": "RKLB", "mentions": 35, "upvotes": 8},
                ]})
            if request.full_url in us_rss:
                stream = io.BytesIO(b"<rss><channel/></rss>")
                stream.code = 200
                return stream
            if url.hostname == "cnn-fixture.invalid":
                return _json_resp({"fear_and_greed": {"score": 52, "timestamp": capture_at.isoformat()}})
            if url.hostname == "cdn-api.cboe.com":
                rows = "\n".join(
                    f"{d:%m/%d/%Y},20,22,19,{21 if d == report_day else 20}" for d in anchor_days
                )
                stream = io.BytesIO(("DATE,OPEN,HIGH,LOW,CLOSE\n" + rows + "\n").encode("utf-8"))
                stream.code = 200
                return stream
            if url.hostname == "query1.finance.yahoo.com":
                symbol = unquote(url.path.rsplit("/", 1)[1])
                prices = {"^VIX": 21, "SPY": 101, "QQQ": 102, "XLF": 100, "IWM": 99, "XLU": 100}
                quote = {"close": [20 if symbol == "^VIX" else 100] * 5 + [prices[symbol]]}
                return _json_resp({"chart": {"error": None, "result": [{
                    "timestamp": [datetime.combine(d, dtime(14, 30), timezone.utc).timestamp() for d in anchor_days],
                    "indicators": {"quote": [quote]},
                }]}})
            return _json_resp({}, 404)

        def fake_deepseek(request, timeout):
            user_payload = json.loads(json.loads(request.data)["messages"][1]["content"])
            if "tickers" in user_payload:
                attrs = [{"ticker": it["ticker"], "reason": "社区关注"} for it in user_payload["tickers"]]
                return _json_resp({"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({"attributions": attrs})}}]})
            scores = []
            for p in user_payload["posts"]:
                if "HIMS" in p["text"] or "RKLB" in p["text"]:
                    scores.append({
                        "post_id": p["post_id"], "polarity": -1.0, "emotion_state": "PANIC_CAPITULATION",
                        "is_sarcasm": False, "sector": "HIGH_BETA_THEME", "confidence": 0.95, "reason_short": "bear",
                    })
                elif "Bullish" in p["text"]:
                    scores.append({
                        "post_id": p["post_id"], "polarity": 0.7, "emotion_state": "OPTIMISTIC",
                        "is_sarcasm": False, "sector": "BROAD_MARKET", "confidence": 0.9, "reason_short": "bull",
                    })
                else:
                    scores.append({
                        "post_id": p["post_id"], "polarity": 0.1, "emotion_state": "NEUTRAL",
                        "is_sarcasm": False, "sector": "BROAD_MARKET", "confidence": 0.9, "reason_short": "neut",
                    })
            return _json_resp({"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({"scores": scores})}}]})

        with TemporaryDirectory() as tmp:
            runtime = Path(tmp)
            env = {
                "DEEPSEEK_API_KEY": "fixture-deepseek-key",
                "EMOTION_INDEX_DAILY_LIMIT": "300",
                "EMOTION_INDEX_CNN_FEAR_GREED_URL": "https://cnn-fixture.invalid/fear-and-greed",
                "EMOTION_INDEX_US_MARKET_HOLIDAYS": "",
                "EMOTION_INDEX_CN_MARKET_HOLIDAYS": "",
                "EMOTION_INDEX_DOUYIN_ENABLED": "0",
                "EMOTION_INDEX_FINNHUB_API_KEY": "",
                "EMOTION_INDEX_FINNHUB_TOKEN": "",
                "EMOTION_INDEX_HITHINK_API_KEY": "",
                "HITHINK_FINANCE_API_KEY": "",
            }
            ticks = iter(range(1000))
            with patch.dict("os.environ", env), \
                 patch("emotion_index.integrations.providers.http.urlopen", side_effect=fake_public_api), \
                 patch("emotion_index.integrations.deepseek_client.urlopen", side_effect=fake_deepseek), \
                 patch("emotion_index.app.scoring.utc_now", return_value=now), \
                 patch("emotion_index.app.daily_report.utc_now", return_value=now), \
                 patch("emotion_index.integrations.capture.utc_now", return_value=now), \
                 patch("emotion_index.app.scoring.DeepSeekClient", lambda: DeepSeekClient(clock=lambda: now, holidays=frozenset())), \
                 patch("emotion_index.integrations.consensus_store.DeepSeekClient", lambda: DeepSeekClient(clock=lambda: now, holidays=frozenset())), \
                 patch("emotion_index.integrations.us_industry_sync._load_sec_ticker_to_cik", return_value={}):
                capture_market(
                    Market.US, runtime, env=env,
                    clock=lambda: capture_at + timedelta(seconds=next(ticks)),
                    append=True, scope="all",
                )
                ledger = EmotionLedger(Market.US, runtime)
                for d in hist_days:
                    ledger.upsert(LedgerEntry(
                        Market.US, d, datetime.combine(d, dtime(23), timezone.utc),
                        tuple((sec, 5 if sec is Sector.BROAD_MARKET else 0) for sec in Sector),
                        text_emotion_index=55.0, volume_zscore_20d=0.1, anchor_score=50.0, composite_score=52.5,
                        source_polarities=(("bluesky", 0.50), ("stocktwits", 0.15)),
                    ))

                report = report_market(Market.US, runtime, capture_date=report_day)
                summary = report.summary

                # Recompute legacy baseline strictly from main eligible posts & main scores only
                scored = collect_market_scores(
                    Market.US, runtime, capture_date=report_day,
                    cutoff_at=datetime.fromisoformat(summary["cutoff_at"].replace("Z", "+00:00")),
                )
                self.assertGreater(len(scored.consensus_sentiments), 0)
                raw_us = runtime / "data" / "raw" / "US"
                series, cnn, _, _ = load_market_anchors(
                    raw_us, Market.US, report_day, scored.audit.window.cutoff_at,
                )
                anchors = build_market_anchors(Market.US, report_day, scored.audit.window.cutoff_at, series, cnn)
                history = ledger.read_history(before=report_day, cutoff_at=scored.audit.window.cutoff_at)[-20:]
                plat_hist = tuple(
                    obs for entry in history if (obs := entry.platform_polarity_observation()) is not None
                )
                vol_obs = tuple(o for entry in history for o in entry.volume_observations())
                legacy_text = aggregate_market_text(
                    scored.audit, scored.sentiments, scored.weights, platform_history=plat_hist,
                )
                legacy_snap = build_market_snapshot(legacy_text, vol_obs, anchors, volume_observed=True)

                self.assertEqual(summary["platform_calibrations"]["bluesky"]["status"], "CALIBRATED")
                self.assertEqual(summary["text_emotion_index"] - legacy_snap.broad_market.text.text_emotion_index, 0.0)
                self.assertEqual(summary["composite_score"] - legacy_snap.broad_market.composite_score, 0.0)

                hb_top = [t["symbol"] for t in summary["sectors"]["HIGH_BETA_THEME"]["top_tickers"]]
                self.assertIn("HIMS", hb_top)
                self.assertIn("RKLB", hb_top)
                legacy_hb = next(s for s in legacy_snap.sectors if s.text.sector is Sector.HIGH_BETA_THEME)
                self.assertGreater(summary["sectors"]["HIGH_BETA_THEME"]["post_count"], legacy_hb.text.post_count)


class SyncAdaptersTests(unittest.TestCase):
    def test_cn_industry_sync_ths_retry_sina_fallback_and_weekly_refresh(self):
        # 1) THS 429 retry succeeds
        calls = {"count": 0}
        sample_inds = [{"thscode": f"8811{i:02d}.TI", "name": f"行业{i}"} for i in range(80)]
        sample_stocks = [{"thscode": f"{600000 + i:06d}.SH", "ticker": f"{600000 + i:06d}"} for i in range(4000)]

        def fake_ths(path: str, api_key: str, timeout: float) -> dict:
            calls["count"] += 1
            if "ths-index-list" in path:
                return {"code": 0, "data": {"item": sample_inds}}
            thscode = path.split("thscode=")[1]
            idx = int(thscode[4:6])
            chunk = sample_stocks[idx * 50:(idx + 1) * 50]
            return {"code": 0, "data": {"item": chunk}}

        cat = fetch_cn_industries_ths("fake-key", delay_seconds=0.0, fetcher=fake_ths, now=lambda: CUTOFF)
        self.assertEqual(cat["source"], "ths_fuyao")
        self.assertEqual(len(cat["industries"]), 80)
        self.assertEqual(len(cat["stock_industries"]), 4000)

        # 2) Build falls back to Sina when THS key missing
        hy_js = "var S_Finance_bankuai_sinaindustry = {" + ",".join(
            f'"new_h{i}":"new_h{i},行业{i},10,1,0,0,0,0,sh600000,0,0,0,x"' for i in range(30)
        ) + "}"

        def fake_sina(url: str, timeout: float) -> bytes:
            if "newSinaHy" in url:
                return hy_js.encode("gb18030")
            node = url.split("node=new_h")[1].split("&")[0]
            idx = int(node)
            rows = [{"symbol": f"sh{600000 + idx * 100 + j:06d}"} for j in range(100)]
            return json.dumps(rows).encode("utf-8")

        with patch("emotion_index.integrations.cn_industry_sync.time.sleep"):
            fallback_cat = build_cn_industry_catalog(
                env={}, allow_fallback=True, delay_seconds=0.0, sina_fetcher=fake_sina, now=lambda: CUTOFF,
            )
        self.assertEqual(fallback_cat["source"], "sina_fallback")
        self.assertEqual(len(fallback_cat["stock_industries"]), 3000)

        # 3) Weekly refresh skips fresh baseline, refreshes stale baseline silently
        with TemporaryDirectory() as tmp:
            runtime = Path(tmp)
            baseline = runtime / "baseline.json"
            baseline.write_text(json.dumps({
                "updated_at": (CUTOFF - timedelta(days=2)).isoformat(),
                "source": "ths_fuyao",
                "industries": {"881121.TI": "半导体"},
                "stock_industries": {"SH688981": "半导体"},
            }), encoding="utf-8")
            with patch("emotion_index.integrations.cn_industry_sync.sync_cn_industry_catalog") as refresh_mock:
                loaded = maybe_refresh_cn_industry_catalog(runtime, now=CUTOFF, baseline_path=baseline)
                refresh_mock.assert_not_called()
                self.assertEqual(loaded["stock_industries"]["SH688981"], "半导体")

            # Stale (> 7 days) triggers refresh; network error silently returns existing baseline
            baseline.write_text(json.dumps({
                "updated_at": (CUTOFF - timedelta(days=10)).isoformat(),
                "source": "ths_fuyao",
                "industries": {"881121.TI": "半导体"},
                "stock_industries": {"SH688981": "半导体"},
            }), encoding="utf-8")
            with patch(
                "emotion_index.integrations.cn_industry_sync.sync_cn_industry_catalog",
                side_effect=OSError("offline"),
            ) as refresh_mock:
                loaded = maybe_refresh_cn_industry_catalog(runtime, now=CUTOFF, baseline_path=baseline)
                refresh_mock.assert_called_once()
                self.assertEqual(loaded["stock_industries"]["SH688981"], "半导体")

    def test_us_industry_wikipedia_parse_and_dynamic_lookup_cap_and_cache(self):
        rows = "".join(
            f"<tr><td>S{chr(65 + i // 26)}{chr(65 + i % 26)}</td><td>Company {i}</td><td>Information Technology</td><td>Semiconductors</td></tr>"
            for i in range(22)
        )
        html = f"<table><tr><th>Symbol</th><th>Security</th><th>GICS Sector</th><th>GICS Sub-Industry</th></tr>{rows}</table>"
        parsed = parse_wikipedia_constituents(html)
        self.assertEqual(parsed["SAA"], "半导体")
        self.assertEqual(len(parsed), 22)

        built = build_us_industry_catalog(fetch_wikipedia=False, now=lambda: CUTOFF)
        self.assertEqual(built["industries"]["NVDA"], "半导体")

        with TemporaryDirectory() as tmp:
            runtime = Path(tmp)
            baseline = runtime / "us_base.json"
            baseline.write_text(json.dumps({"industries": {}}), encoding="utf-8")
            fh_calls: list[str] = []

            def fake_finnhub(sym: str, key: str) -> str | None:
                fh_calls.append(sym)
                if sym == "NEWB":
                    return None  # Trigger SEC fallback
                return "软件服务"

            sec_calls: list[str] = []

            def fake_sec(sym: str, cik_map: dict) -> str | None:
                sec_calls.append(sym)
                return "半导体"

            symbols = ["NEWA", "NEWB"] + [f"T{chr(65 + i // 26)}{chr(65 + i % 26)}" for i in range(25)]
            with patch(
                "emotion_index.integrations.us_industry_sync._load_sec_ticker_to_cik",
                return_value={"NEWB": 12345},
            ):
                merged = resolve_dynamic_us_industries(
                    runtime, symbols,
                    env={"EMOTION_INDEX_FINNHUB_API_KEY": "fake-fh-key"},
                    baseline_path=baseline,
                    max_lookups=20,
                    delay_seconds=0.0,
                    finnhub_lookup=fake_finnhub,
                    sec_lookup=fake_sec,
                )
            self.assertEqual(len(fh_calls), 20)
            self.assertEqual(merged["NEWA"], "软件服务")
            self.assertEqual(sec_calls, ["NEWB"])
            self.assertEqual(merged["NEWB"], "半导体")

            # Subsequent call hits persisted dynamic cache without re-fetching NEWA/NEWB
            fh_calls.clear()
            with patch("emotion_index.integrations.us_industry_sync._load_sec_ticker_to_cik", return_value={}):
                cached = resolve_dynamic_us_industries(
                    runtime, ["NEWA", "NEWB"],
                    env={"EMOTION_INDEX_FINNHUB_API_KEY": "fake-fh-key"},
                    baseline_path=baseline,
                    delay_seconds=0.0,
                    finnhub_lookup=fake_finnhub,
                    sec_lookup=fake_sec,
                )
            self.assertEqual(fh_calls, [])
            self.assertEqual(cached["NEWA"], "软件服务")
            self.assertEqual(cached["NEWB"], "半导体")

    def test_us_dynamic_industry_negative_cache_ttl_and_transient_error_safety(self):
        with TemporaryDirectory() as tmp:
            runtime = Path(tmp)
            baseline = runtime / "us_base.json"
            baseline.write_text(json.dumps({"industries": {}}), encoding="utf-8")
            dynamic_path = runtime / "cache" / "us_industry_dynamic.json"
            t0 = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
            fh_calls: list[str] = []
            sec_calls: list[str] = []

            def miss_fh(sym: str, key: str) -> str | None:
                fh_calls.append(sym)
                return None

            def miss_sec(sym: str, cik_map: dict) -> str | None:
                sec_calls.append(sym)
                return None

            # 1) Confirmed miss (both Finnhub and SEC responded cleanly with None) persists in misses
            with patch(
                "emotion_index.integrations.us_industry_sync._load_sec_ticker_to_cik",
                return_value={"FAKEA": 99999},
            ):
                resolve_dynamic_us_industries(
                    runtime, ["FAKEA"],
                    env={"EMOTION_INDEX_FINNHUB_API_KEY": "fake-fh-key"},
                    baseline_path=baseline, delay_seconds=0.0, now=t0,
                    finnhub_lookup=miss_fh, sec_lookup=miss_sec,
                )
            self.assertEqual(fh_calls, ["FAKEA"])
            self.assertEqual(sec_calls, ["FAKEA"])
            doc = json.loads(dynamic_path.read_text(encoding="utf-8"))
            self.assertNotIn("FAKEA", doc["industries"])
            self.assertIn("FAKEA", doc["misses"])
            # load_us_industry_catalog must not expose negative cache entries as industries
            self.assertNotIn("FAKEA", load_us_industry_catalog(runtime, baseline_path=baseline))

            # 2) Within 7-day TTL -> 0 external calls
            fh_calls.clear()
            sec_calls.clear()
            with patch(
                "emotion_index.integrations.us_industry_sync._load_sec_ticker_to_cik",
                return_value={"FAKEA": 99999},
            ):
                resolve_dynamic_us_industries(
                    runtime, ["FAKEA"],
                    env={"EMOTION_INDEX_FINNHUB_API_KEY": "fake-fh-key"},
                    baseline_path=baseline, delay_seconds=0.0, now=t0 + timedelta(days=3),
                    finnhub_lookup=miss_fh, sec_lookup=miss_sec,
                )
            self.assertEqual(fh_calls, [])
            self.assertEqual(sec_calls, [])

            # 3) After 7-day TTL -> retries and promotes hit to industries while removing from misses
            def hit_fh(sym: str, key: str) -> str | None:
                fh_calls.append(sym)
                return "半导体"

            with patch(
                "emotion_index.integrations.us_industry_sync._load_sec_ticker_to_cik",
                return_value={"FAKEA": 99999},
            ):
                promoted = resolve_dynamic_us_industries(
                    runtime, ["FAKEA"],
                    env={"EMOTION_INDEX_FINNHUB_API_KEY": "fake-fh-key"},
                    baseline_path=baseline, delay_seconds=0.0, now=t0 + timedelta(days=8),
                    finnhub_lookup=hit_fh, sec_lookup=miss_sec,
                )
            self.assertEqual(fh_calls, ["FAKEA"])
            self.assertEqual(promoted["FAKEA"], "半导体")
            doc_after = json.loads(dynamic_path.read_text(encoding="utf-8"))
            self.assertEqual(doc_after["industries"]["FAKEA"], "半导体")
            self.assertNotIn("FAKEA", doc_after.get("misses", {}))

            # 4) Transient network error or missing SEC index must NOT write negative cache
            def err_fh(sym: str, key: str) -> str | None:
                raise URLError("timeout")

            with patch(
                "emotion_index.integrations.us_industry_sync._load_sec_ticker_to_cik",
                return_value={"TRAN": 11111},
            ):
                resolve_dynamic_us_industries(
                    runtime, ["TRAN"],
                    env={"EMOTION_INDEX_FINNHUB_API_KEY": "fake-fh-key"},
                    baseline_path=baseline, delay_seconds=0.0, now=t0,
                    finnhub_lookup=err_fh, sec_lookup=miss_sec,
                )
            with patch(
                "emotion_index.integrations.us_industry_sync._load_sec_ticker_to_cik",
                return_value={},
            ):
                resolve_dynamic_us_industries(
                    runtime, ["NOSEC"],
                    env={},
                    baseline_path=baseline, delay_seconds=0.0, now=t0,
                    finnhub_lookup=miss_fh, sec_lookup=miss_sec,
                )
            doc_err = json.loads(dynamic_path.read_text(encoding="utf-8"))
            self.assertNotIn("TRAN", doc_err.get("misses", {}))
            self.assertNotIn("NOSEC", doc_err.get("misses", {}))


class DragonTigerTests(unittest.TestCase):
    def test_chinese_amount_formatting_and_badge_display(self):
        self.assertEqual(format_zh_net_amount(125_000_000), "净买 1.25亿")
        self.assertEqual(format_zh_net_amount(-34_200_000), "净卖 3,420万")
        self.assertEqual(format_zh_net_amount(54_321), "净买 5.4万")
        self.assertEqual(format_zh_net_amount(-8_500), "净卖 8,500元")

        today_both = format_dragon_tiger_display({
            "on_latest_day": True,
            "appearances": 2,
            "latest_date": "2026-12-22",
            "has_org": True,
            "org_net_value": 125_000_000,
            "has_hot_money": True,
            "hot_money_net_value": -34_200_000,
            "limit_reason": "算力租赁概念",
        })
        self.assertEqual(today_both["badge_text"], "今日龙虎榜·机构+游资")
        self.assertEqual(today_both["badge_tone"], "today")
        self.assertIn("机构净买 1.25亿", today_both["detail_text"])
        self.assertIn("游资净卖 3,420万", today_both["detail_text"])
        self.assertIn("算力租赁概念", today_both["tooltip_text"])

        recent_multi = format_dragon_tiger_display({
            "on_latest_day": False,
            "appearances": 3,
            "latest_date": "2026-12-19",
            "has_org": False,
            "org_net_value": None,
            "has_hot_money": False,
            "hot_money_net_value": None,
            "limit_reason": "",
        })
        self.assertEqual(recent_multi["badge_text"], "5日龙虎榜×3")
        self.assertEqual(recent_multi["badge_tone"], "recent")

    def test_same_day_dedup_prefers_range_days_1_and_largest_abs_net(self):
        deduped = deduplicate_dragon_tiger_day_items([
            {
                "thscode": "002642.SZ", "name": "荣联科技", "range_days": 3,
                "net_value": 142_570_951, "org_net_value": 28_836_503,
                "hot_money_net_value": -22_159_726, "limit_reason": "华为昇腾+算力",
            },
            {
                "thscode": "002642.SZ", "name": "荣联科技", "range_days": 1,
                "net_value": 113_645_927, "org_net_value": 18_009_596,
                "hot_money_net_value": -14_066_956, "limit_reason": "",
            },
        ])
        self.assertEqual(list(deduped.keys()), ["SZ002642"])
        entry = deduped["SZ002642"]
        self.assertEqual(entry["range_days"], 1)
        self.assertEqual(entry["net_value"], 113_645_927)
        # Missing limit_reason on range_days=1 entry is backfilled from the 3-day entry
        self.assertEqual(entry["limit_reason"], "华为昇腾+算力")

    def test_dual_source_fallback_non_trading_day_and_pit_window_cache(self):
        # 1) THS code == 1002 non-trading day must NOT fall back to Eastmoney
        def fake_non_trading(request, timeout):
            return io.BytesIO(json.dumps({"code": 1002, "message": "not trading day", "data": None}).encode())

        with patch("emotion_index.integrations.providers.cn_dragon_tiger.urlopen", side_effect=fake_non_trading):
            res = fetch_cn_dragon_tiger_day(
                date(2026, 12, 20), env={"HITHINK_FINANCE_API_KEY": "fake-key"},
                em_fetcher=lambda d: (_ for _ in ()).throw(AssertionError("Eastmoney must not be called")),
            )
        self.assertTrue(res["non_trading_day"])
        self.assertEqual(res["items"], {})

        # 2) THS error gracefully falls back to Eastmoney
        def fake_ths_fail(day, key):
            raise HTTPError("https://fuyao.aicubes.cn", 500, "err", {}, io.BytesIO(b""))

        def fake_em_ok(day):
            return {
                "trade_date": day.isoformat(),
                "source": "eastmoney_fallback",
                "non_trading_day": False,
                "items": {"SZ000678": {"symbol": "SZ000678", "name": "襄阳轴承", "range_days": 1, "net_value": 250_000_000, "org_net_value": None, "hot_money_net_value": None, "limit_reason": "换手率20%"}},
            }

        res_em = fetch_cn_dragon_tiger_day(
            date(2026, 12, 22), env={"HITHINK_FINANCE_API_KEY": "fake-key"},
            ths_fetcher=fake_ths_fail, em_fetcher=fake_em_ok,
        )
        self.assertEqual(res_em["source"], "eastmoney_fallback")
        self.assertIn("SZ000678", res_em["items"])

        # 3) Strict 5-trading-day PIT window & historical cache never re-fetched
        with TemporaryDirectory() as tmp:
            runtime = Path(tmp)
            cache_dir = runtime / "cache" / "cn_dragon_tiger"
            cache_dir.mkdir(parents=True)
            report_day = date(2026, 12, 22)
            trading_days = recent_cn_trading_days(report_day, count=5)
            self.assertEqual(len(trading_days), 5)
            self.assertEqual(trading_days[-1], report_day)

            # Seed oldest day in window + a FUTURE day (> report_day) that must be ignored
            (cache_dir / f"{trading_days[0].isoformat()}.json").write_text(json.dumps({
                "trade_date": trading_days[0].isoformat(),
                "source": "ths_fuyao",
                "non_trading_day": False,
                "items": {
                    "SZ000158": {"symbol": "SZ000158", "name": "常山北明", "range_days": 1, "net_value": 10_000_000, "org_net_value": 5_000_000, "hot_money_net_value": None, "limit_reason": "旧日"},
                },
            }), encoding="utf-8")
            (cache_dir / "2026-12-23.json").write_text(json.dumps({
                "trade_date": "2026-12-23",
                "source": "ths_fuyao",
                "non_trading_day": False,
                "items": {
                    "SZ000999": {"symbol": "SZ000999", "name": "未来股", "range_days": 1, "net_value": 99_000_000, "org_net_value": 50_000_000, "hot_money_net_value": None, "limit_reason": "未来"},
                },
            }), encoding="utf-8")

            fetched_days: list[date] = []

            def mock_ths_fetch(d: date, key: str) -> dict:
                fetched_days.append(d)
                return {
                    "trade_date": d.isoformat(),
                    "source": "ths_fuyao",
                    "non_trading_day": False,
                    "items": {
                        "SZ000158": {"symbol": "SZ000158", "name": "常山北明", "range_days": 1, "net_value": 137_000_000, "org_net_value": 125_000_000, "hot_money_net_value": -34_200_000, "limit_reason": "算力租赁"},
                    },
                }

            agg = load_cn_dragon_tiger_window(
                runtime, report_day, today=report_day, allow_fetch=True,
                env={"HITHINK_FINANCE_API_KEY": "fake-key"},
                delay_seconds=0.0,
                ths_fetcher=mock_ths_fetch,
            )
            # P1-3: missing historical days in the 5-day window are backfilled once;
            # already-cached trading_days[0] and future 2026-12-23 are never fetched.
            self.assertEqual(fetched_days, list(trading_days[1:]))
            self.assertNotIn("SZ000999", agg)
            self.assertEqual(agg["SZ000158"]["appearances"], 5)
            self.assertTrue(agg["SZ000158"]["on_latest_day"])
            self.assertTrue(agg["SZ000158"]["has_org"])
            self.assertTrue(agg["SZ000158"]["has_hot_money"])
            self.assertEqual(agg["SZ000158"]["org_net_value"], 125_000_000.0)
            self.assertEqual(agg["SZ000158"]["hot_money_net_value"], -34_200_000.0)

            # Second call hits cache with zero API calls
            fetched_days.clear()
            agg2 = load_cn_dragon_tiger_window(
                runtime, report_day, today=report_day, allow_fetch=True,
                env={"HITHINK_FINANCE_API_KEY": "fake-key"},
                delay_seconds=0.0,
                ths_fetcher=mock_ths_fetch,
            )
            self.assertEqual(fetched_days, [])
            self.assertEqual(agg2, agg)

            # Offline replay (allow_fetch=False) never fetches even with empty cache
            empty_runtime = runtime / "empty"
            fetched_days.clear()
            offline_agg = load_cn_dragon_tiger_window(
                empty_runtime, report_day, today=report_day, allow_fetch=False,
                env={"HITHINK_FINANCE_API_KEY": "fake-key"},
                delay_seconds=0.0,
                ths_fetcher=mock_ths_fetch,
            )
            self.assertEqual(fetched_days, [])
            self.assertEqual(offline_agg, {})

            # Verify aggregate_dragon_tiger_window also rejects > report_date directly
            direct = aggregate_dragon_tiger_window({
                "2026-12-23": {"trade_date": "2026-12-23", "non_trading_day": False, "items": {"SH600000": {"symbol": "SH600000"}}},
            }, report_day)
            self.assertEqual(direct, {})

    def test_empty_and_error_responses_never_persist_cache_and_empty_cache_ignored(self):
        with TemporaryDirectory() as tmp:
            runtime = Path(tmp)
            day = date(2026, 12, 22)
            cache_path = runtime / "cache" / "cn_dragon_tiger" / f"{day.isoformat()}.json"

            # 1) Both sources fail -> no cache written
            def fail_ths(d, k):
                raise URLError("timeout")

            def fail_em(d):
                raise HTTPError("https://datacenter-web.eastmoney.com", 503, "err", {}, io.BytesIO(b""))

            agg_err = load_cn_dragon_tiger_window(
                runtime, day, today=day, count=1, allow_fetch=True,
                env={"HITHINK_FINANCE_API_KEY": "fake-key"}, delay_seconds=0.0,
                ths_fetcher=fail_ths, em_fetcher=fail_em,
            )
            self.assertEqual(agg_err, {})
            self.assertFalse(cache_path.exists())

            # 2) Empty THS + empty Eastmoney -> no cache written
            def empty_ths(d, k):
                return {"trade_date": d.isoformat(), "source": "ths_fuyao", "non_trading_day": False, "items": {}}

            def empty_em(d):
                return {"trade_date": d.isoformat(), "source": "eastmoney_fallback", "non_trading_day": False, "items": {}}

            agg_empty = load_cn_dragon_tiger_window(
                runtime, day, today=day, count=1, allow_fetch=True,
                env={"HITHINK_FINANCE_API_KEY": "fake-key"}, delay_seconds=0.0,
                ths_fetcher=empty_ths, em_fetcher=empty_em,
            )
            self.assertEqual(agg_empty, {})
            self.assertFalse(cache_path.exists())

            # 3) Legacy empty cache file on disk is ignored and overwritten once real data arrives
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(json.dumps({
                "trade_date": day.isoformat(), "source": "ths_fuyao", "non_trading_day": False, "items": {},
            }), encoding="utf-8")
            self.assertIsNone(_load_cached_day(cache_path, day))

            def ok_ths(d, k):
                return {
                    "trade_date": d.isoformat(), "source": "ths_fuyao", "non_trading_day": False,
                    "items": {"SZ000158": {"symbol": "SZ000158", "name": "常山北明", "range_days": 1, "net_value": 100.0}},
                }

            agg_ok = load_cn_dragon_tiger_window(
                runtime, day, today=day, count=1, allow_fetch=True,
                env={"HITHINK_FINANCE_API_KEY": "fake-key"}, delay_seconds=0.0,
                ths_fetcher=ok_ths,
            )
            self.assertIn("SZ000158", agg_ok)
            self.assertTrue(cache_path.exists())
            reloaded = _load_cached_day(cache_path, day)
            self.assertIsNotNone(reloaded)
            self.assertIn("SZ000158", reloaded["items"])

    def test_ths_and_eastmoney_strict_trade_date_validation(self):
        target = date(2026, 12, 22)
        stale_payload = {
            "code": 0,
            "data": {
                "trade_date": "2026-12-21",
                "stock_items": [{"thscode": "000158.SZ", "name": "常山北明", "range_days": 1, "net_value": 1234.0}],
            },
        }
        missing_date_payload = {
            "code": 0,
            "data": {
                "stock_items": [{"thscode": "000158.SZ", "name": "常山北明", "range_days": 1, "net_value": 1234.0}],
            },
        }
        self.assertEqual(_parse_ths_items(stale_payload, target), (False, {}))
        self.assertEqual(_parse_ths_items(missing_date_payload, target), (False, {}))

        # THS silent fallback to previous day triggers Eastmoney fallback and never caches stale day
        with TemporaryDirectory() as tmp:
            runtime = Path(tmp)
            cache_path = runtime / "cache" / "cn_dragon_tiger" / f"{target.isoformat()}.json"

            em_mixed = {
                "result": {
                    "pages": 1,
                    "data": [
                        {
                            "TRADE_DATE": "2026-12-21 00:00:00",
                            "SECUCODE": "000999.SZ",
                            "SECURITY_NAME_ABBR": "昨日股",
                            "BILLBOARD_NET_AMT": 9999.0,
                            "EXPLANATION": "昨日异动",
                        },
                        {
                            "TRADE_DATE": "2026-12-22 00:00:00",
                            "SECUCODE": "000678.SZ",
                            "SECURITY_NAME_ABBR": "襄阳轴承",
                            "BILLBOARD_NET_AMT": 250000000.0,
                            "EXPLANATION": "日换手率达到20%",
                        },
                    ],
                },
            }
            with patch(
                "emotion_index.integrations.providers.cn_dragon_tiger.urlopen",
                return_value=io.BytesIO(json.dumps(em_mixed).encode("utf-8")),
            ):
                parsed_em = _fetch_eastmoney_day(target)
            self.assertEqual(list(parsed_em["items"].keys()), ["SZ000678"])

            def fake_dual_urlopen(request, timeout):
                if "fuyao.aicubes.cn" in request.full_url:
                    return io.BytesIO(json.dumps(stale_payload).encode("utf-8"))
                return io.BytesIO(json.dumps(em_mixed).encode("utf-8"))

            with patch("emotion_index.integrations.providers.cn_dragon_tiger.urlopen", side_effect=fake_dual_urlopen):
                agg = load_cn_dragon_tiger_window(
                    runtime, target, today=target, count=1, allow_fetch=True,
                    env={"HITHINK_FINANCE_API_KEY": "fake-key"}, delay_seconds=0.0,
                )
            self.assertEqual(list(agg.keys()), ["SZ000678"])
            self.assertTrue(cache_path.exists())
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            self.assertEqual(cached["source"], "eastmoney_fallback")
            self.assertEqual(list(cached["items"].keys()), ["SZ000678"])

            # If Eastmoney also has only yesterday's rows, nothing is written to disk
            cache_path.unlink()

            def fake_both_stale(request, timeout):
                if "fuyao.aicubes.cn" in request.full_url:
                    return io.BytesIO(json.dumps(stale_payload).encode("utf-8"))
                return io.BytesIO(
                    json.dumps({"result": {"pages": 1, "data": [em_mixed["result"]["data"][0]]}}).encode("utf-8")
                )

            with patch("emotion_index.integrations.providers.cn_dragon_tiger.urlopen", side_effect=fake_both_stale):
                agg_none = load_cn_dragon_tiger_window(
                    runtime, target, today=target, count=1, allow_fetch=True,
                    env={"HITHINK_FINANCE_API_KEY": "fake-key"}, delay_seconds=0.0,
                )
            self.assertEqual(agg_none, {})
            self.assertFalse(cache_path.exists())

    def test_ths_code_1002_non_trading_day_skips_fallback_and_cache(self):
        with TemporaryDirectory() as tmp:
            runtime = Path(tmp)
            day = date(2026, 12, 22)
            cache_path = runtime / "cache" / "cn_dragon_tiger" / f"{day.isoformat()}.json"

            def fake_1002(request, timeout):
                return io.BytesIO(json.dumps({"code": 1002, "message": "not trading day", "data": None}).encode("utf-8"))

            with patch("emotion_index.integrations.providers.cn_dragon_tiger.urlopen", side_effect=fake_1002):
                agg = load_cn_dragon_tiger_window(
                    runtime, day, today=day, count=1, allow_fetch=True,
                    env={"HITHINK_FINANCE_API_KEY": "fake-key"}, delay_seconds=0.0,
                    em_fetcher=lambda d: (_ for _ in ()).throw(AssertionError("Eastmoney must not be called")),
                )
            self.assertEqual(agg, {})
            self.assertFalse(cache_path.exists())

    def test_extra_holidays_env_and_daily_report_passthrough(self):
        report_day = date(2026, 12, 22)
        holiday = date(2026, 12, 21)
        env = {"EMOTION_INDEX_CN_MARKET_HOLIDAYS": holiday.isoformat(), "HITHINK_FINANCE_API_KEY": "fake-key"}
        parsed_holidays = configured_cn_extra_holidays(env)
        self.assertEqual(parsed_holidays, frozenset({holiday}))
        days_with_holiday = recent_cn_trading_days(report_day, count=5, extra_holidays=parsed_holidays)
        self.assertNotIn(holiday, days_with_holiday)
        self.assertEqual(len(days_with_holiday), 5)

        with TemporaryDirectory() as tmp:
            runtime = Path(tmp)
            seen_days: list[date] = []

            def rec_ths(d: date, k: str) -> dict:
                seen_days.append(d)
                return {
                    "trade_date": d.isoformat(), "source": "ths_fuyao", "non_trading_day": False,
                    "items": {"SH600519": {"symbol": "SH600519", "name": "贵州茅台", "range_days": 1, "net_value": 100.0}},
                }

            load_cn_dragon_tiger_window(
                runtime, report_day, today=report_day, count=5, allow_fetch=True,
                env=env, extra_holidays=None, delay_seconds=0.0, ths_fetcher=rec_ths,
            )
            self.assertEqual(seen_days, list(days_with_holiday))
            self.assertNotIn(holiday, seen_days)

            # Verify daily_report._build_summary forwards EMOTION_INDEX_CN_MARKET_HOLIDAYS to load_cn_dragon_tiger_window
            captured_kwargs: dict = {}

            def spy_lhb(*args, **kwargs):
                captured_kwargs.update(kwargs)
                return {}

            cn_cutoff = datetime(2026, 12, 22, 8, 0, tzinfo=timezone.utc)
            cn_window = ObservationWindow(
                f"CN-{report_day}", "CN", report_day.isoformat(), "close",
                cn_cutoff - timedelta(hours=12), cn_cutoff, ("xueqiu",),
            )
            fake_audit = MarketSourceAudit(cn_window, (), 0, 0, 0)
            cn_weights, _ = load_market_config(Market.CN)

            class _FakeScored:
                audit = fake_audit
                sentiments = ()
                consensus_sentiments = ()
                weights = cn_weights
                document = {"audit": {"scoring_mode": "NO_POSTS", "sources": {}, "apewisdom_heat": []}}

            with patch.dict("os.environ", env), \
                 patch("emotion_index.app.daily_report.utc_now", return_value=cn_cutoff), \
                 patch("emotion_index.app.daily_report.load_capture_receipts", return_value=()), \
                 patch("emotion_index.app.daily_report.load_market_anchors", return_value=((), None, None, {"status": "VERIFIED", "eligible_observations": []})), \
                 patch("emotion_index.app.daily_report.collect_market_scores", return_value=_FakeScored()), \
                 patch("emotion_index.app.daily_report.maybe_refresh_cn_industry_catalog", return_value={"stock_industries": {}}), \
                 patch("emotion_index.app.daily_report.load_cn_dragon_tiger_window", side_effect=spy_lhb), \
                 patch("emotion_index.app.daily_report.read_research_consensus_rows", return_value=[]), \
                 patch("emotion_index.app.daily_report.resolve_consensus_attributions", return_value=({}, "FALLBACK")):
                _build_summary(
                    runtime, Market.CN, report_day, EmotionLedger(Market.CN, runtime),
                    cn_cutoff, None, 50, False, "close",
                )
            self.assertEqual(captured_kwargs.get("extra_holidays"), frozenset({holiday}))


class UpgradedFrontendRenderingTests(unittest.TestCase):
    def test_site_and_daily_html_render_dynamic_tickers_industry_and_lhb_badges_and_legacy_json(self):
        cn_lookup = load_cn_industry_catalog()["stock_industries"]
        us_lookup = load_us_industry_catalog()
        dt_map = {
            "SZ000158": {
                "on_latest_day": True,
                "appearances": 2,
                "latest_date": "2026-12-22",
                "has_org": True,
                "org_net_value": 125_000_000.0,
                "has_hot_money": True,
                "hot_money_net_value": -34_200_000.0,
                "limit_reason": "算力租赁概念",
            },
            "SH600519": {
                "on_latest_day": False,
                "appearances": 2,
                "latest_date": "2026-12-19",
                "has_org": False,
                "org_net_value": None,
                "has_hot_money": False,
                "hot_money_net_value": None,
                "limit_reason": "",
            },
        }
        cn_recs = [
            ConsensusPostRecord("2026-12-22", f"cs-{i}", ("SZ000158",), EmotionState.EUPHORIA_FOMO, 0.9, "常山北明算力催化")
            for i in range(16)
        ] + [
            ConsensusPostRecord("2026-12-22", f"mt-{i}", ("SH600519",), EmotionState.OPTIMISTIC, 0.85, "茅台动销稳健")
            for i in range(16)
        ]
        cn_cons, _ = build_bull_bear_consensus(
            Market.CN, cn_recs, as_of_date="2026-12-22",
            cn_names={"SZ000158": "常山北明", "SH600519": "贵州茅台"},
            industry_lookup=cn_lookup,
            dragon_tiger_by_ticker=dt_map,
        )
        us_recs = [
            ConsensusPostRecord("2026-12-22", f"pl-{i}", ("PLTR",), EmotionState.OPTIMISTIC, 0.85, "PLTR AI订单增长")
            for i in range(16)
        ]
        us_cons, _ = build_bull_bear_consensus(
            Market.US, us_recs, as_of_date="2026-12-22", industry_lookup=us_lookup,
        )

        def _base_summary(market: str, consensus: dict, top_tickers: dict) -> dict:
            return {
                "schema_version": 2, "market": market, "trading_date": "2026-12-22", "session": "close",
                "window_start": "2026-12-21T10:00:00Z", "cutoff_at": "2026-12-22T10:00:00Z",
                "scoring_mode": "DEEPSEEK", "history": [],
                "composite_score": 60.0, "text_emotion_index": 62.0,
                "market_anchor": {"anchor_score": 58.0, "available_at": "2026-12-22T09:00:00Z"},
                "volume_zscore_20d": 0.4, "volume_baseline_days": 10, "volume_flag": None,
                "euphoria_ratio": 0.2, "panic_ratio": 0.1, "post_count": 50, "scored_post_count": 40,
                "effective_weights": {"xueqiu": 1.0} if market == "CN" else {"stocktwits": 1.0},
                "status_flags": [], "divergence_flags": [],
                "sectors": {
                    code: {
                        "composite_score": 58.0, "text_emotion_index": 60.0,
                        "market_anchor": {"anchor_score": 56.0, "available_at": "2026-12-22T09:00:00Z"},
                        "volume_zscore_20d": 0.2, "volume_baseline_days": 10, "volume_flag": None,
                        "euphoria_ratio": 0.2, "panic_ratio": 0.1,
                        "missing_automatic_platforms": [],
                        "post_count": 10, "scored_post_count": 8, "divergence_flags": [],
                        "top_tickers": top_tickers.get(code, []),
                    }
                    for code in SECTOR_ORDER
                },
                "bull_bear_consensus": consensus,
                "audit": {
                    "scoring": {"sources": {}},
                    "anchor": {"status": "VERIFIED", "eligible_observations": ["sh000001" if market == "CN" else "SPY"]},
                },
            }

        cn_doc = _base_summary("CN", cn_cons, {
            "TECH_GROWTH": [{"symbol": "000158", "name": "常山北明", "industry": "IT服务", "post_count": 16}],
        })
        us_doc = _base_summary("US", us_cons, {
            "HIGH_BETA_THEME": [{"symbol": "PLTR", "name": "帕兰提尔", "industry": "AI软件与应用", "post_count": 16}],
        })

        # Legacy snapshot without top_tickers / industry / dragon_tiger
        legacy_cn = {
            **_base_summary("CN", {
                "window_start": "2026-12-18", "window_end": "2026-12-18", "window_trading_days": 1,
                "consensus_threshold": 0.6, "min_directional_posts": 15,
                "sampled_posts": 20, "scored_posts": 16, "directional_posts": 16,
                "bullish_qualified_count": 1, "bearish_qualified_count": 0, "attribution_source": "FALLBACK",
                "bullish_top": [{
                    "ticker": "SH600519", "display_code": "600519", "name": "贵州茅台",
                    "sector": "UNCLASSIFIED", "total_mentions": 16, "scored_count": 16,
                    "bullish_count": 14, "bearish_count": 2, "neutral_count": 0, "directional_count": 16,
                    "bull_ratio": 0.875, "bear_ratio": 0.125, "bull_pct": 87.5, "bear_pct": 12.5,
                    "ratio_display": "88%", "reason": "旧快照",
                }],
                "bearish_top": [], "contested_top": [],
            }, {}),
            "trading_date": "2026-12-18",
        }
        for sec in legacy_cn["sectors"].values():
            sec.pop("top_tickers", None)

        model = build_site_view_model([us_doc], [cn_doc, legacy_cn], [], [], generated_at_iso="2026-12-22T12:00:00Z")
        html = render_site_html(model)
        public = build_public_site_summary(model)
        approved, _ = validate_site_bundle(html, public)
        rendered = approved.decode("utf-8")

        # Dynamic top tickers + empty sample hint
        self.assertIn("近期热议标的：", rendered)
        self.assertIn("近期热议样本累积中", rendered)
        self.assertIn('title="IT服务 · 近5日 16 帖">常山北明</span>', rendered)
        self.assertIn('title="AI软件与应用 · 近5日 16 帖">帕兰提尔</span>', rendered)
        self.assertNotIn("科创50 ETF / 中际旭创", rendered)

        # Industry badges (symmetric US & CN)
        self.assertIn('<span class="industry-badge">AI软件与应用</span>', rendered)
        self.assertIn('<span class="industry-badge">IT服务</span>', rendered)
        self.assertIn('<span class="industry-badge">白酒</span>', rendered)

        # Dragon-tiger badges & Chinese amount meta lines
        self.assertIn("今日龙虎榜·机构+游资", rendered)
        self.assertIn("5日龙虎榜×2", rendered)
        self.assertIn("机构净买 1.25亿", rendered)
        self.assertIn("游资净卖 3,420万", rendered)
        self.assertIn("算力租赁概念", rendered)

        # SITE_JS includes matching helper functions for snapshot switching
        self.assertIn("fmtZhNetAmount", SITE_JS)
        self.assertIn("formatDragonTigerDisplay", SITE_JS)
        self.assertIn("近期热议样本累积中", SITE_JS)

        # Daily standalone HTML renders cleanly without hardcoded tickers
        daily_html = render_daily_html(json.dumps(cn_doc, ensure_ascii=False))
        self.assertIn("近期热议标的：常山北明", daily_html)
        self.assertIn("近期热议样本累积中", daily_html)

        # Legacy-only dashboard renders safely with no NaN / undefined
        legacy_model = build_site_view_model([], [legacy_cn], [], [], generated_at_iso="2026-12-22T12:00:00Z")
        legacy_html = render_site_html(legacy_model)
        validate_site_bundle(legacy_html, build_public_site_summary(legacy_model))
        main_body = legacy_html.split("<main", 1)[1].split("</main>", 1)[0]
        self.assertNotIn("NaN", main_body)
        self.assertNotIn("undefined", main_body)
        self.assertIn("近期热议样本累积中", main_body)


if __name__ == "__main__":
    unittest.main()
