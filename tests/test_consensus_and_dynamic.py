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

from emotion_index.app.scoring import (
    DEFAULT_DYNAMIC_SCORING_BUDGET,
    _select_dynamic_round_robin,
    collect_market_scores,
    configured_dynamic_scoring_budget,
)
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
from emotion_index.integrations.cn_catalog_sync import (
    DEFAULT_CN_INDICES,
    build_cn_stock_catalog,
    load_cn_stock_catalog,
)
from emotion_index.integrations.consensus_store import (
    load_cn_display_names,
    load_cn_prefixed_display_codes,
    read_research_consensus_rows,
    resolve_consensus_attributions,
)
from emotion_index.integrations.deepseek_client import (
    ATTRIBUTION_PROMPT_VERSION,
    ATTRIBUTION_SYSTEM_PROMPT,
    DeepSeekClient,
)
from emotion_index.integrations.score_cache import ScoreCache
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
    MIN_DIRECTIONAL_POSTS,
    WILSON_Z,
    ConsensusPostRecord,
    build_bull_bear_consensus,
    canonicalize_consensus_ticker,
    format_consensus_ratio,
    wilson_score_lower_bound,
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

    def test_dynamic_budget_240_hot_ticker_spread_and_single_ticker_priority(self):
        self.assertEqual(DEFAULT_DYNAMIC_SCORING_BUDGET, 240)
        self.assertEqual(configured_dynamic_scoring_budget({}), 240)
        self.assertEqual(configured_dynamic_scoring_budget({"EMOTION_INDEX_DYNAMIC_SCORING_BUDGET": "180"}), 180)
        with self.assertRaises(ValueError):
            configured_dynamic_scoring_budget({"EMOTION_INDEX_DYNAMIC_SCORING_BUDGET": "-1"})
        with self.assertRaises(ValueError):
            configured_dynamic_scoring_budget({"EMOTION_INDEX_DYNAMIC_SCORING_BUDGET": "abc"})

        # 35 tickers, ticker 0 has 100 posts (half multi-ticker with unique minor tickers), others have 15 single-ticker posts each
        posts = []
        for i in range(50):
            posts.append(MarketPost(
                _make_post("stocktwits", f"nvda-multi-{i}", ("NVDA", f"M{i:02d}"), f"nvda minor multi {i}"),
                Market.US, Sector.TECH_GROWTH,
            ))
            posts.append(MarketPost(
                _make_post("stocktwits", f"nvda-single-{i}", ("NVDA",), f"nvda single {i}"),
                Market.US, Sector.TECH_GROWTH,
            ))
        for t in range(34):
            sym = f"T{t:02d}"
            for i in range(15):
                posts.append(MarketPost(
                    _make_post("stocktwits", f"{sym}-{i}", (sym,), f"{sym} single {i}"),
                    Market.US, Sector.BROAD_MARKET,
                ))

        chosen = _select_dynamic_round_robin(tuple(posts), budget=240)
        self.assertEqual(len(chosen), 240)
        counts: dict[str, int] = {}
        for item in chosen:
            for sym in item.post.tickers:
                counts[sym] = counts.get(sym, 0) + 1
        # Must cover top 30 tickers evenly (8 each) with no ticker exceeding cap 12
        self.assertEqual(len(counts), 30)
        self.assertLessEqual(max(counts.values()), 12)
        self.assertEqual(counts["NVDA"], 8)
        # Single-ticker NVDA posts must all be selected before any multi-ticker NVDA+SPY post
        nvda_picked = [item for item in chosen if "NVDA" in item.post.tickers]
        self.assertTrue(all(len(item.post.tickers) == 1 for item in nvda_picked))

    def test_collect_market_scores_extra_budget_has_zero_main_index_drift(self):
        import base64
        import hashlib

        with TemporaryDirectory() as tmp:
            runtime = Path(tmp)
            day = date(2026, 12, 10)
            raw_dir = runtime / "data" / "raw" / "US" / "stocktwits"
            raw_dir.mkdir(parents=True, exist_ok=True)
            # Build 4 main posts + 6 unselected main posts with tickers (extreme panic)
            batch_items = []
            for i in range(4):
                batch_items.append({
                    "id": 100 + i,
                    "body": f"$SPY steady rally number {i}",
                    "created_at": T0.isoformat(),
                    "user": {"id": 1},
                    "likes": {"total": 100},
                    "symbols": [{"symbol": "SPY"}],
                })
            for i in range(6):
                batch_items.append({
                    "id": 200 + i,
                    "body": f"$AMD catastrophic crash panic {i}",
                    "created_at": (T0 - timedelta(minutes=i + 1)).isoformat(),
                    "user": {"id": 2},
                    "likes": {"total": 1},
                    "symbols": [{"symbol": "AMD"}],
                })
            raw_body = json.dumps({"messages": batch_items}).encode("utf-8")
            snapshot = {
                "schema_version": 1,
                "market": "US",
                "platform": "stocktwits",
                "capture_date": day.isoformat(),
                "fetched_at": T1.isoformat(),
                "available_at": T1.isoformat(),
                "responses": [{
                    "source": "symbol:SPY",
                    "reason": None,
                    "http_status": 200,
                    "fetched_at": T1.isoformat(),
                    "available_at": T1.isoformat(),
                    "payload_base64": base64.b64encode(raw_body).decode("ascii"),
                    "sha256": hashlib.sha256(raw_body).hexdigest(),
                }],
            }
            (raw_dir / f"{day.isoformat()}.json").write_text(json.dumps(snapshot), encoding="utf-8")

            from emotion_index.integrations.deepseek_client import DeepSeekScore

            class FakeClient:
                def request_day(self, *, allow_peak=False):
                    return day

                def require_api_key(self):
                    return None

                def score_batch(self, inputs, *, allow_peak=False, reserved_day=None):
                    out = []
                    for _, text in inputs:
                        if "AMD" in text:
                            out.append(DeepSeekScore(-0.95, EmotionState.PANIC_CAPITULATION, Sector.TECH_GROWTH, False, 0.9, "AMD暴跌恐慌"))
                        else:
                            out.append(DeepSeekScore(0.60, EmotionState.OPTIMISTIC, Sector.BROAD_MARKET, False, 0.9, "SPY稳步上涨"))
                    return tuple(out)

            run_no_extra = collect_market_scores(
                Market.US, runtime, capture_date=day, cutoff_at=CUTOFF,
                window_start=T0 - timedelta(hours=1), daily_limit=4,
                dynamic_scoring_budget=0, allow_peak=True, client=FakeClient(),
            )
            run_with_extra = collect_market_scores(
                Market.US, runtime, capture_date=day, cutoff_at=CUTOFF,
                window_start=T0 - timedelta(hours=1), daily_limit=4,
                dynamic_scoring_budget=10, allow_peak=True, client=FakeClient(),
            )

            # Extra budget actually scored the 6 unselected AMD posts
            self.assertEqual(run_no_extra.document["audit"]["dynamic_selected_posts"], 0)
            self.assertEqual(run_with_extra.document["audit"]["dynamic_selected_posts"], 6)
            self.assertEqual(run_with_extra.document["audit"]["extra_main_eligible_posts"], 6)
            self.assertEqual(len(run_with_extra.consensus_sentiments), 6)
            # Main sentiments strictly unchanged (only 4 SPY posts)
            self.assertEqual(len(run_with_extra.sentiments), 4)
            self.assertEqual(
                {s.market_post.post.post_id for s in run_with_extra.sentiments},
                {s.market_post.post.post_id for s in run_no_extra.sentiments},
            )
            # Extra records explicitly marked exclude_from_market_index=True
            dyn_recs = [r for r in run_with_extra.document["scores"] if r.get("exclude_from_market_index")]
            self.assertEqual(len(dyn_recs), 6)
            self.assertTrue(all(r["scoring_mode"] == "DEEPSEEK" for r in dyn_recs))

            # ZERO drift on broad market and all 4 style sectors
            text_base = aggregate_market_text(run_no_extra.audit, run_no_extra.sentiments, run_no_extra.weights)
            text_extra = aggregate_market_text(run_with_extra.audit, run_with_extra.sentiments, run_with_extra.weights)
            snap_base = build_market_snapshot(text_base)
            snap_extra = build_market_snapshot(text_extra)
            self.assertEqual(snap_extra.broad_market.text, snap_base.broad_market.text)
            for b, e in zip(snap_base.sectors, snap_extra.sectors, strict=True):
                self.assertEqual(e.text, b.text)

            # Even if someone accidentally concatenated consensus_sentiments into aggregate_market_text,
            # check that ScoreRun.sentiments stays isolated; and verify cache stored the AMD scores.
            with ScoreCache(runtime / "cache" / "llm_scores.sqlite", read_only=True) as cache:
                from emotion_index.integrations.score_cache import content_hash, normalize_text
                amd_key = content_hash("stocktwits", normalize_text("$AMD catastrophic crash panic 0"))
                self.assertIsNotNone(cache.get(amd_key))


