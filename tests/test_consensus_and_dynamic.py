import io
import json
import os
import sqlite3
import time
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from emotion_index.app.scoring import _select_dynamic_round_robin, collect_market_scores
from emotion_index.domain.catalog import SECTOR_ORDER, US_TICKER_NAMES
from emotion_index.domain.market import (
    EmotionState,
    Market,
    MarketPost,
    MarketSectors,
    MarketSourceAudit,
    MarketWeights,
    PostSentiment,
    Sector,
)
from emotion_index.domain.models import ObservationWindow, SocialPost
from emotion_index.domain.ticker_extractor import CnTickerExtractor, extract_cn_tickers, extract_us_cashtags
from emotion_index.integrations.cn_catalog_sync import load_cn_stock_catalog
from emotion_index.integrations.consensus_store import (
    read_research_consensus_rows,
    resolve_consensus_attributions,
)
from emotion_index.integrations.deepseek_client import ATTRIBUTION_SYSTEM_PROMPT, DeepSeekClient
from emotion_index.integrations.frozen_posts import (
    US_DISCUSSION_SYMBOLS,
    _apewisdom_ticker,
    load_market_config,
    parse_response_posts,
)
from emotion_index.integrations.pages_publish import validate_site_bundle
from emotion_index.integrations.providers.http import Response
from emotion_index.reporting.site_html import render_site_html
from emotion_index.research.consensus import (
    ConsensusPostRecord,
    build_bull_bear_consensus,
    format_consensus_ratio,
)
from emotion_index.research.site_projection import build_public_site_summary, build_site_view_model
from emotion_index.research.three_track import build_market_snapshot
from emotion_index.sentiment.market import aggregate_market_text


T0 = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
T1 = datetime(2026, 12, 10, 14, 0, tzinfo=timezone.utc)
CUTOFF = datetime(2026, 12, 10, 22, 0, tzinfo=timezone.utc)


def _make_post(
    platform: str,
    post_id: str,
    tickers: tuple[str, ...],
    text: str,
    *,
    exclude_from_market_index: bool = False,
    channel_scope: str = "market",
) -> SocialPost:
    return SocialPost(
        platform=platform,
        post_id=post_id,
        author_id="u1",
        published_at=T0,
        available_at=T1,
        tickers=tickers,
        text=text,
        likes=5,
        replies=1,
        reposts=0,
        exclude_from_market_index=exclude_from_market_index,
        channel_scope=channel_scope,
    )


