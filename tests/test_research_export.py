import io
import json
import sqlite3
import unittest
from contextlib import closing, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from emotion_index.app.cli import main
from emotion_index.app.daily_report import report_market
from emotion_index.app.research_export import export_research
from emotion_index.domain.market import Market
from emotion_index.integrations.capture import _encode_response
from emotion_index.integrations.deepseek_client import DeepSeekScore
from emotion_index.integrations.gdrive_sync import sync_to_gdrive
from emotion_index.integrations.providers.http import Response
from emotion_index.integrations.score_cache import ScoreCache, content_hash

CUTOFF = datetime(2026, 11, 27, 21, tzinfo=timezone.utc)
NOW = CUTOFF + timedelta(hours=2)
DAY = CUTOFF.date()
TABLES = {"posts", "scores", "daily_summary", "market_anchors", "apewisdom_heat"}


class ResearchExportTests(unittest.TestCase):
    def setUp(self):
        temporary_root = Path(".runtime/tmp")
        temporary_root.mkdir(parents=True, exist_ok=True)
        self.runtime = Path(self.enterContext(TemporaryDirectory(dir=temporary_root)))
        self.cache_path = self.runtime / "cache/llm_scores.sqlite"
        self.enterContext(patch("socket.create_connection", side_effect=AssertionError("Unexpected network")))
        for module in ("research_export", "scoring", "daily_report"):
            self.enterContext(patch(f"emotion_index.app.{module}.utc_now", return_value=NOW))
        self.network = self.enterContext(patch(
            "emotion_index.integrations.deepseek_client.urlopen", side_effect=AssertionError("Unexpected paid request"),
        ))

    def freeze(self, platform, source, stamp, payload, *, legacy=False, provenance=None, market=Market.US):
        day = stamp.date().isoformat()
        clock = stamp.isoformat()
        parent = self.runtime / "data/raw" / market.value / platform
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        response = _encode_response(Response(source, body=body, fetched_at=stamp, http_status=200))
        document = {"schema_version": 1, "market": market.value, "platform": platform, "capture_date": day,
                    "fetched_at": clock, "available_at": clock, "responses": [response]}
        path = parent / f"{day}.json"
        if not legacy:
            batch_id = f"{stamp:%H%M%SZ}_00000000"
            path = parent / day / f"{batch_id}.json"
            document.update(schema_version=2, batch_id=batch_id)
        if provenance:
            document["provenance"] = provenance
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(document), encoding="utf-8")
        return path

    def post(self, identifier, text, likes):
        return {"id": identifier, "body": text, "created_at": (CUTOFF - timedelta(hours=22)).isoformat(),
                "likes": {"total": likes}, "entities": {"sentiment": {"basic": "Bullish"}}}

    def test_all_tables_include_unscored_posts_and_refresh_without_writing_live_inputs(self):
        first = self.post("scored", "Bullish on $SMH", 100)
        first["created_at"] = (CUTOFF - timedelta(days=1)).isoformat()
        unscored = self.post("unscored", "Broad market looks good", 1)
        unscored["symbols"] = [{"symbol": "SPY"}]
        stale = self.post("stale", "Last year's market news", 1)
        stale["created_at"] = (CUTOFF - timedelta(days=1, seconds=1)).isoformat()
        self.freeze("stocktwits", "SMH", CUTOFF - timedelta(hours=21),
                    {"messages": [first, unscored, stale]}, legacy=True)
        self.freeze("stocktwits", "SMH", CUTOFF - timedelta(minutes=10),
                    {"messages": [self.post("scored", "Edited after first capture", 200),
                                  self.post("stale", "Edited to look current", 1)]})
        self.freeze("stocktwits", "SMH", CUTOFF + timedelta(minutes=10),
                    {"messages": [self.post("late", "Late capture", 500)]})
        self.freeze("stocktwits", "SMH", CUTOFF - timedelta(minutes=5),
                    {"messages": [self.post("backfilled", "Historical capture", 1000)]},
                    provenance="POST_HOC_UNVERIFIED")
        self.freeze("us_anchor", "yahoo:SPY", CUTOFF - timedelta(minutes=5), {"chart": {"result": [{
            "timestamp": [int((CUTOFF - timedelta(hours=6)).timestamp())],
            "indicators": {"quote": [{"close": [612.5], "volume": [2000]}]},
        }]}})
        self.freeze("apewisdom", "page:1", CUTOFF - timedelta(minutes=5), {"results": [
            {"ticker": "SMH", "name": "Semiconductors", "rank": 2, "mentions": 14, "upvotes": 3,
             "rank_24h_ago": 4, "mentions_24h_ago": 8},
        ]})
        key = content_hash("stocktwits", first["body"])
        with ScoreCache(self.cache_path) as cache:
            score = DeepSeekScore.from_json({
                "polarity": 0.9, "confidence": 0.8, "is_sarcasm": True, "reason_short": "Synthetic model reason.",
                "emotion_state": "OPTIMISTIC", "sector": "TECH_GROWTH",
            })
            cache.store({key: score, content_hash("stocktwits", stale["body"]): score, "unrelated-cache-key": score})
            with cache.connection:
                cache.connection.execute(
                    "INSERT INTO llm_scores SELECT content_hash, prompt_version, 'deepseek-chat', score_json "
                    "FROM llm_scores WHERE content_hash=?", (key,),
                )
        report = report_market(Market.US, self.runtime, capture_date=DAY, cutoff_at=CUTOFF, daily_limit=1)
        self.assertEqual(report.summary["audit"]["scoring"]["out_of_window_count"], 1)
        live_files = {
            path: (path.read_bytes(), path.stat().st_mtime_ns)
            for root in ("data", "cache", "artifacts/daily")
            for path in (self.runtime / root).rglob("*") if path.is_file()
        }
        database, jsonl = export_research(Market.US, self.runtime, start=DAY, end=DAY, output_format="both")
        with closing(sqlite3.connect(database)) as connection:
            self.assertEqual(TABLES, {
                name for name, in connection.execute("SELECT name FROM sqlite_schema WHERE type='table'")
            })
            posts = connection.execute(
                "SELECT post_id, likes, was_llm_scored, routed_sector, native_sentiment FROM posts ORDER BY post_id",
            ).fetchall()
            self.assertEqual(posts, [
                ("scored", 100, 1, "TECH_GROWTH", "BULLISH"),
                ("unscored", 1, 0, "BROAD_MARKET", "BULLISH"),
            ])
            self.assertEqual(connection.execute(
                "SELECT content_hash, model_name, confidence, is_sarcasm, reason_short FROM scores ORDER BY model_name",
            ).fetchall(), [(key, model, 0.8, 1, "Synthetic model reason.")
                           for model in ("deepseek-chat", "deepseek-flash")])
            self.assertEqual(connection.execute("SELECT count(*) FROM daily_summary").fetchone(), (5,))
            self.assertEqual(connection.execute(
                "SELECT text_emotion_index, post_count FROM daily_summary WHERE sector='BROAD_MARKET'",
            ).fetchone(), (report.summary["text_emotion_index"], len(posts)))
            self.assertEqual(connection.execute("SELECT close, volume FROM market_anchors").fetchall(), [(612.5, 2000)])
            self.assertEqual(connection.execute(
                "SELECT rank, mentions_change_24h, sector FROM apewisdom_heat",
            ).fetchall(), [(2, 6, "TECH_GROWTH")])
            for table in sorted(TABLES):
                self.assertEqual(connection.execute(f"SELECT DISTINCT provenance FROM {table}").fetchall(),
                                 [("POINT_IN_TIME_VERIFIED",)])
                with self.assertRaises(sqlite3.IntegrityError):
                    connection.execute(f"UPDATE {table} SET provenance='POST_HOC_UNVERIFIED'")
                connection.rollback()
        lines = [json.loads(line) for line in jsonl.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(lines), 11)
        self.assertEqual({row["table"] for row in lines}, TABLES)
        before = [path.read_bytes() for path in (database, jsonl)]
        self.assertEqual(export_research(Market.US, self.runtime, start=DAY, end=DAY, output_format="both"),
                         (database, jsonl))
        self.assertEqual([path.read_bytes() for path in (database, jsonl)], before)
        for path, (contents, modified) in live_files.items():
            self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), (contents, modified))
        self.network.assert_not_called()
        self.assertFalse(list(self.runtime.rglob("*.sqlite-journal")))

    def test_empty_date_range_does_not_create_live_cache_and_refresh_removes_stale_rows(self):
        current = self.post("one", "Bullish on $SPY", 1)
        current["created_at"] = CUTOFF.isoformat()
        stale = self.post("stale", "Yesterday's market news", 1)
        self.freeze("stocktwits", "SPY", CUTOFF, {"messages": [current, stale]})
        database, = export_research(Market.US, self.runtime)
        with closing(sqlite3.connect(database)) as connection:
            self.assertEqual(connection.execute("SELECT post_id FROM posts").fetchall(), [("one",)])
        self.assertFalse(self.cache_path.exists())
        export_research(Market.US, self.runtime, start=DAY + timedelta(days=1))
        with closing(sqlite3.connect(database)) as connection:
            self.assertTrue(all(not connection.execute(f"SELECT * FROM {table}").fetchall() for table in TABLES))
        self.assertFalse(self.cache_path.exists())

    def test_export_keeps_last_duplicate_cboe_and_tencent_bar_for_the_day(self):
        self.freeze("us_anchor", "cboe:^VIX", CUTOFF, (
            b"DATE,OPEN,HIGH,LOW,CLOSE\n11/27/2026,11,12,11,11\n11/27/2026,11,12,11,12\n"
        ))
        self.freeze("cn_anchor", "tencent:sh000300", CUTOFF, {"code": 0, "data": {"sh000300": {"day": [
            [str(DAY), "1", "2", "3", "1", "50"],
            [str(DAY), "1", "3", "4", "1", "60"],
        ]}}}, market=Market.CN)
        for market, expected in ((Market.US, ("^VIX", "cboe", 12, None)),
                                 (Market.CN, ("sh000300", "tencent", 3, 60))):
            with self.subTest(market=market):
                database, = export_research(market, self.runtime)
                with closing(sqlite3.connect(database)) as connection:
                    rows = connection.execute("SELECT symbol, source, close, volume FROM market_anchors").fetchall()
                self.assertEqual(rows, [expected])

    def test_cli_arguments_and_research_rclone_sidecar_filter(self):
        with patch("emotion_index.app.cli.export_research", return_value=(Path("fixture.jsonl"),)) as export:
            with redirect_stdout(io.StringIO()) as printed:
                self.assertEqual(main(["export", "--market", "CN", "--start", str(DAY), "--format", "jsonl"]), 0)
            export.assert_called_once_with(Market.CN, start=DAY, end=None, output_format="jsonl")
            self.assertEqual(printed.getvalue().strip(), "fixture.jsonl")
        (self.runtime / "artifacts/research/US").mkdir(parents=True)
        with patch("emotion_index.integrations.gdrive_sync.subprocess.run") as rclone:
            sync_to_gdrive(self.runtime, remote="testdrive", dry_run=True)
        command, = rclone.call_args.args
        self.assertIn("testdrive:EmotionIndex/artifacts/research", command)
        self.assertIn("*.sqlite-{journal,wal,shm}", command)
        self.assertIn("--dry-run", command)