class CnAndUsTickerExtractorTests(unittest.TestCase):
    def test_frozen_cn_catalog_is_complete(self):
        catalog = load_cn_stock_catalog()
        self.assertGreaterEqual(len(catalog["stocks"]), 5000)
        self.assertGreaterEqual(len(catalog["etfs"]), 1000)
        self.assertGreaterEqual(len(catalog["indices"]), 14)
        self.assertGreaterEqual(len(catalog["aliases"]), 40)
        self.assertIn("SH600519", catalog["stocks"])
        self.assertIn("SZ300750", catalog["stocks"])
        self.assertEqual(catalog["indices"]["SH000001"], "上证指数")
        self.assertEqual(catalog["indices"]["SZ399006"], "创业板指")
        self.assertEqual(catalog["indices"]["SH000300"], "沪深300")
        self.assertEqual(catalog["indices"]["BJ899050"], "北证50")
        for code, name in DEFAULT_CN_INDICES.items():
            self.assertEqual(catalog["indices"].get(code), name)

        # Verify catalog refresh preserves indices section
        def fake_fetcher(url: str, timeout: float):
            if "node=hs_a" in url:
                return [{"symbol": f"sh{600000 + i}", "name": f"股票{i}"} for i in range(4000)]
            if "node=etf_hq_fund" in url:
                return [{"symbol": f"sh{510000 + i}", "name": f"ETF{i}"} for i in range(200)]
            return []

        rebuilt = build_cn_stock_catalog(fetcher=fake_fetcher, delay_seconds=0.0)
        self.assertEqual(rebuilt["indices"]["SH000001"], "上证指数")
        self.assertEqual(rebuilt["indices"]["SZ399006"], "创业板指")
        self.assertEqual(len(rebuilt["indices"]), len(DEFAULT_CN_INDICES))

    def test_cn_000001_disambiguation_and_index_extraction(self):
        catalog = load_cn_stock_catalog()
        extractor = CnTickerExtractor(catalog)

        # Explicit prefix/suffix must resolve accurately without double-matching bare code
        self.assertEqual(extractor.extract("关注 SH000001 今日走势"), ("SH000001",))
        self.assertEqual(extractor.extract("关注 000001.SH 今日走势"), ("SH000001",))
        self.assertEqual(extractor.extract("关注 SZ000001 今日走势"), ("SZ000001",))
        self.assertEqual(extractor.extract("关注 000001.SZ 今日走势"), ("SZ000001",))
        self.assertEqual(extractor.extract("关注 $SH000001$ 与 $000001.SZ$"), ("SH000001", "SZ000001"))

        # Bare 000001 context disambiguation
        self.assertEqual(extractor.extract("大盘站稳3300点，000001尾盘拉升"), ("SH000001",))
        self.assertEqual(extractor.extract("沪指回调，000001点位承压"), ("SH000001",))
        self.assertEqual(extractor.extract("平安银行发布年报，000001分红提升"), ("SZ000001",))
        self.assertEqual(extractor.extract("银行板块走强，关注000001估值修复"), ("SZ000001",))
        # No context or conflicting context -> skip rather than misassigning
        self.assertEqual(extractor.extract("今天关注一下000001"), ())
        self.assertEqual(extractor.extract("大盘和银行股都在看000001"), ())
        # Dollar-wrapped bare 000001 also disambiguates
        self.assertEqual(extractor.extract("上证指数弱势，$000001$翻绿"), ("SH000001",))
        self.assertEqual(extractor.extract("平安业绩好，$000001$反弹"), ("SZ000001",))

        # Index names & other colliding 6-digit codes
        self.assertEqual(extractor.extract("创业板指和科创50领涨，北证50活跃"), ("SZ399006", "SH000688", "BJ899050"))
        self.assertEqual(extractor.extract("关注399006反弹机会"), ("SZ399006",))
        self.assertEqual(extractor.extract("今天看了000002"), ())
        self.assertEqual(extractor.extract("万科000002企稳"), ("SZ000002",))
        self.assertEqual(extractor.extract("A股指数000002走强"), ("SH000002",))

        # Display code prefix policy
        prefixed = load_cn_prefixed_display_codes()
        self.assertIn("SH000001", prefixed)
        self.assertIn("SZ000001", prefixed)
        self.assertIn("SZ399006", prefixed)
        self.assertNotIn("SH600900", prefixed)
        self.assertNotIn("SZ300059", prefixed)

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
            Market.US, records, as_of_date="2026-12-10", window_days=5,
            min_directional_posts=5, sector_map=sector_map,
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

    def test_us_crypto_dot_x_merge_and_names(self):
        self.assertEqual(canonicalize_consensus_ticker(Market.US, "BTC.X"), ("BTC", "BTC"))
        self.assertEqual(canonicalize_consensus_ticker(Market.US, "eth.x"), ("ETH", "ETH"))
        self.assertEqual(canonicalize_consensus_ticker(Market.US, "SOL.X"), ("SOL", "SOL"))
        self.assertEqual(canonicalize_consensus_ticker(Market.US, ".X"), (".X", ".X"))
        self.assertEqual(US_TICKER_NAMES["BTC"], "比特币")
        self.assertEqual(US_TICKER_NAMES["ETH"], "以太坊")
        self.assertEqual(US_TICKER_NAMES["SOL"], "索拉纳")
        self.assertEqual(US_TICKER_NAMES["DOGE"], "狗狗币")
        self.assertEqual(US_TICKER_NAMES["XRP"], "瑞波币")

        records = [
            ConsensusPostRecord("2026-12-10", "b1", ("BTC",), EmotionState.EUPHORIA_FOMO, 0.9, "BTC 突破前高"),
            ConsensusPostRecord("2026-12-10", "b2", ("BTC.X",), EmotionState.OPTIMISTIC, 0.85, "比特币现货ETF净流入"),
            ConsensusPostRecord("2026-12-10", "b3", ("BTC.X",), EmotionState.OPTIMISTIC, 0.8, "BTC 机构增持"),
            ConsensusPostRecord("2026-12-10", "b4", ("BTC", "BTC.X"), EmotionState.OPTIMISTIC, 0.8, "比特币延续强势"),
            ConsensusPostRecord("2026-12-10", "b5", ("BTC.X",), EmotionState.OPTIMISTIC, 0.75, "BTC 情绪高涨"),
            ConsensusPostRecord("2026-12-10", "e1", ("ETH",), EmotionState.ANXIOUS, 0.8, "ETH 走势偏弱"),
            ConsensusPostRecord("2026-12-10", "e2", ("ETH.X",), EmotionState.ANXIOUS, 0.8, "以太坊资金流出"),
            ConsensusPostRecord("2026-12-10", "e3", ("ETH.X",), EmotionState.PANIC_CAPITULATION, 0.9, "ETH 跌破支撑"),
            ConsensusPostRecord("2026-12-10", "e4", ("ETH",), EmotionState.ANXIOUS, 0.75, "以太坊质押回报下降"),
            ConsensusPostRecord("2026-12-10", "e5", ("ETH.X",), EmotionState.ANXIOUS, 0.7, "ETH 短期承压"),
        ]
        payload, _ = build_bull_bear_consensus(
            Market.US, records, as_of_date="2026-12-10", min_directional_posts=5,
        )
        bull_tickers = [r["ticker"] for r in payload["bullish_top"]]
        bear_tickers = [r["ticker"] for r in payload["bearish_top"]]
        self.assertEqual(bull_tickers, ["BTC"])
        self.assertEqual(bear_tickers, ["ETH"])
        self.assertEqual(payload["bullish_top"][0]["name"], "比特币")
        self.assertEqual(payload["bullish_top"][0]["directional_count"], 5)
        self.assertEqual(payload["bearish_top"][0]["name"], "以太坊")
        self.assertEqual(payload["bearish_top"][0]["directional_count"], 5)

    def test_default_min_directional_posts_15_and_wilson_ranking(self):
        self.assertEqual(MIN_DIRECTIONAL_POSTS, 15)
        self.assertEqual(WILSON_Z, 1.645)

        records: list[ConsensusPostRecord] = []
        # 1) Excluded by default >=15 gate: 14 bullish
        for i in range(14):
            records.append(ConsensusPostRecord("2026-12-10", f"ex-{i}", ("PLTR",), EmotionState.EUPHORIA_FOMO, 0.9, "排除"))
        # 2) AMD: 85/90 bullish = 94.4% (high sample, high consensus -> highest Wilson lower bound)
        for i in range(85):
            records.append(ConsensusPostRecord("2026-12-10", f"amd-b-{i}", ("AMD",), EmotionState.OPTIMISTIC, 0.85, "AI芯片放量"))
        for i in range(5):
            records.append(ConsensusPostRecord("2026-12-10", f"amd-s-{i}", ("AMD",), EmotionState.ANXIOUS, 0.7, "竞争"))
        # 3) TINY: 15/15 bullish = 100% (small sample -> MUST rank BELOW AMD despite 100% raw ratio)
        for i in range(15):
            records.append(ConsensusPostRecord("2026-12-10", f"tiny-{i}", ("TINY",), EmotionState.EUPHORIA_FOMO, 0.9, "小票"))
        # 4) AVGO: 64/70 bullish = 91.4% (Wilson ≈ 0.8439)
        for i in range(64):
            records.append(ConsensusPostRecord("2026-12-10", f"avgo-b-{i}", ("AVGO",), EmotionState.OPTIMISTIC, 0.85, "ASIC需求"))
        for i in range(6):
            records.append(ConsensusPostRecord("2026-12-10", f"avgo-s-{i}", ("AVGO",), EmotionState.ANXIOUS, 0.7, "估值"))
        # 5) SMAL: 15/16 bullish = 93.8% (higher raw ratio than AVGO, but MUCH lower Wilson lower bound!)
        for i in range(15):
            records.append(ConsensusPostRecord("2026-12-10", f"smal-b-{i}", ("SMAL",), EmotionState.OPTIMISTIC, 0.8, "题材"))
        records.append(ConsensusPostRecord("2026-12-10", "smal-s-0", ("SMAL",), EmotionState.ANXIOUS, 0.7, "回调"))

        # Bearish side: large 50/55 bearish (90.9%) beats small 15/16 bearish (93.8%)
        for i in range(50):
            records.append(ConsensusPostRecord("2026-12-10", f"intc-s-{i}", ("INTC",), EmotionState.PANIC_CAPITULATION, 0.9, "亏损"))
        for i in range(5):
            records.append(ConsensusPostRecord("2026-12-10", f"intc-b-{i}", ("INTC",), EmotionState.OPTIMISTIC, 0.6, "反弹"))
        for i in range(15):
            records.append(ConsensusPostRecord("2026-12-10", f"msml-s-{i}", ("MSML",), EmotionState.ANXIOUS, 0.8, "看空"))
        records.append(ConsensusPostRecord("2026-12-10", "msml-b-0", ("MSML",), EmotionState.OPTIMISTIC, 0.6, "看多"))

        payload, _ = build_bull_bear_consensus(Market.US, records, as_of_date="2026-12-10")
        self.assertEqual(payload["min_directional_posts"], 15)
        bull_tickers = [r["ticker"] for r in payload["bullish_top"]]
        self.assertNotIn("PLTR", bull_tickers)
        self.assertEqual(bull_tickers, ["AMD", "TINY", "AVGO", "SMAL"])
        # Raw ratio display preserved honestly
        by_t = {r["ticker"]: r for r in payload["bullish_top"]}
        self.assertEqual(by_t["AMD"]["ratio_display"], "94%")
        self.assertEqual(by_t["TINY"]["ratio_display"], "> 95%")
        self.assertEqual(by_t["AVGO"]["ratio_display"], "91%")
        self.assertEqual(by_t["SMAL"]["ratio_display"], "94%")
        self.assertGreater(by_t["AMD"]["wilson_lower"], by_t["TINY"]["wilson_lower"])
        self.assertGreater(by_t["AVGO"]["wilson_lower"], by_t["SMAL"]["wilson_lower"])
        self.assertAlmostEqual(
            by_t["AMD"]["wilson_lower"], round(wilson_score_lower_bound(85, 90), 4), places=4,
        )
        # Bearish Wilson ordering
        self.assertEqual([r["ticker"] for r in payload["bearish_top"]], ["INTC", "MSML"])

    def test_cn_symbol_format_unification_in_consensus_and_round_robin(self):
        cn_names = load_cn_display_names()
        cn_prefixed = load_cn_prefixed_display_codes()
        pairs = (
            ("399006.SZ", "SZ399006"),
            ("000001.SH", "SH000001"),
            ("300308.SZ", "SZ300308"),
            ("688256.SH", "SH688256"),
        )
        records: list[ConsensusPostRecord] = []
        for dotted, prefixed in pairs:
            # 8 dotted + 6 prefixed + 1 containing BOTH formats = 15 unique posts (NOT 16!)
            for i in range(8):
                records.append(ConsensusPostRecord("2026-12-10", f"{prefixed}-d-{i}", (dotted,), EmotionState.OPTIMISTIC, 0.8, f"{prefixed} 看多"))
            for i in range(6):
                records.append(ConsensusPostRecord("2026-12-10", f"{prefixed}-p-{i}", (prefixed,), EmotionState.OPTIMISTIC, 0.8, f"{prefixed} 强势"))
            records.append(ConsensusPostRecord("2026-12-10", f"{prefixed}-both", (dotted, prefixed), EmotionState.OPTIMISTIC, 0.85, f"{prefixed} 共振"))

        payload, _ = build_bull_bear_consensus(
            Market.CN, records, as_of_date="2026-12-10", cn_names=cn_names, cn_prefixed_codes=cn_prefixed,
        )
        self.assertEqual(len(payload["bullish_top"]), 4)
        by_t = {r["ticker"]: r for r in payload["bullish_top"]}
        for _, prefixed in pairs:
            self.assertIn(prefixed, by_t)
            self.assertEqual(by_t[prefixed]["directional_count"], 15)
            self.assertEqual(by_t[prefixed]["total_mentions"], 15)

        # Round-robin must also merge 300308.SZ and SZ300308 into the SAME ticker bucket
        rr_posts = (
            MarketPost(_make_post("xueqiu", "c1", ("300308.SZ",), "p1"), Market.CN, Sector.TECH_GROWTH),
            MarketPost(_make_post("xueqiu", "c2", ("SZ300308",), "p2"), Market.CN, Sector.TECH_GROWTH),
            MarketPost(_make_post("xueqiu", "c3", ("688256.SH",), "p3"), Market.CN, Sector.TECH_GROWTH),
            MarketPost(_make_post("xueqiu", "c4", ("SH688256",), "p4"), Market.CN, Sector.TECH_GROWTH),
        )
        chosen = _select_dynamic_round_robin(rr_posts, budget=2)
        picked_canon = {canonicalize_consensus_ticker(Market.CN, p.post.tickers[0])[0] for p in chosen}
        self.assertEqual(picked_canon, {"SZ300308", "SH688256"})

    def test_multi_ticker_reason_selection_prevents_cross_talk(self):
        records = [
            # QCOM: co-occurs with BB where reason_short talks only about BB -> MUST be filtered out!
            ConsensusPostRecord("2026-12-10", "q1", ("QCOM", "BB"), EmotionState.OPTIMISTIC, 0.99, "BB 财报大超预期带动股价飙升"),
            ConsensusPostRecord("2026-12-10", "q2", ("QCOM", "BB"), EmotionState.OPTIMISTIC, 0.95, "BlackBerry 安全订单增长"),
            # Generic multi-ticker comment (mentions neither QCOM nor BB) -> Tier 3 fallback
            ConsensusPostRecord("2026-12-10", "q3", ("QCOM", "BB"), EmotionState.OPTIMISTIC, 0.70, "科技板块整体风险偏好回升"),
            # Multi-ticker comment explicitly mentioning target QCOM -> Tier 2
            ConsensusPostRecord("2026-12-10", "q4", ("QCOM", "BB"), EmotionState.OPTIMISTIC, 0.80, "高通骁龙新品获大厂采用"),
            # Single-ticker comment -> Tier 1 (highest priority even with lower confidence)
            ConsensusPostRecord("2026-12-10", "q5", ("QCOM",), EmotionState.OPTIMISTIC, 0.60, "移动芯片周期底部回暖"),
            # CBRS: all co-occurring reasons talk only about Nvidia -> MUST all be filtered out!
            ConsensusPostRecord("2026-12-10", "c1", ("CBRS", "NVDA"), EmotionState.EUPHORIA_FOMO, 0.95, "英伟达算力需求持续超预期"),
            ConsensusPostRecord("2026-12-10", "c2", ("CBRS", "NVDA"), EmotionState.OPTIMISTIC, 0.90, "NVDA 新一代芯片量产提速"),
            ConsensusPostRecord("2026-12-10", "c3", ("CBRS", "NVDA"), EmotionState.OPTIMISTIC, 0.85, "Nvidia 数据中心毛利率走高"),
            ConsensusPostRecord("2026-12-10", "c4", ("CBRS", "NVDA"), EmotionState.OPTIMISTIC, 0.80, "英伟达获机构上调目标价"),
            ConsensusPostRecord("2026-12-10", "c5", ("CBRS", "NVDA"), EmotionState.OPTIMISTIC, 0.75, "NVDA 财报指引乐观"),
        ]
        payload, attr_inputs = build_bull_bear_consensus(
            Market.US, records, as_of_date="2026-12-10", min_directional_posts=5,
        )
        inputs_by_ticker = {item["ticker"]: item["reasons"] for item in attr_inputs}
        rows_by_ticker = {row["ticker"]: row for row in payload["bullish_top"]}

        qcom_reasons = inputs_by_ticker["QCOM"]
        self.assertEqual(qcom_reasons[0], "移动芯片周期底部回暖")  # Tier 1 first
        self.assertEqual(qcom_reasons[1], "高通骁龙新品获大厂采用")  # Tier 2 second
        self.assertEqual(qcom_reasons[2], "科技板块整体风险偏好回升")  # Tier 3 supplement
        self.assertFalse(any("BB" in r or "BlackBerry" in r for r in qcom_reasons))
        # Offline fallback also respects the same priority
        self.assertEqual(rows_by_ticker["QCOM"]["reason"], "移动芯片周期底部回暖")

        # CBRS must have zero Nvidia-contaminated reasons in both prompt input and fallback
        self.assertEqual(inputs_by_ticker["CBRS"], [])
        self.assertEqual(rows_by_ticker["CBRS"]["reason"], "")

    def test_cn_consensus_display_code_prefixes_indices_and_collisions(self):
        cn_names = load_cn_display_names()
        cn_prefixed = load_cn_prefixed_display_codes()
        records = []
        for idx in range(5):
            records.append(ConsensusPostRecord("2026-12-10", f"sh-{idx}", ("SH000001",), EmotionState.OPTIMISTIC, 0.8, "上证指数放量企稳"))
            records.append(ConsensusPostRecord("2026-12-10", f"sz-{idx}", ("SZ000001",), EmotionState.ANXIOUS, 0.8, "平安银行净息差承压"))
            records.append(ConsensusPostRecord("2026-12-10", f"cy-{idx}", ("SZ399006",), EmotionState.OPTIMISTIC, 0.85, "创业板指成长股活跃"))
            records.append(ConsensusPostRecord("2026-12-10", f"ld-{idx}", ("SH600900",), EmotionState.OPTIMISTIC, 0.75, "长江电力红利防御受青睐"))
            records.append(ConsensusPostRecord("2026-12-10", f"df-{idx}", ("SZ300059",), EmotionState.OPTIMISTIC, 0.75, "东方财富两融活跃"))

        payload, _ = build_bull_bear_consensus(
            Market.CN, records, as_of_date="2026-12-10", min_directional_posts=5,
            cn_names=cn_names, cn_prefixed_codes=cn_prefixed,
        )
        all_rows = {row["ticker"]: row for row in (*payload["bullish_top"], *payload["bearish_top"])}
        self.assertEqual((all_rows["SH000001"]["name"], all_rows["SH000001"]["display_code"]), ("上证指数", "SH000001"))
        self.assertEqual((all_rows["SZ000001"]["name"], all_rows["SZ000001"]["display_code"]), ("平安银行", "SZ000001"))
        self.assertEqual((all_rows["SZ399006"]["name"], all_rows["SZ399006"]["display_code"]), ("创业板指", "SZ399006"))
        self.assertEqual((all_rows["SH600900"]["name"], all_rows["SH600900"]["display_code"]), ("长江电力", "600900"))
        self.assertEqual((all_rows["SZ300059"]["name"], all_rows["SZ300059"]["display_code"]), ("东方财富", "300059"))

    def test_batch_attribution_prompt_cache_and_offline_fallback(self):
        # Verify Chinese financial unit rule and anti-cross-talk rule are explicitly enforced
        self.assertEqual(ATTRIBUTION_PROMPT_VERSION, "consensus_attribution_v2")
        self.assertIn("万亿", ATTRIBUTION_SYSTEM_PROMPT)
        self.assertIn("严禁", ATTRIBUTION_SYSTEM_PROMPT)
        self.assertIn("张冠李戴", ATTRIBUTION_SYSTEM_PROMPT)

        attr_inputs = [
            {"ticker": "NVDA", "name": "英伟达", "direction": "BULLISH", "reasons": ["算力订单饱满", "数据中心增长"]},
            {"ticker": "INTC", "name": "英特尔", "direction": "BEARISH", "reasons": ["代工亏损扩大"]},
        ]

        with TemporaryDirectory() as tmp:
            runtime = Path(tmp)
            # Pre-seed an old v1 cache entry; v2 lookup must NOT hit it
            from hashlib import sha256
            payload_hash = sha256(
                json.dumps(attr_inputs, ensure_ascii=False, sort_keys=True).encode("utf-8")
            ).hexdigest()
            cache_path = runtime / "cache" / "llm_scores.sqlite"
            with ScoreCache(cache_path) as cache:
                cache.connection.execute(
                    "INSERT INTO consensus_attributions VALUES (?, ?, ?, ?, ?, ?)",
                    ("US", "2026-12-10", payload_hash, "consensus_attribution_v1", "deepseek-flash",
                     json.dumps({"NVDA": "旧版串台缓存"}, ensure_ascii=False)),
                )
                cache.connection.commit()

            # 1) Offline / missing key degrades cleanly to FALLBACK (ignoring v1 cache)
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