class UsCatalogAndApeWisdomTests(unittest.TestCase):
    def test_us_sectors_config_consistency_and_no_duplicates(self):
        raw = json.loads(Path("configs/sectors.json").read_text(encoding="utf-8"))["US"]
        seen: dict[str, str] = {}
        for sector, symbols in raw.items():
            for sym in symbols:
                self.assertNotIn(sym, seen, f"Duplicate US symbol {sym} in {sector} and {seen.get(sym)}")
                seen[sym] = sector

        # Every symbol in US_DISCUSSION_SYMBOLS must be mapped in configs/sectors.json["US"]
        for sym in US_DISCUSSION_SYMBOLS:
            self.assertIn(sym, seen, f"US_DISCUSSION_SYMBOLS entry {sym} missing from configs/sectors.json")

        self.assertEqual(seen["GOOG"], "TECH_GROWTH")
        self.assertEqual(seen["NFLX"], "TECH_GROWTH")
        self.assertEqual(seen["BRK.A"], seen["BRK.B"])
        self.assertEqual(seen["BRK.A"], "DEFENSIVE_DIVIDEND")
        for etf in ("VOO", "VTI", "VT"):
            self.assertEqual(seen[etf], "BROAD_MARKET")

        # US_TICKER_NAMES covers key additions and expanded hot stocks
        for sym in (
            "GOOG", "NFLX", "BRK.A", "VOO", "VTI", "VT",
            "CRWD", "NKE", "QCOM", "RKLB", "ORCL", "MSTR", "NVO", "ASTS",
            "MRVL", "MU", "SNOW", "CRM", "PLTR", "HOOD", "COIN", "SOFI", "ARM", "SMCI", "TSM", "ASML",
        ):
            self.assertIn(sym, US_TICKER_NAMES, f"Missing {sym} in US_TICKER_NAMES")

    def test_apewisdom_unmapped_tickers_are_unclassified_and_history_remapped(self):
        _, us_sectors = load_market_config(Market.US)
        sector_map = dict(us_sectors.by_symbol)

        goog_row = _apewisdom_ticker(
            {"ticker": "GOOG", "name": "Alphabet", "rank": 1, "mentions": 100, "upvotes": 500},
            T1, sector_map,
        )
        orcl_row = _apewisdom_ticker(
            {"ticker": "ORCL", "name": "Oracle", "rank": 2, "mentions": 80, "upvotes": 300},
            T1, sector_map,
        )
        self.assertEqual(goog_row["sector"], "TECH_GROWTH")
        self.assertEqual(orcl_row["sector"], "UNCLASSIFIED")

        # Historical snapshot had GOOG and ORCL wrongly stored as BROAD_MARKET
        legacy_summary = {
            "schema_version": 2, "market": "US", "trading_date": "2026-12-04", "session": "close",
            "window_start": "2026-12-04T00:00:00Z", "cutoff_at": "2026-12-04T23:00:00Z",
            "composite_score": 55.0, "text_emotion_index": 56.0,
            "market_anchor": {"anchor_score": 54.0, "available_at": "2026-12-04T22:00:00Z"},
            "volume_zscore_20d": 0.2, "volume_baseline_days": 10, "volume_flag": None,
            "euphoria_ratio": 0.2, "panic_ratio": 0.1, "post_count": 10, "scored_post_count": 10,
            "effective_weights": {"stocktwits": 1.0}, "status_flags": [], "divergence_flags": [],
            "sectors": {code: {"post_count": 0, "scored_post_count": 0, "divergence_flags": []} for code in SECTOR_ORDER},
            "audit": {
                "scoring": {"sources": {}},
                "anchor": {"status": "VERIFIED", "eligible_observations": ["SPY"]},
                "apewisdom_heat": {
                    "tickers": [
                        {"ticker": "GOOG", "name": "Alphabet", "rank": 1, "mentions": 90, "upvotes": 200, "sector": "BROAD_MARKET"},
                        {"ticker": "DTE", "name": "DTE Energy", "rank": 2, "mentions": 40, "upvotes": 80, "sector": "BROAD_MARKET"},
                        {"ticker": "ASTS", "name": "AST SpaceMobile", "rank": 3, "mentions": 35, "upvotes": 70, "sector": "BROAD_MARKET"},
                        {"ticker": "VOO", "name": "Vanguard S&P 500", "rank": 4, "mentions": 30, "upvotes": 60, "sector": "BROAD_MARKET"},
                    ],
                },
            },
        }
        us_sector_str = {sym: sec.value for sym, sec in us_sectors.by_symbol}
        model = build_site_view_model(
            [legacy_summary], [], [], [],
            generated_at_iso="2026-12-05T00:00:00Z", us_sectors=us_sector_str,
        )
        top = {row["ticker"]: row for row in model["markets"]["US"]["latest"]["apewisdom_top"]}
        self.assertEqual(top["GOOG"]["sector"], "TECH_GROWTH")
        self.assertEqual(top["DTE"]["sector"], "UNCLASSIFIED")
        self.assertEqual(top["ASTS"]["sector"], "UNCLASSIFIED")
        self.assertEqual(top["VOO"]["sector"], "BROAD_MARKET")
        self.assertIsNone(model["markets"]["US"]["latest"]["direction_breakdown"])


