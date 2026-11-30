import base64
import hashlib
import io
import json
import os
import sqlite3
import unittest
from contextlib import closing, redirect_stdout
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from emotion_index.app.backfill import backfill_history
from emotion_index.app.cli import main
from emotion_index.app.research_export import export_research
from emotion_index.app.scoring import score_market
from emotion_index.domain.market import Market
from emotion_index.integrations.backfill import collect_history
from emotion_index.integrations.deepseek_client import DeepSeekClient, PeakHoursError
from emotion_index.integrations.score_cache import ScoreCache

from test_daily_report import deepseek_reply

PEAK = datetime(2026, 11, 30, 2, tzinfo=timezone.utc)
OFF_PEAK = PEAK.replace(hour=10)
PUBLISHED = datetime(2026, 11, 27, 14, tzinfo=timezone.utc)
DAY = PUBLISHED.date()
PREVIOUS_DAY = DAY - timedelta(days=1)
TOKEN = "fixture-finnhub-token"


class BackfillTests(unittest.TestCase):
    def setUp(self):
        root = Path(".runtime/tmp")
        root.mkdir(parents=True, exist_ok=True)
        self.runtime = Path(self.enterContext(TemporaryDirectory(dir=root)))
        self.raw_backfill = self.runtime / "data/research_backfill"
        self.quota_path = self.runtime / "cache/llm_scores.sqlite"
        self.seen_urls = []
        self.isolated_files = {}
        for root in ("data/raw", "data/ledger", "artifacts/daily"):
            path = self.runtime / root / "unchanged"
            path.parent.mkdir(parents=True)
            path.write_bytes(root.encode())
            self.isolated_files[root] = {path: (path.read_bytes(), path.stat().st_mtime_ns)}

        self.enterContext(patch.dict("os.environ", {
            "DEEPSEEK_API_KEY": "fixture-deepseek-key", "EMOTION_INDEX_FINNHUB_TOKEN": TOKEN,
            "EMOTION_INDEX_DAILY_LIMIT": "2",
        }))
        self.enterContext(patch("socket.create_connection", side_effect=AssertionError("Unexpected network")))
        self.enterContext(patch("emotion_index.app.backfill.collect_history",
                                partial(collect_history, clock=lambda: OFF_PEAK, sleeper=lambda _: None)))
        self.enterContext(patch("emotion_index.integrations.providers.http.urlopen", side_effect=self.public_api))
        self.deepseek = self.enterContext(patch(
            "emotion_index.integrations.deepseek_client.urlopen", side_effect=deepseek_reply,
        ))

    def public_api(self, request, timeout):
        url = urlsplit(request.full_url)
        query = parse_qs(url.query)
        self.seen_urls.append((url.hostname, query))
        stamp = int(PUBLISHED.timestamp())
        status = 200
        if url.hostname == "query1.finance.yahoo.com":
            body = {"chart": {"result": [{"timestamp": [stamp], "indicators": {
                "quote": [{"close": [125.25], "volume": [5000]}],
            }}]}}
        elif url.hostname == "cdn-api.cboe.com":
            body = b"DATE,OPEN,HIGH,LOW,CLOSE\n11/27/2026,11,12,11,11\n11/27/2026,11,12,11,12\n"
        elif url.hostname == "web.ifzq.gtimg.cn":
            symbol = query["param"][0].split(",")[0]
            body = {"code": 0, "data": {symbol: {"qfqday": [
                [str(DAY), "1", "2", "4", "1", "500"], [str(DAY), "1", "3", "4", "1", "600"],
            ]}}}
        elif url.hostname == "api.gdeltproject.org":
            if query["mode"] == ["timelinetone"]:
                body = {"timeline": [{"series": "Average Tone", "data": [
                    {"date": "20261127141500", "value": -3.1},
                    {"date": "20261127T141500Z", "value": -2.6},
                ]}]}
            else:
                body = {"articles": [{"url": "https://example.invalid/markets", "title": "Stocks rally strongly",
                                      "domain": "example.invalid", "seendate": "20261127T150000Z"}]}
        elif url.hostname == "finnhub.io":
            self.assertEqual(request.get_header("X-finnhub-token"), TOKEN)
            self.assertNotIn(TOKEN, request.full_url)
            body = [{"url": "https://example.invalid/company", "headline": "Bullish semiconductors",
                     "datetime": stamp, "summary": "Results beat expectations", "related": "NVDA"}]
        elif url.hostname == "hn.algolia.com":
            if query.get("page") == ["1"]:
                status, body = 429, b"rate limited"
            else:
                body = {"page": 0, "nbPages": 3, "hits": [
                    {"objectID": "hn-one", "title": "Market panic", "created_at_i": stamp + 2,
                     "points": 8, "num_comments": 2},
                    {"objectID": "outside-range", "title": "Outside", "created_at_i": stamp + 86400},
                ]}
        elif url.hostname == "public.api.bsky.app":
            if "cursor" in query:
                body = {"feed": []}
            else:
                body = {"cursor": "next", "feed": [{"post": {
                    "uri": "at://did:fixture/post/1", "author": {"did": "did:fixture"}, "likeCount": 4,
                    "record": {"createdAt": PUBLISHED.isoformat(), "text": "Stock market optimism on $SMH"},
                }}]}
        else:
            raise AssertionError(f"Unexpected source {url.hostname}")
        stream = io.BytesIO(body if isinstance(body, bytes) else json.dumps(body).encode())
        stream.code = status
        return stream

    def assert_live_inputs_unchanged(self):
        for root, before in self.isolated_files.items():
            after = {path: (path.read_bytes(), path.stat().st_mtime_ns)
                     for path in (self.runtime / root).rglob("*") if path.is_file()}
            self.assertEqual(after, before, root)

    def test_public_history_and_both_outputs_are_isolated_and_post_hoc(self):
        database, jsonl = backfill_history(
            Market.US, self.runtime, start=PREVIOUS_DAY, end=DAY, include_bluesky=True, max_posts_per_day=2,
        )
        self.assertIn(f"backfill_{PREVIOUS_DAY}_{DAY}.sqlite", str(database))
        expected_sources = {"yahoo", "cboe", "gdelt", "finnhub", "hn_algolia", "bluesky"}
        self.assertEqual({path.name for path in (self.raw_backfill / "US").iterdir()}, expected_sources)
        for raw in self.raw_backfill.rglob("*.json"):
            document = json.loads(raw.read_bytes())
            self.assertEqual((document["provenance"], document["point_in_time_verified"]), ("POST_HOC_UNVERIFIED", 0))
            self.assertNotIn(TOKEN, raw.read_text(encoding="utf-8"))
            for response in document["responses"]:
                if "payload_base64" in response:
                    self.assertEqual(hashlib.sha256(base64.b64decode(response["payload_base64"])).hexdigest(),
                                     response["sha256"])
        with closing(sqlite3.connect(database)) as connection:
            tables = {"posts", "market_anchors", "source_status", "gdelt_tone"}
            self.assertEqual(connection.execute(
                "SELECT source, timestamp_kind, scoring_mode FROM posts ORDER BY source",
            ).fetchall(), [
                ("bluesky", "PUBLISHED", "NONE"), ("finnhub", "PUBLISHED", "NONE"),
                ("gdelt", "FIRST_SEEN", "LEXICON"), ("hn_algolia", "PUBLISHED", "LEXICON"),
            ])
            self.assertEqual(connection.execute(
                "SELECT close, volume FROM market_anchors WHERE source='yahoo' AND symbol='SPY'",
            ).fetchone(), (125.25, 5000))
            self.assertEqual(connection.execute(
                "SELECT close FROM market_anchors WHERE source='cboe' AND symbol='^VIX'",
            ).fetchall(), [(12,)])
            self.assertEqual(connection.execute("SELECT tone FROM gdelt_tone").fetchall(), [(-2.6,)])
            self.assertEqual(connection.execute(
                "SELECT DISTINCT reason FROM source_status WHERE http_status=429",
            ).fetchall(), [("RATE_LIMITED",)])
            for table in sorted(tables):
                self.assertEqual(connection.execute(
                    f"SELECT DISTINCT provenance, point_in_time_verified FROM {table}",
                ).fetchall(), [("POST_HOC_UNVERIFIED", 0)])
                for assignment in ("provenance='POINT_IN_TIME_VERIFIED'", "point_in_time_verified=1"):
                    with self.assertRaises(sqlite3.IntegrityError):
                        connection.execute(f"UPDATE {table} SET {assignment}")
                    connection.rollback()
        lines = [json.loads(line) for line in jsonl.read_text(encoding="utf-8").splitlines()]
        self.assertTrue(all(row["provenance"] == "POST_HOC_UNVERIFIED" and row["point_in_time_verified"] == 0
                            for row in lines))
        self.assertEqual([row["close"] for row in lines if row["table"] == "market_anchors" and row["source"] == "cboe"],
                         [12])
        self.assertEqual([row["tone"] for row in lines if row["table"] == "gdelt_tone"], [-2.6])
        self.assertTrue(any("period1" in query and "period2" in query for _, query in self.seen_urls))
        self.assertTrue(any(query.get("cursor") == ["next"] for _, query in self.seen_urls))
        self.assertFalse(self.quota_path.exists())
        self.deepseek.assert_not_called()
        self.assert_live_inputs_unchanged()
        with self.assertRaisesRegex(ValueError, "暂无冻结快照"):
            score_market(Market.US, self.runtime)
        live_export, = export_research(Market.US, self.runtime)
        with closing(sqlite3.connect(live_export)) as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM posts").fetchone(), (0,))
            self.assertEqual(connection.execute("SELECT count(*) FROM market_anchors").fetchone(), (0,))

    def test_cn_uses_tencent_and_none_mode_keeps_discussion(self):
        database, _ = backfill_history(Market.CN, self.runtime, start=DAY, end=DAY, score_mode="none")
        with closing(sqlite3.connect(database)) as connection:
            self.assertEqual(connection.execute("SELECT DISTINCT source, close, volume FROM market_anchors").fetchall(),
                             [("tencent", 3, 600)])
            self.assertEqual(connection.execute("SELECT count(*) FROM market_anchors").fetchone(), (7,))
            self.assertEqual(connection.execute("SELECT DISTINCT scoring_mode, polarity FROM posts").fetchall(),
                             [("NONE", None)])
        hosts = {host for host, _ in self.seen_urls}
        self.assertEqual(hosts, {"web.ifzq.gtimg.cn", "api.gdeltproject.org", "hn.algolia.com"})
        tencent = [query["param"][0] for host, query in self.seen_urls if host == "web.ifzq.gtimg.cn"]
        self.assertTrue(all(value.endswith(f",day,{DAY},{DAY},320,qfq") for value in tencent))
        self.deepseek.assert_not_called()
        self.assert_live_inputs_unchanged()

    def test_deepseek_uses_peak_gate_and_isolated_cache_with_shared_live_quota(self):
        beijing_day = OFF_PEAK.date()
        with ScoreCache(self.quota_path) as quota:
            self.assertEqual(quota.reserve(Market.US, beijing_day, ("live-request",), 2), ("live-request",))
        peak_client = DeepSeekClient(clock=lambda: PEAK, holidays=frozenset())
        with self.assertRaises(PeakHoursError):
            backfill_history(Market.US, self.runtime, start=DAY, end=DAY, score_mode="deepseek", client=peak_client)
        self.deepseek.assert_not_called()
        self.assertFalse(list((self.runtime / "artifacts/research").rglob("*.sqlite")))

        off_peak_client = DeepSeekClient(clock=lambda: OFF_PEAK, holidays=frozenset())
        database, _ = backfill_history(
            Market.US, self.runtime, start=DAY, end=DAY, score_mode="deepseek", client=off_peak_client,
        )
        self.deepseek.assert_called_once()
        with closing(sqlite3.connect(database)) as connection:
            self.assertEqual(connection.execute(
                "SELECT source, scoring_mode FROM posts ORDER BY source",
            ).fetchall(), [("finnhub", "NONE"), ("gdelt", "DEEPSEEK"), ("hn_algolia", "NONE")])
        with ScoreCache(self.quota_path) as quota:
            self.assertEqual(quota.reserve(Market.US, beijing_day, ("later-live-request",), 2), ())
            self.assertEqual(quota.submitted_keys(beijing_day), frozenset({"live-request"}))
            self.assertEqual(quota.connection.execute("SELECT count(*) FROM llm_scores").fetchone(), (0,))
        backfill_history(Market.US, self.runtime, start=DAY, end=DAY, score_mode="deepseek",
                         max_posts_per_day=1, client=peak_client)
        self.deepseek.assert_called_once()
        self.assertTrue((self.raw_backfill / "US/_cache/llm_scores.sqlite").is_file())
        self.assert_live_inputs_unchanged()

    def test_backfill_refuses_redirected_root_before_public_requests(self):
        target = self.runtime / "data/raw"
        if os.name == "nt":
            from _winapi import CreateJunction

            try:
                CreateJunction(str(target.absolute()), str(self.raw_backfill.absolute()))
            except PermissionError:
                # Managed Windows sandboxes can block creation of reparse points.
                self.enterContext(patch.object(Path, "is_junction", autospec=True,
                                              side_effect=lambda path: path == self.raw_backfill))
        else:
            self.raw_backfill.symlink_to(target.absolute(), target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "Research paths must be local"):
            backfill_history(Market.US, self.runtime, start=DAY, end=DAY)
        self.assertEqual(self.seen_urls, [])
        self.assert_live_inputs_unchanged()

    def test_cli_defaults_to_lexicon_and_accepts_bluesky_switch(self):
        with patch("emotion_index.app.cli.backfill_history", return_value=(Path("backfill.sqlite"),)) as backfill:
            with redirect_stdout(io.StringIO()) as printed:
                self.assertEqual(main(["backfill", "--market", "US", "--start", str(DAY), "--end", str(DAY),
                                       "--include-bluesky"]), 0)
            backfill.assert_called_once_with(
                Market.US, start=DAY, end=DAY, score_mode="lexicon", max_posts_per_day=100,
                allow_peak=False, include_bluesky=True,
            )
            self.assertEqual(printed.getvalue().strip(), "backfill.sqlite")