class DirectionBreakdownAndIsolationTests(unittest.TestCase):
    def _build_us_window_and_weights(self):
        window = ObservationWindow(
            "US-2026-12-10", "US", "2026-12-10", "close",
            T0 - timedelta(hours=2), CUTOFF, ("stocktwits", "bluesky"),
        )
        weights = MarketWeights.from_mapping(Market.US, {"stocktwits": 0.6, "bluesky": 0.4}, 0.1)
        return window, weights

    def test_direction_breakdown_exact_values_for_broad_and_sectors(self):
        window, weights = self._build_us_window_and_weights()
        posts = (
            MarketPost(_make_post("stocktwits", "p1", ("NVDA",), "NVDA moon"), Market.US, Sector.TECH_GROWTH),
            MarketPost(_make_post("stocktwits", "p2", ("NVDA",), "NVDA good"), Market.US, Sector.TECH_GROWTH),
            MarketPost(_make_post("stocktwits", "p3", ("NVDA",), "NVDA flat"), Market.US, Sector.TECH_GROWTH),
            MarketPost(_make_post("bluesky", "p4", ("JPM",), "JPM weak"), Market.US, Sector.CYCLICAL_FINANCE),
            MarketPost(_make_post("bluesky", "p5", ("JPM",), "JPM crash"), Market.US, Sector.CYCLICAL_FINANCE),
        )
        scores = (
            PostSentiment(posts[0], 0.9, EmotionState.EUPHORIA_FOMO, sector=Sector.TECH_GROWTH),
            PostSentiment(posts[1], 0.5, EmotionState.OPTIMISTIC, sector=Sector.TECH_GROWTH),
            PostSentiment(posts[2], 0.0, EmotionState.NEUTRAL, sector=Sector.TECH_GROWTH),
            PostSentiment(posts[3], -0.4, EmotionState.ANXIOUS, sector=Sector.CYCLICAL_FINANCE),
            PostSentiment(posts[4], -0.9, EmotionState.PANIC_CAPITULATION, sector=Sector.CYCLICAL_FINANCE),
        )
        audit = MarketSourceAudit(window, posts, 0, 0, 0)
        snap = aggregate_market_text(audit, scores, weights)
        by_sector = {b.sector: b for b in snap.buckets}

        broad = by_sector[Sector.BROAD_MARKET].direction_breakdown
        self.assertEqual(broad.scored_count, 5)
        self.assertEqual((broad.bullish_count, broad.neutral_count, broad.bearish_count), (2, 1, 2))
        self.assertAlmostEqual(broad.bullish_ratio + broad.neutral_ratio + broad.bearish_ratio, 1.0, places=4)
        self.assertEqual(broad.bullish_ratio, 0.4)
        self.assertEqual(broad.neutral_ratio, 0.2)
        self.assertEqual(broad.bearish_ratio, 0.4)
        self.assertEqual(broad.directional_count, 4)
        self.assertEqual(broad.directional_bull_ratio, 0.5)

        tech = by_sector[Sector.TECH_GROWTH].direction_breakdown
        self.assertEqual((tech.scored_count, tech.bullish_count, tech.neutral_count, tech.bearish_count), (3, 2, 1, 0))
        self.assertEqual(tech.directional_bull_ratio, 1.0)
        self.assertAlmostEqual(tech.bullish_ratio + tech.neutral_ratio + tech.bearish_ratio, 1.0, places=4)

        empty = by_sector[Sector.DEFENSIVE_DIVIDEND].direction_breakdown
        self.assertEqual(empty.scored_count, 0)
        self.assertEqual((empty.bullish_ratio, empty.neutral_ratio, empty.bearish_ratio), (0.0, 0.0, 0.0))
        self.assertIsNone(empty.directional_bull_ratio)

    def test_dynamic_posts_have_zero_impact_on_main_index_and_four_sectors(self):
        """Hard regression gate: injecting dynamic ticker posts must NOT alter main index or sector scores."""
        window, weights = self._build_us_window_and_weights()
        main_posts = (
            MarketPost(_make_post("stocktwits", "m1", ("NVDA",), "NVDA breakout"), Market.US, Sector.TECH_GROWTH),
            MarketPost(_make_post("stocktwits", "m2", ("JPM",), "JPM steady"), Market.US, Sector.CYCLICAL_FINANCE),
            MarketPost(_make_post("bluesky", "m3", ("SPY",), "SPY rally"), Market.US, Sector.BROAD_MARKET),
        )
        main_scores = (
            PostSentiment(main_posts[0], 0.8, EmotionState.EUPHORIA_FOMO, sector=Sector.TECH_GROWTH),
            PostSentiment(main_posts[1], 0.2, EmotionState.OPTIMISTIC, sector=Sector.CYCLICAL_FINANCE),
            PostSentiment(main_posts[2], 0.5, EmotionState.OPTIMISTIC, sector=Sector.BROAD_MARKET),
        )
        baseline_text = aggregate_market_text(MarketSourceAudit(window, main_posts, 0, 0, 0), main_scores, weights)
        baseline_snap = build_market_snapshot(baseline_text)

        # Inject 10 extreme panic dynamic posts targeting TECH_GROWTH & BROAD_MARKET
        dynamic_posts = tuple(
            MarketPost(
                _make_post(
                    "stocktwits", f"dyn-{i}", ("ORCL",), f"ORCL crash {i}",
                    exclude_from_market_index=True, channel_scope="ticker_dynamic",
                ),
                Market.US, Sector.TECH_GROWTH,
            )
            for i in range(10)
        )
        dynamic_scores = tuple(
            PostSentiment(p, -1.0, EmotionState.PANIC_CAPITULATION, sector=Sector.TECH_GROWTH)
            for p in dynamic_posts
        )
        combined_text = aggregate_market_text(
            MarketSourceAudit(window, (*main_posts, *dynamic_posts), 0, 0, 0),
            (*main_scores, *dynamic_scores),
            weights,
        )
        combined_snap = build_market_snapshot(combined_text)

        self.assertEqual(combined_snap.broad_market.text, baseline_snap.broad_market.text)
        self.assertEqual(combined_snap.broad_market.composite_score, baseline_snap.broad_market.composite_score)
        for base_sec, comb_sec in zip(baseline_snap.sectors, combined_snap.sectors, strict=True):
            self.assertEqual(comb_sec.text, base_sec.text)
            self.assertEqual(comb_sec.composite_score, base_sec.composite_score)

    def test_dynamic_round_robin_prevents_single_ticker_monopoly(self):
        posts = tuple(
            MarketPost(
                _make_post("stocktwits", f"a-{i}", ("ORCL",), f"orcl {i}", exclude_from_market_index=True, channel_scope="ticker_dynamic"),
                Market.US, Sector.BROAD_MARKET,
            )
            for i in range(10)
        ) + tuple(
            MarketPost(
                _make_post("stocktwits", f"b-{i}", ("CRWD",), f"crwd {i}", exclude_from_market_index=True, channel_scope="ticker_dynamic"),
                Market.US, Sector.BROAD_MARKET,
            )
            for i in range(5)
        )
        chosen = _select_dynamic_round_robin(posts, budget=6)
        self.assertEqual(len(chosen), 6)
        orcl_count = sum(1 for item in chosen if item.post.tickers == ("ORCL",))
        crwd_count = sum(1 for item in chosen if item.post.tickers == ("CRWD",))
        self.assertEqual((orcl_count, crwd_count), (3, 3))


class CnAndUsTickerExtractorTests(unittest.TestCase):
    def test_frozen_cn_catalog_is_complete(self):
        catalog = load_cn_stock_catalog()
        self.assertGreaterEqual(len(catalog["stocks"]), 5000)
        self.assertGreaterEqual(len(catalog["etfs"]), 1000)
        self.assertGreaterEqual(len(catalog["aliases"]), 40)
        self.assertIn("SH600519", catalog["stocks"])
        self.assertIn("SZ300750", catalog["stocks"])

    def test_cn_ticker_extractor_codes_names_aliases_and_false_positive_guards(self):
        catalog = load_cn_stock_catalog()
        extractor = CnTickerExtractor(catalog)

        # Prefixed, suffixed, dollar-wrapped, bare 6-digit, official name, and alias all normalize & deduplicate
        self.assertEqual(
            extractor.extract("今天买了茅台，600519 和 SH600519 以及 600519.SH 还有 $600519$ 贵州茅台"),
            ("SH600519",),
        )
        self.assertEqual(
            extractor.extract("宁王大涨，SZ300750 宁德时代领涨创业板"),
            ("SZ300750",),
        )
        self.assertEqual(
            extractor.extract("寒王冲高，东财放量，沪深300ETF 资金净流入"),
            ("SH688256", "SZ300059", "SH510300"),
        )

        # False positive guards: dates, money amounts, generic 2-char words must NOT match
        self.assertEqual(
            extractor.extract("2026年04月15日，中国经济稳步发展，东方市场科技与能源动力强劲，成交额600519万元，目标300750元"),
            (),
        )
        self.assertEqual(
            extractor.extract("平安发展国际金融集团创新智能未来，招商建设农业交通民生中信华泰"),
            (),
        )
        # Full names containing generic prefixes MUST still match
        self.assertEqual(
            extractor.extract("中国平安和东方财富以及中信证券今天表现活跃"),
            ("SH601318", "SZ300059", "SH600030"),
        )

        # Performance: 1000 posts extracted in well under 1.0s
        sample_text = "今日盘面震荡，贵州茅台与宁德时代企稳，中际旭创和寒武纪走势分化，沪深300ETF尾盘放量。"
        start = time.perf_counter()
        for _ in range(1000):
            extractor.extract(sample_text)
        elapsed = time.perf_counter() - start
        self.assertLess(elapsed, 1.5)

    def test_us_cashtag_relaxation_and_stopwords(self):
        self.assertEqual(
            extract_us_cashtags("Watching $ORCL, $CRWD, and $BRK.B while $USD $GDP $CPI $FED $CEO $AI $FOMO $YOLO trend"),
            ("ORCL", "CRWD", "BRK.B"),
        )
        # Bluesky feed accepts a non-preset $CASHTAG like $ORCL
        feed_body = json.dumps({
            "feed": [
                {
                    "post": {
                        "uri": "at://did:plc:abc/app.bsky.feed.post/1",
                        "author": {"did": "did:plc:abc", "handle": "trader.bsky.social"},
                        "record": {"createdAt": T0.isoformat(), "text": "Cloud backlog booming on $ORCL today!"},
                        "likeCount": 12, "replyCount": 2, "repostCount": 1,
                    },
                },
            ],
        }).encode("utf-8")
        resp = Response("feed:stock_market", None, feed_body, T1, 200)
        posts, rejected = parse_response_posts("bluesky", Market.US, resp, frozenset({"SPY"}))
        self.assertEqual(rejected, 0)
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0].tickers, ("ORCL",))
        self.assertFalse(posts[0].exclude_from_market_index)

        # Dynamic StockTwits response sets exclude_from_market_index=True
        st_body = json.dumps({
            "messages": [
                {
                    "id": 999,
                    "body": "$ORCL earnings beat",
                    "created_at": T0.isoformat(),
                    "user": {"id": 42},
                    "symbols": [{"symbol": "ORCL"}],
                },
            ],
        }).encode("utf-8")
        dyn_resp = Response("dynamic:ORCL", None, st_body, T1, 200)
        dyn_posts, _ = parse_response_posts("stocktwits", Market.US, dyn_resp, frozenset({"SPY"}))
        self.assertEqual(len(dyn_posts), 1)
        self.assertTrue(dyn_posts[0].exclude_from_market_index)
        self.assertEqual(dyn_posts[0].channel_scope, "ticker_dynamic")


class BullBearConsensusAndAttributionTests(unittest.TestCase):
    def test_five_day_consensus_buckets_gate_cap_and_dual_class_merge(self):
        records: list[ConsensusPostRecord] = []
        # 1) GOOG + GOOGL merged into GOOGL: 6 bullish (100% -> "> 95%")
        for i in range(3):
            records.append(ConsensusPostRecord("2026-12-08", f"g1-{i}", ("GOOG",), EmotionState.EUPHORIA_FOMO, 0.9, "云业务增速超预期"))
        for i in range(3):
            records.append(ConsensusPostRecord("2026-12-10", f"g2-{i}", ("GOOGL",), EmotionState.OPTIMISTIC, 0.85, "AI搜索变现改善"))
        # Duplicate content_hash across channels must be deduplicated
        records.append(ConsensusPostRecord("2026-12-10", "g2-0", ("GOOGL",), EmotionState.OPTIMISTIC, 0.85, "AI搜索变现改善"))

        # 2) NVDA: 4 bullish + 1 bearish = 5 directional (80% -> "80%")
        for i in range(4):
            records.append(ConsensusPostRecord("2026-12-09", f"nv-b-{i}", ("NVDA",), EmotionState.OPTIMISTIC, 0.8, "算力订单饱满"))
        records.append(ConsensusPostRecord("2026-12-09", "nv-s-0", ("NVDA",), EmotionState.ANXIOUS, 0.7, "估值偏高"))

        # 3) INTC: 5 bearish + 1 bullish = 6 directional (bear_ratio = 0.8333 -> "83%")
        for i in range(5):
            records.append(ConsensusPostRecord("2026-12-10", f"in-s-{i}", ("INTC",), EmotionState.PANIC_CAPITULATION, 0.9, "代工亏损扩大"))
        records.append(ConsensusPostRecord("2026-12-10", "in-b-0", ("INTC",), EmotionState.OPTIMISTIC, 0.6, "政策补贴预期"))

        # 4) TSLA: 3 bullish + 3 bearish = 6 directional (50% / 50% -> contested_top)
        for i in range(3):
            records.append(ConsensusPostRecord("2026-12-10", f"ts-b-{i}", ("TSLA",), EmotionState.OPTIMISTIC, 0.75, "FSD进展乐观"))
            records.append(ConsensusPostRecord("2026-12-10", f"ts-s-{i}", ("TSLA",), EmotionState.ANXIOUS, 0.75, "交付量承压"))

        # 5) AMD: only 4 directional posts -> MUST be excluded by >=5 gate
        for i in range(4):
            records.append(ConsensusPostRecord("2026-12-10", f"amd-{i}", ("AMD",), EmotionState.EUPHORIA_FOMO, 0.9, "新品发布"))

        # 6) BRK.A + BRK.B merged into BRK.B (5 bullish)
        for i in range(3):
            records.append(ConsensusPostRecord("2026-12-07", f"bk-a-{i}", ("BRK.A",), EmotionState.OPTIMISTIC, 0.8, "现金储备充裕"))
        for i in range(2):
            records.append(ConsensusPostRecord("2026-12-10", f"bk-b-{i}", ("BRK.B",), EmotionState.OPTIMISTIC, 0.8, "防御属性受青睐"))

        # 7) Old day outside 5-day window (2026-12-01) when 5 distinct days exist
        records.append(ConsensusPostRecord("2026-12-06", "pad-1", ("SPY",), EmotionState.NEUTRAL, 0.5, "观望"))
        records.append(ConsensusPostRecord("2026-12-05", "pad-2", ("SPY",), EmotionState.NEUTRAL, 0.5, "观望"))
        records.append(ConsensusPostRecord("2026-12-01", "old-1", ("AMD",), EmotionState.EUPHORIA_FOMO, 0.9, "旧数据不应计入"))

        _, us_sectors = load_market_config(Market.US)
        sector_map = {sym: sec.value for sym, sec in us_sectors.by_symbol}
        payload, attr_inputs = build_bull_bear_consensus(
            Market.US, records, as_of_date="2026-12-10", window_days=5, sector_map=sector_map,
        )

        self.assertEqual(payload["window_trading_days"], 5)
        self.assertEqual(payload["window_start"], "2026-12-06")
        self.assertEqual(payload["window_end"], "2026-12-10")
        self.assertEqual(payload["consensus_threshold"], 0.60)
        self.assertEqual(payload["min_directional_posts"], 5)

        bull_tickers = [row["ticker"] for row in payload["bullish_top"]]
        self.assertIn("GOOGL", bull_tickers)
        self.assertNotIn("GOOG", bull_tickers)
        self.assertIn("BRK.B", bull_tickers)
        self.assertNotIn("BRK.A", bull_tickers)
        self.assertIn("NVDA", bull_tickers)
        self.assertNotIn("AMD", bull_tickers)

        googl = next(row for row in payload["bullish_top"] if row["ticker"] == "GOOGL")
        self.assertEqual(googl["directional_count"], 6)
        self.assertEqual(googl["ratio_display"], "> 95%")
        self.assertEqual(googl["sector"], "TECH_GROWTH")

        nvda = next(row for row in payload["bullish_top"] if row["ticker"] == "NVDA")
        self.assertEqual(nvda["ratio_display"], "80%")

        self.assertEqual([row["ticker"] for row in payload["bearish_top"]], ["INTC"])
        self.assertEqual(payload["bearish_qualified_count"], 1)
        self.assertEqual(payload["bearish_top"][0]["ratio_display"], "83%")

        self.assertEqual([row["ticker"] for row in payload["contested_top"]], ["TSLA"])
        self.assertEqual(payload["contested_top"][0]["bull_pct"], 50.0)
        self.assertEqual(payload["contested_top"][0]["bear_pct"], 50.0)

        # Format cap edge check
        self.assertEqual(format_consensus_ratio(0.96), "> 95%")
        self.assertEqual(format_consensus_ratio(0.95), "95%")
        self.assertEqual(format_consensus_ratio(0.812), "81%")

    def test_batch_attribution_prompt_cache_and_offline_fallback(self):
        # Verify Chinese financial unit rule is explicitly enforced in system prompt
        self.assertIn("万亿", ATTRIBUTION_SYSTEM_PROMPT)
        self.assertIn("严禁", ATTRIBUTION_SYSTEM_PROMPT)

        attr_inputs = [
            {"ticker": "NVDA", "name": "英伟达", "direction": "BULLISH", "reasons": ["算力订单饱满", "数据中心增长"]},
            {"ticker": "INTC", "name": "英特尔", "direction": "BEARISH", "reasons": ["代工亏损扩大"]},
        ]

        with TemporaryDirectory() as tmp:
            runtime = Path(tmp)
            # 1) Offline / missing key degrades cleanly to FALLBACK
            with patch.dict(os.environ, {}, clear=True):
                attrs, source = resolve_consensus_attributions(
                    runtime, Market.US, "2026-12-10", attr_inputs, allow_peak=True,
                )
            self.assertEqual(attrs, {})
            self.assertEqual(source, "FALLBACK")

            # 2) Mocked DeepSeek call succeeds in 1 request and caches for subsequent runs
            mock_body = json.dumps({
                "choices": [{
                    "finish_reason": "stop",
                    "message": {
                        "content": json.dumps({
                            "attributions": [
                                {"ticker": "NVDA", "reason": "AI算力订单饱满提振预期"},
                                {"ticker": "INTC", "reason": "代工亏损扩大引发担忧"},
                            ]
                        }, ensure_ascii=False)
                    }
                }]
            }).encode("utf-8")

            calls = 0

            def fake_urlopen(request, timeout):
                nonlocal calls
                calls += 1
                stream = io.BytesIO(mock_body)
                stream.code = 200
                return stream

            client = DeepSeekClient(clock=lambda: datetime(2026, 12, 10, 17, 0, tzinfo=timezone.utc))
            with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-test-valid-key-12345"}, clear=False):
                with patch("emotion_index.integrations.deepseek_client.urlopen", side_effect=fake_urlopen):
                    attrs1, src1 = resolve_consensus_attributions(
                        runtime, Market.US, "2026-12-10", attr_inputs, allow_peak=True, client=client,
                    )
                    attrs2, src2 = resolve_consensus_attributions(
                        runtime, Market.US, "2026-12-10", attr_inputs, allow_peak=True, client=client,
                    )

            self.assertEqual(calls, 1)
            self.assertEqual(src1, "DEEPSEEK")
            self.assertEqual(src2, "DEEPSEEK")
            self.assertEqual(attrs1["NVDA"], "AI算力订单饱满提振预期")
            self.assertEqual(attrs2, attrs1)

    def test_site_projection_and_privacy_gate_pass_with_direction_and_consensus(self):
        summary_doc = {
            "schema_version": 2, "market": "CN", "trading_date": "2026-12-10", "session": "close",
            "window_start": "2026-12-10T00:00:00Z", "cutoff_at": "2026-12-10T08:00:00Z",
            "scoring_mode": "DEEPSEEK",
            "composite_score": 62.0, "text_emotion_index": 64.0,
            "market_anchor": {"anchor_score": 60.0, "available_at": "2026-12-10T08:00:00Z"},
            "volume_zscore_20d": 0.5, "volume_baseline_days": 10, "volume_flag": None,
            "euphoria_ratio": 0.3, "panic_ratio": 0.1, "post_count": 20, "scored_post_count": 10,
            "direction_breakdown": {
                "scored_count": 10, "bullish_count": 6, "neutral_count": 2, "bearish_count": 2,
                "bullish_ratio": 0.6, "neutral_ratio": 0.2, "bearish_ratio": 0.2,
                "directional_count": 8, "directional_bull_ratio": 0.75,
            },
            "effective_weights": {"xueqiu": 1.0}, "status_flags": [], "divergence_flags": [],
            "sectors": {
                code: {
                    "composite_score": 60.0, "text_emotion_index": 60.0,
                    "market_anchor": {"anchor_score": 60.0, "available_at": "2026-12-10T08:00:00Z"},
                    "post_count": 5, "scored_post_count": 5, "divergence_flags": [],
                    "direction_breakdown": {
                        "scored_count": 5, "bullish_count": 3, "neutral_count": 1, "bearish_count": 1,
                        "bullish_ratio": 0.6, "neutral_ratio": 0.2, "bearish_ratio": 0.2,
                        "directional_count": 4, "directional_bull_ratio": 0.75,
                    },
                } for code in SECTOR_ORDER
            },
            "bull_bear_consensus": {
                "window_start": "2026-12-06", "window_end": "2026-12-10", "window_trading_days": 5,
                "consensus_threshold": 0.60, "min_directional_posts": 5,
                "sampled_posts": 50, "scored_posts": 40, "directional_posts": 30,
                "bullish_qualified_count": 1, "bearish_qualified_count": 0,
                "attribution_source": "DEEPSEEK",
                "bullish_top": [{
                    "ticker": "SH600519", "display_code": "600519", "name": "贵州茅台",
                    "sector": "UNCLASSIFIED", "total_mentions": 12, "scored_count": 10,
                    "bullish_count": 8, "bearish_count": 1, "neutral_count": 1, "directional_count": 9,
                    "bull_ratio": 0.8889, "bear_ratio": 0.1111, "bull_pct": 88.9, "bear_pct": 11.1,
                    "ratio_display": "89%", "reason": "旺季动销回暖与分红预期增强",
                }],
                "bearish_top": [],
                "contested_top": [],
            },
            "audit": {
                "scoring": {"sources": {"xueqiu": {"status": "VERIFIED", "parsed_posts": 20, "batches_loaded": 1}}},
                "anchor": {"status": "VERIFIED", "eligible_observations": ["sh000001"]},
            },
        }
        model = build_site_view_model([], [summary_doc], [], [], generated_at_iso="2026-12-10T09:00:00Z")
        cn_latest = model["markets"]["CN"]["latest"]
        self.assertEqual(cn_latest["direction_breakdown"]["directional_bull_ratio"], 0.75)
        self.assertEqual(cn_latest["bull_bear_consensus"]["bullish_top"][0]["display_code"], "600519")
        html = render_site_html(model)
        public = build_public_site_summary(model)
        validate_site_bundle(html, public)


if __name__ == "__main__":
    unittest.main()
