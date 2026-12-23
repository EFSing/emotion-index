import base64
import hashlib
import io
import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from emotion_index.app.cli import main
from emotion_index.app.scoring import _select_top_posts, score_market
from emotion_index.domain.market import Market, MarketPost, MarketWeights
from emotion_index.domain.models import SocialPost
from emotion_index.integrations.deepseek_client import (
    MODEL_NAME, PROMPT_VERSION, DeepSeekClient, DeepSeekUnavailable, PeakHoursError, configured_daily_limit,
)
from emotion_index.integrations.frozen_posts import capture_dates, parse_response_posts
from emotion_index.integrations.providers.http import Response
from emotion_index.integrations.score_cache import ScoreCache

CAPTURED = datetime(2026, 11, 27, 8, tzinfo=timezone.utc)
OFF_PEAK = datetime(2026, 11, 27, 10, 5, tzinfo=timezone.utc)
DAY = CAPTURED.date()
POST = (("bluesky", "I am bullish on $SMH"),)


def reply(content, finish_reason="stop"):
    return io.BytesIO(json.dumps({
        "choices": [{"finish_reason": finish_reason, "message": {"content": content}}],
    }).encode())


def payload(request):
    return json.loads(request.data)


def input_posts(request):
    return json.loads(payload(request)["messages"][1]["content"])["posts"]


def good_row(post_id):
    return {
        "post_id": post_id, "polarity": -0.75, "emotion_state": "PANIC_CAPITULATION",
        "sector": "TECH_GROWTH", "is_sarcasm": True, "confidence": 0.88, "reason_short": "反讽吐槽暴跌",
    }


def deepseek_stub(request, timeout):
    rows = [good_row(post["post_id"]) for post in reversed(input_posts(request))]
    return reply(json.dumps({"scores": rows}))


class ScoringTests(unittest.TestCase):
    def setUp(self):
        temporary_root = Path(".runtime/tmp")
        temporary_root.mkdir(parents=True, exist_ok=True)
        temp = self.enterContext(TemporaryDirectory(dir=temporary_root))
        self.runtime = Path(temp)
        self.database = self.runtime / "cache" / "llm_scores.sqlite"
        self.enterContext(patch("emotion_index.app.scoring.utc_now", return_value=OFF_PEAK))
        self.credentials = self.enterContext(patch.dict("os.environ", {
            "DEEPSEEK_API_KEY": "synthetic-deepseek-key",
            "EMOTION_INDEX_DEEPSEEK_HOLIDAYS": "",
            "EMOTION_INDEX_DYNAMIC_SCORING_BUDGET": "0",
        }))
        self.credentials.pop("EMOTION_INDEX_DAILY_LIMIT", None)
        self.network = self.enterContext(patch(
            "emotion_index.integrations.deepseek_client.urlopen", side_effect=deepseek_stub,
        ))
        self.enterContext(patch("socket.create_connection", side_effect=AssertionError("Live network is forbidden")))

    def freeze(self, platform, *observations, market=Market.US, day=DAY, append=False):
        entries = []
        for source, fetched, item in observations:
            body = item if isinstance(item, bytes) else json.dumps(item).encode()
            entries.append({
                "source": source, "reason": None, "http_status": 200,
                "fetched_at": fetched.isoformat(), "available_at": fetched.isoformat(),
                "payload_base64": base64.b64encode(body).decode(), "sha256": hashlib.sha256(body).hexdigest(),
            })
        fetched = max(observation[1] for observation in observations)
        snapshot_time = fetched.isoformat()
        directory = self.runtime / "data" / "raw" / market.value / platform
        document = {"schema_version": 1, "market": market.value, "platform": platform,
                    "capture_date": day.isoformat(), "responses": entries,
                    "fetched_at": snapshot_time, "available_at": snapshot_time}
        path = directory / f"{day}.json"
        if append:
            batch_id = f"{fetched:%H%M%SZ}_00000000"
            path = directory / day.isoformat() / f"{batch_id}.json"
            document.update(schema_version=2, batch_id=batch_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(document), encoding="utf-8")
        return path

    @staticmethod
    def bluesky(index, text=None, published=None, likes=None):
        return {
            "uri": f"at://did:example/post/{index}",
            "record": {"text": f"bullish $SMH {index}" if text is None else text,
                       "createdAt": (published or CAPTURED - timedelta(hours=1)).isoformat()},
            "author": {"did": "did:example"}, "likeCount": index if likes is None else likes,
        }

    def score(self, market=Market.US, *, now=OFF_PEAK, **kwargs):
        return score_market(market, self.runtime, client=DeepSeekClient(clock=lambda: now), **kwargs)

    def test_beijing_peak_boundaries_weekends_and_configured_holiday(self):
        monday = datetime(2026, 11, 23, tzinfo=timezone.utc)
        for hour, minute, blocked in [(0, 59, False), (1, 0, True), (3, 59, True), (4, 0, False),
                                      (5, 59, False), (6, 0, True), (9, 59, True), (10, 0, False)]:
            with self.subTest(hour=hour, minute=minute):
                self.network.reset_mock()
                client = DeepSeekClient(clock=lambda: monday.replace(hour=hour, minute=minute))
                if blocked:
                    with self.assertRaisesRegex(PeakHoursError, "--allow-peak"):
                        client.score_batch(POST)
                    self.network.assert_not_called()
                    client.score_batch(POST, allow_peak=True)
                else:
                    client.score_batch(POST)
                self.network.assert_called_once()
        for day in (date(2026, 11, 28), date(2026, 11, 29), date(2026, 11, 30)):
            with self.subTest(day=day):
                self.network.reset_mock()
                self.credentials["EMOTION_INDEX_DEEPSEEK_HOLIDAYS"] = "2026-11-30"
                client = DeepSeekClient(clock=lambda: datetime(day.year, day.month, day.day, 2, tzinfo=timezone.utc))
                client.score_batch(POST)
                self.network.assert_called_once()

    def test_retry_rechecks_time_gate_before_resending(self):
        clock = iter([OFF_PEAK.replace(hour=0, minute=59)] * 2 + [OFF_PEAK.replace(hour=1, minute=0)])
        client = DeepSeekClient(clock=lambda: next(clock))
        self.network.side_effect = TimeoutError
        with self.assertRaises(PeakHoursError):
            client.score_batch(POST)
        self.network.assert_called_once()

    def test_cli_blocks_peak_then_explicit_override_emits_json(self):
        self.freeze("bluesky", ("tech_growth", CAPTURED, {"posts": [self.bluesky(1), self.bluesky(2)]}))

        def local_score(market, **kwargs):
            return self.score(market, now=CAPTURED, **kwargs)

        with patch("emotion_index.app.cli.score_market", side_effect=local_score):
            with redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit) as exit_context:
                main(["score", "--market", "US"])
            self.assertEqual(exit_context.exception.code, 2)
            self.assertIn("高峰门禁", errors.getvalue())
            self.network.assert_not_called()
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(main(["score", "--market", "US", "--allow-peak", "--daily-limit", "1"]), 0)
        result = json.loads(output.getvalue())
        self.assertTrue(result["audit"]["allow_peak"])
        self.assertEqual(result["audit"]["daily_limit"], 1)
        self.assertEqual(result["scoring_mode"], "DEEPSEEK")
        self.assertEqual(result["scores"][0]["post_id"], "at://did:example/post/2")
        self.assertEqual(result["audit"]["unselected_posts"], 1)
        self.network.assert_called_once()

    def test_daily_limit_cli_overrides_environment_and_rejects_invalid_configuration(self):
        self.freeze("bluesky", ("tech_growth", CAPTURED, {"posts": [self.bluesky(i) for i in range(3)]}))

        def cli_score(*options):
            with patch("emotion_index.app.cli.score_market", side_effect=self.score), redirect_stdout(io.StringIO()) as output:
                self.assertEqual(main(["score", "--market", "US", *options]), 0)
            return json.loads(output.getvalue())["audit"]

        self.credentials["EMOTION_INDEX_DAILY_LIMIT"] = "2"
        self.assertEqual(cli_score()["daily_limit"], 2)
        self.assertEqual(cli_score("--daily-limit", "1")["daily_limit"], 1)
        self.credentials["EMOTION_INDEX_DAILY_LIMIT"] = "invalid"
        self.assertEqual(cli_score("--daily-limit", "1")["daily_limit"], 1)
        for raw in ("0", "", "-1", "1.5", "invalid"):
            with self.subTest(raw=raw), self.assertRaisesRegex(ValueError, "EMOTION_INDEX_DAILY_LIMIT"):
                configured_daily_limit({"EMOTION_INDEX_DAILY_LIMIT": raw})

    def test_top_500_batches_cache_and_persistent_daily_quota(self):
        self.freeze("bluesky", ("tech_growth", CAPTURED, {"posts": [self.bluesky(i) for i in range(505)]}))
        first = self.score()
        self.assertEqual(first["audit"]["daily_limit"], 500)
        self.assertEqual(first["audit"]["eligible_posts"], 505)
        self.assertEqual(first["audit"]["selected_posts"], 500)
        self.assertEqual(first["audit"]["unselected_posts"], 5)
        self.assertEqual(first["audit"]["submitted_texts"], 500)
        self.assertEqual(first["audit"]["cache_hits"], 0)
        batches = []
        for call in self.network.call_args_list:
            request = call.args[0]
            self.assertEqual(request.full_url, "https://api.deepseek.com/chat/completions")
            self.assertEqual(request.get_header("Authorization"), "Bearer synthetic-deepseek-key")
            self.assertEqual(payload(request)["model"], MODEL_NAME)
            self.assertEqual(payload(request)["thinking"], {"type": "disabled"})
            self.assertEqual(payload(request)["response_format"], {"type": "json_object"})
            batches.append(input_posts(request))
        self.assertEqual([len(batch) for batch in batches], [30] * 7 + [29] * 10)
        self.assertEqual([post["text"] for batch in batches for post in batch],
                         [f"bullish $SMH {i}" for i in range(504, 4, -1)])
        first_row = first["scores"][0]
        self.assertEqual(first_row["post_id"], "at://did:example/post/504")
        for field, value in good_row(first_row["post_id"]).items():
            self.assertEqual(first_row[field], value)
        with ScoreCache(self.database) as cache:
            stored = set(cache.connection.execute("SELECT content_hash, prompt_version, model_name FROM llm_scores"))
        key = hashlib.sha256(b"blueskybullish $SMH 504").hexdigest()
        self.assertIn((key, PROMPT_VERSION, MODEL_NAME), stored)

        self.network.reset_mock()
        del self.credentials["DEEPSEEK_API_KEY"]
        second = self.score(now=CAPTURED)
        self.network.assert_not_called()
        self.assertEqual(second["audit"]["cache_hits"], 500)
        self.assertEqual(second["audit"]["submitted_texts"], 0)
        self.assertEqual(second["scores"], [{**row, "cache_hit": True} for row in first["scores"]])

        self.credentials["DEEPSEEK_API_KEY"] = "synthetic-deepseek-key"
        previous_day = DAY - timedelta(days=1)
        previous_time = CAPTURED - timedelta(days=1)
        self.freeze("bluesky", ("tech_growth", previous_time, {
            "posts": [self.bluesky(999, published=previous_time)],
        }), day=previous_day)
        exhausted = self.score(capture_date=previous_day)
        self.network.assert_not_called()
        self.assertEqual(exhausted["audit"]["submitted_texts"], 0)
        self.assertEqual(exhausted["audit"]["degraded_posts"], 0)
        self.assertEqual(exhausted["audit"]["unselected_posts"], 1)
        self.assertEqual(exhausted["scores"], [])
        self.freeze("xhs", ("cn.json", CAPTURED, {"market": "CN", "posts": [
            {"post_id": "cn-1", "text": "A股利好", "published_at": CAPTURED.isoformat()},
        ]}), market=Market.CN)
        self.assertEqual(self.score(Market.CN)["audit"]["submitted_texts"], 1)
        self.network.assert_called_once()

    def test_same_normalized_text_submits_only_once_and_cache_uses_each_post_id(self):
        early = CAPTURED - timedelta(minutes=1)
        self.freeze("bluesky", ("tech_growth", early, {"posts": [
            self.bluesky(1, "Café  bullish\n$SMH", likes=10),
            self.bluesky(2, "Cafe\u0301 bullish $SMH", likes=1),
            self.bluesky(4, likes=15),
            self.bluesky(5, likes=5),
        ]}))
        self.freeze("bluesky", ("tech_growth", CAPTURED, {"posts": [
            self.bluesky(3, "Café bullish $SMH", likes=99),
        ]}), append=True)
        first = self.score(daily_limit=2)
        self.assertEqual(first["audit"]["submitted_texts"], 2)
        self.assertEqual(first["audit"]["deduplicated_same_text_count"], 2)
        request = self.network.call_args.args[0]
        self.assertEqual([post["text"] for post in input_posts(request)], ["bullish $SMH 4", "Café bullish $SMH"])
        self.network.reset_mock()
        second = self.score(daily_limit=2)
        self.network.assert_not_called()
        self.assertEqual(second["audit"]["cache_hits"], 4)
        self.assertEqual({row["post_id"] for row in second["scores"]},
                         {f"at://did:example/post/{index}" for index in (1, 2, 3, 4)})

    def test_invalid_json_exhausts_two_retries_and_falls_back_bilingually(self):
        self.freeze("bluesky", ("tech_growth", CAPTURED, {"posts": [
            self.bluesky(1, "芯片暴跌，恐慌割肉"),
            self.bluesky(2, "Bullish breakout, strong rally"),
        ]}))
        self.network.side_effect = lambda *args, **kwargs: reply("{")
        result = self.score()
        self.assertEqual(self.network.call_count, 3)
        self.assertEqual(result["scoring_mode"], "DEGRADED_LEXICON")
        self.assertEqual(result["audit"]["scoring_mode"], result["scoring_mode"])
        self.assertEqual(result["audit"]["fallback_reason"], "DEEPSEEK_INVALID_RESPONSE")
        self.assertEqual(result["audit"]["alert_flags"], ["DEEPSEEK_FALLBACK"])
        self.assertEqual(result["audit"]["lexicon_model"], "bilingual_lexicon_v1")
        self.assertEqual(result["audit"]["degraded_posts"], 2)
        self.assertGreater(result["scores"][0]["polarity"], 0)
        self.assertLess(result["scores"][1]["polarity"], 0)
        self.assertEqual(result["scores"][1]["emotion_state"], "PANIC_CAPITULATION")
        self.assertIsNone(result["scores"][1]["is_sarcasm"])

        self.network.reset_mock(side_effect=True)
        self.network.side_effect = deepseek_stub
        same_day = self.score()
        self.network.assert_not_called()
        self.assertEqual(same_day["scoring_mode"], "DEGRADED_LEXICON")
        self.assertEqual(same_day["audit"]["cache_hits"], 0)
        recovered = self.score(now=OFF_PEAK + timedelta(days=1))
        self.assertEqual(recovered["scoring_mode"], "DEEPSEEK")
        self.assertEqual(recovered["audit"]["cache_hits"], 0)
        self.network.assert_called_once()

    def test_partial_failure_preserves_successful_batches_for_the_next_run(self):
        self.freeze("bluesky", ("tech_growth", CAPTURED, {"posts": [self.bluesky(i) for i in range(41)]}))

        def fail_second_batch(request, timeout):
            if len(input_posts(request)) == 20:
                raise TimeoutError
            return deepseek_stub(request, timeout)

        self.network.side_effect = fail_second_batch
        first = self.score()
        self.assertEqual(first["scoring_mode"], "DEGRADED_LEXICON")
        self.assertEqual(first["audit"]["degraded_posts"], 20)
        self.assertEqual(first["audit"]["submitted_texts"], 41)
        self.assertEqual(self.network.call_count, 4)

        self.network.reset_mock()
        self.network.side_effect = deepseek_stub
        recovered = self.score(now=OFF_PEAK + timedelta(days=1))
        self.assertEqual(recovered["scoring_mode"], "DEEPSEEK")
        self.assertEqual(recovered["audit"]["cache_hits"], 21)
        self.assertEqual(recovered["audit"]["submitted_texts"], 20)
        self.network.assert_called_once()

    def test_timeout_missing_key_and_insufficient_balance_degrade(self):
        self.freeze("bluesky", ("tech_growth", CAPTURED, {"posts": [self.bluesky(1)]}))
        del self.credentials["DEEPSEEK_API_KEY"]
        self.assertEqual(self.score()["audit"]["fallback_reason"], "DEEPSEEK_API_KEY_MISSING")
        self.network.assert_not_called()
        self.credentials["DEEPSEEK_API_KEY"] = "synthetic-deepseek-key"
        self.network.side_effect = URLError(TimeoutError("synthetic timeout"))
        timed_out = self.score()
        self.assertEqual(timed_out["scoring_mode"], "DEGRADED_LEXICON")
        self.assertEqual(timed_out["audit"]["fallback_reason"], "DEEPSEEK_TIMEOUT")
        self.assertEqual(self.network.call_count, 3)

        self.network.reset_mock()
        self.network.side_effect = HTTPError("https://api.deepseek.com", 402, "sensitive body", {}, io.BytesIO(b"error"))
        balance = self.score(now=OFF_PEAK + timedelta(days=1))
        self.assertEqual(balance["scoring_mode"], "DEGRADED_LEXICON")
        self.assertEqual(balance["audit"]["fallback_reason"], "DEEPSEEK_HTTP_402")
        self.network.assert_called_once()

    def test_invalid_schema_or_batch_id_never_yields_a_score(self):
        client = DeepSeekClient(clock=lambda: OFF_PEAK)
        for invalid in [
            {"post_id": "wrong"}, {"polarity": True}, {"emotion_state": "FEAR"},
            {"sector": "QQQ"}, {"is_sarcasm": "false"}, {"confidence": 1.1}, {"reason_short": " "},
        ]:
            with self.subTest(invalid=invalid):
                self.network.reset_mock()
                row = {**good_row("0"), **invalid}
                self.network.side_effect = lambda *args, **kwargs: reply(json.dumps({"scores": [row]}))
                with self.assertRaisesRegex(DeepSeekUnavailable, "INVALID_RESPONSE"):
                    client.score_batch(POST)
                self.assertEqual(self.network.call_count, 3)

    def test_prior_bluesky_author_feed_retains_ticker_routing(self):
        author = {"did": "did:example", "handle": "markets.example"}
        original = {**self.bluesky(1, "SMH rally continues"), "author": author}
        other = {**self.bluesky(2), "author": {**author, "handle": "outside.example"}}
        self.freeze("bluesky", ("author:markets.example", CAPTURED, {
            "feed": [{"post": original}, {"post": other}],
        }))
        result = self.score()
        row, = result["scores"]
        self.assertEqual(row["post_id"], original["uri"])
        self.assertEqual(row["routed_sector"], "TECH_GROWTH")

    def test_verified_snapshots_preserve_pit_and_deduplicate_first_observation(self):
        early = CAPTURED - timedelta(minutes=1)
        late = CAPTURED + timedelta(minutes=1)
        self.freeze(
            "bluesky",
            ("broad_market", early, {"posts": [self.bluesky(1, "original bullish $SMH"),
                self.bluesky(3, published=CAPTURED - timedelta(days=2)),
                self.bluesky(4, published=late)]}),
            ("tech_growth", late, {"posts": [self.bluesky(1, "later revision", likes=99999), self.bluesky(2)]}),
        )
        self.freeze("stocktwits", ("XLU", early, {"messages": [{
            "id": 200, "body": "$XLU breakout", "created_at": early.isoformat(), "likes": {"total": 20},
        }]}))
        self.freeze("xueqiu", ("xueqiu", early, b"""
          <rss version="2.0"><channel><item><title>$XLF rally</title><guid>rss-1</guid>
          <description><![CDATA[<p>strong</p>]]></description><pubDate>Fri, 27 Nov 2026 07:00:00 GMT</pubDate>
          </item></channel></rss>
        """))
        self.freeze("chinese_news", ("wallstreetcn", early, b"""
          <feed xmlns="http://www.w3.org/2005/Atom"><entry><id>atom-1</id><title>$QQQ rebound</title>
          <published>2026-11-27T07:00:00Z</published><updated>2026-11-27T07:10:00Z</updated></entry></feed>
        """))
        self.freeze("xhs", ("us.json", early, {"market": "US", "posts": [
            {"post_id": "xhs-1", "text": "小盘股看空", "tickers": ["IWM"],
             "published_at": "2026-11-27T07:10:00Z", "available_at": "2026-11-27T07:15:00Z"},
        ]}))
        self.freeze("apewisdom", ("all-stocks", early, {
            "results": [{"ticker": "SMH", "rank": 1, "mentions": 80, "upvotes": 15}],
        }))
        result = self.score(cutoff_at=CAPTURED)
        self.assertEqual(result["audit"]["out_of_window_count"], 1)
        self.assertEqual(result["audit"]["late_unavailable_count"], 1)
        self.assertEqual(result["audit"]["duplicate_posts"], 1)
        self.assertEqual(result["audit"]["sources"]["bluesky"]["invalid_rows"], 1)
        self.assertNotIn("apewisdom", result["audit"]["sources"])
        self.assertEqual(result["audit"]["apewisdom_heat"]["tickers"][0]["mentions"], 80)
        by_id = {row["post_id"]: row for row in result["scores"]}
        self.assertEqual(set(by_id), {"at://did:example/post/1", "200", "rss-1", "atom-1", "xhs-1"})
        self.assertEqual(by_id["200"]["routed_sector"], "DEFENSIVE_DIVIDEND")
        self.assertEqual(by_id["rss-1"]["routed_sector"], "CYCLICAL_FINANCE")
        self.assertEqual(by_id["xhs-1"]["routed_sector"], "HIGH_BETA_THEME")
        self.assertEqual(by_id["xhs-1"]["available_at"], early.isoformat())
        sent = {post["text"] for post in input_posts(self.network.call_args.args[0])}
        self.assertIn("original bullish $SMH", sent)
        self.assertNotIn("later revision", sent)

    def test_native_stocktwits_labels_use_the_first_visible_observation(self):
        early = CAPTURED - timedelta(seconds=1)
        item = {"created_at": early.isoformat(), "body": "$TSLA sentiment fixture"}
        self.freeze("stocktwits", ("TSLA", early, {"messages": [
            {**item, "id": 1, "entities": {"sentiment": {"basic": "Bullish"}}},
            {**item, "id": 2, "entities": {"sentiment": {"basic": "Bearish"}}},
            {**item, "id": 3, "entities": {"sentiment": {"basic": "Unknown"}}},
            {**item, "id": 4},
        ]}))
        self.freeze("stocktwits", ("TSLA", CAPTURED, {"messages": [
            {**item, "id": 1, "entities": {"sentiment": {"basic": "Bearish"}}},
        ]}), append=True)
        result = self.score(cutoff_at=CAPTURED)
        self.assertEqual({row["post_id"]: row["native_sentiment"] for row in result["scores"]}, {
            "1": "BULLISH", "2": "BEARISH", "3": None, "4": None,
        })
        self.assertEqual(result["audit"]["duplicate_posts"], 1)
        self.assertEqual(result["audit"]["submitted_texts"], 1)
        self.assertEqual(result["audit"]["native_sentiment_counts"], {"BULLISH": 1, "BEARISH": 1})

    def test_douyin_rows_require_publication_time_and_preserve_text_and_engagement(self):
        stamp = int((CAPTURED - timedelta(minutes=30)).timestamp())
        item_id = "7715348833504382217"
        title = "中际旭创 看多光模块"
        transcript = "补充信息" * 130
        video = {"item_id": item_id, "create_time": stamp, "title": title, "high_quality_text": transcript,
                 "nickname": "视频作者", "statistics": {"digg_count": 7, "comment_count": 3, "share_count": 2}}
        same_title = {**video, "item_id": "20", "high_quality_text": "光模块", "statistics": {}}
        no_stamp = {key: value for key, value in video.items() if key != "create_time"}
        video_rows = [video, same_title, no_stamp, {**video, "create_time": stamp * 1000},
                      {**video, "create_time": int(CAPTURED.timestamp()) + 1},
                      {**video, "statistics": []}, {**video, "statistics": {"digg_count": True}}]
        raw_video = {"ok": True, "data": {"err_no": 0, "data": {"video_list": video_rows}}}
        comments = [
            {"cid": item_id, "create_time": stamp, "text": "继续关注光模块", "digg_count": 2,
             "user": {"open_uid": "fixture-user", "nickname": "备用"}},
            {"cid": "2", "create_time": stamp, "text": "看盘", "user": {"nickname": "备用"}},
            {"cid": "3", "text": "缺发布时间"},
            {"cid": "4", "create_time": int(CAPTURED.timestamp()) + 1, "text": "未来评论"},
            {"cid": "5", "create_time": stamp, "text": "错误点赞数", "digg_count": -1},
        ]
        result = {"err_no": 0, "data": {"comments": comments}}
        raw_comment = {"ok": True, "data": result}
        uncooked = {"ok": True, "data": {"result": result}}

        def parse(source, payload):
            response = Response(source, body=json.dumps(payload).encode(), fetched_at=CAPTURED)
            return parse_response_posts("douyin", Market.CN, response, frozenset())

        videos, invalid = parse("video:optical", raw_video)
        self.assertEqual(invalid, 5)
        self.assertEqual([(row.post_id, row.author_id, row.text, row.likes, row.replies, row.reposts) for row in videos], [
            (f"video:{item_id}", "视频作者", (title + " " + transcript)[:500], 7, 3, 2),
            ("video:20", "视频作者", title, 0, 0, 0),
        ])
        parsed_comments, invalid = parse("comment:optical:123", raw_comment)
        self.assertEqual(invalid, 3)
        self.assertEqual((parsed_comments, invalid), parse("comment:optical:123", uncooked))
        self.assertEqual([(row.post_id, row.author_id, row.likes) for row in parsed_comments], [
            (f"comment:{item_id}", "fixture-user", 2), ("comment:2", "备用", 0),
        ])
        for row in (*videos, *parsed_comments):
            self.assertEqual(row.published_at, datetime.fromtimestamp(stamp, timezone.utc))
            self.assertEqual(row.available_at, CAPTURED)

        self.freeze("douyin", ("video:optical", CAPTURED, raw_video),
                    ("comment:optical:123", CAPTURED, raw_comment), market=Market.CN)
        scored = self.score(Market.CN, capture_date=DAY, cutoff_at=CAPTURED)
        self.assertEqual(scored["audit"]["sources"]["douyin"]["invalid_rows"], 8)
        self.assertEqual(scored["audit"]["eligible_posts"], 4)

    def test_douyin_replay_keeps_first_capture_and_excludes_later_batches_by_cutoff(self):
        early = CAPTURED - timedelta(minutes=15)
        stamp = int((early - timedelta(minutes=15)).timestamp())
        video = {"item_id": "7715348833504382217", "title": "美光存储芯片看涨", "create_time": stamp}
        new_video = {**video, "item_id": "7715348833504382218", "title": "英伟达放量"}

        def page(*rows):
            return {"ok": True, "data": {"err_no": 0, "data": {"video_list": list(rows)}}}

        self.freeze("douyin", ("video:memory", early, page(video)), append=True)
        self.freeze("douyin", ("video:memory", CAPTURED, page({**video, "title": "后续编辑"}, new_video)), append=True)
        before = self.score(capture_date=DAY, cutoff_at=early)
        self.assertEqual([row["post_id"] for row in before["scores"]], [f'video:{video["item_id"]}'])
        self.assertEqual(before["audit"]["sources"]["douyin"]["batches_late"], 1)
        merged = self.score(capture_date=DAY, cutoff_at=CAPTURED)
        self.assertEqual(merged["audit"]["duplicate_posts"], 1)
        self.assertEqual({row["post_id"]: row["available_at"] for row in merged["scores"]}, {
            f'video:{video["item_id"]}': early.isoformat(), f'video:{new_video["item_id"]}': CAPTURED.isoformat(),
        })
        submitted = {post["text"] for call in self.network.call_args_list for post in input_posts(call.args[0])}
        self.assertEqual(submitted, {video["title"], new_video["title"]})

    def test_bluesky_market_terms_and_large_caps_are_retained(self):
        self.freeze("bluesky", ("feed:stock_market", CAPTURED, {"feed": [
            {"post": self.bluesky(1, "AMZN reported quarterly results")},
            {"post": self.bluesky(2, "I am watching $goog")},
            {"post": self.bluesky(3, "Expecting two rate cuts")},
            {"post": self.bluesky(4, "Unrelated discussion")},
        ]}))
        result = self.score(cutoff_at=CAPTURED)
        self.assertEqual({row["post_id"] for row in result["scores"]},
                         {self.bluesky(number)["uri"] for number in (1, 2, 3)})

    def test_xueqiu_stock_comments_use_channel_symbols_and_distinct_comment_ids(self):
        ids = ("https://xueqiu.com/101/201", "https://xueqiu.com/102/202")
        published = CAPTURED - timedelta(hours=1)
        items = "".join(
            f"<item><title>Market comment {index}</title><guid>{post_id}</guid>"
            "<link>https://wire.invalid/shared</link>"
            f"<pubDate>{published.isoformat()}</pubDate></item>"
            for index, post_id in enumerate(ids, 1)
        )
        for market, code, ticker, sector in (
            (Market.CN, "SH588000", "588000.SH", "TECH_GROWTH"),
            (Market.US, "SPY", "SPY", "BROAD_MARKET"),
        ):
            with self.subTest(market=market):
                body = f"<rss><channel><link>https://xueqiu.com/S/{code}</link>{items}</channel></rss>".encode()
                response = Response("xueqiu:2", body=body, fetched_at=CAPTURED)
                posts, rejected = parse_response_posts("xueqiu", market, response, frozenset())
                self.assertEqual(rejected, 0)
                self.assertEqual([(post.tickers, post.published_at, post.available_at) for post in posts],
                                 [((ticker,), published, CAPTURED)] * 2)
                self.freeze("xueqiu", (response.source, CAPTURED, body), market=market)
                result = self.score(market, capture_date=DAY, cutoff_at=CAPTURED)
                self.assertEqual(result["audit"]["duplicate_posts"], 0)
                self.assertEqual({post["post_id"]: post["routed_sector"] for post in result["scores"]},
                                 dict.fromkeys(ids, sector))

    def test_xueqiu_channel_symbols_require_a_matching_rss_link_and_platform(self):
        item = (
            "<item><title>Market commentary</title><link>https://wire.invalid/article</link>"
            "<pubDate>Fri, 27 Nov 2026 07:00:00 GMT</pubDate></item>"
        )
        for platform, channel_link, symbols in (
            ("xueqiu", "HTTP://WWW.XUEQIU.COM/s/sz399006/", ("399006.SZ",)),
            ("xueqiu", "https://xueqiu.com/S/sh000001", ("000001.SH",)),
            ("xueqiu", "https://xueqiu.com/S/brk.b", ("BRK.B",)),
            ("xueqiu", "https://xueqiu.com/S/123456", ()),
            ("xueqiu", "https://xueqiu.com/S/SPY?source=fixture", ()),
            ("xueqiu", "https://xueqiu.com.invalid/S/SPY", ()),
            ("xueqiu", "https://xueqiu.com/today", ()),
            ("chinese_news", "https://xueqiu.com/S/SPY", ()),
        ):
            with self.subTest(platform=platform, channel_link=channel_link):
                body = f"<rss><channel><link>{channel_link}</link>{item}</channel></rss>".encode()
                rows, rejected = parse_response_posts(
                    platform, Market.CN, Response(platform, body=body, fetched_at=CAPTURED), frozenset(),
                )
                self.assertEqual(rejected, 0)
                post, = rows
                self.assertEqual((post.post_id, post.tickers), ("https://wire.invalid/article", symbols))

    def test_taoguba_rss_removes_login_prompt_and_rejects_empty_excerpt(self):
        body = """<rss><channel>
          <item><link>https://forum.invalid/1</link><guid>ignored-guid</guid>
            <description><![CDATA[ <p>盘中  观察</p><br>登录后可查看完整文章 ]]></description>
            <pubDate>Fri, 27 Nov 2026 07:00:00 GMT</pubDate></item>
          <item><guid>empty-excerpt</guid><description>登录后可查看完整文章</description>
            <pubDate>Fri, 27 Nov 2026 07:00:00 GMT</pubDate></item>
        </channel></rss>""".encode()
        response = Response("taoguba", body=body, fetched_at=CAPTURED)
        rows, rejected = parse_response_posts("taoguba", Market.CN, response, frozenset())
        self.assertEqual(rejected, 1)
        post, = rows
        self.assertEqual((post.post_id, post.text), ("https://forum.invalid/1", "盘中 观察"))

        self.freeze("taoguba", (response.source, CAPTURED, body), market=Market.CN)
        result = self.score(Market.CN, capture_date=DAY, cutoff_at=CAPTURED)
        self.assertEqual(result["audit"]["sources"]["taoguba"]["invalid_rows"], 1)
        self.assertEqual(result["audit"]["eligible_posts"], 1)

    def test_investing_stocks_rss_uses_source_specific_utc_publication_time(self):
        body = b"""<rss><channel>
            <item><guid>stocks-1</guid><title>Market update</title><pubDate>2026-11-27 07:30:00</pubDate></item>
            <item><guid>stocks-2</guid><title>Future update</title><pubDate>2026-11-27 08:01:00</pubDate></item>
        </channel></rss>"""
        self.freeze("us_news", ("investing_stocks", CAPTURED, body), ("cnbc_markets", CAPTURED, body))
        result = self.score(cutoff_at=CAPTURED)
        post, = result["scores"]
        self.assertEqual(post["post_id"], "stocks-1")
        self.assertEqual(post["published_at"], "2026-11-27T07:30:00+00:00")
        self.assertEqual(result["audit"]["sources"]["us_news"]["invalid_rows"], 3)

    def test_finnhub_and_direct_cn_news_produce_point_in_time_posts(self):
        published = CAPTURED - timedelta(minutes=30)
        unix_time = int(published.timestamp())
        self.freeze("us_news",
                    ("finnhub_news:general", CAPTURED, [
                        {"id": 21, "datetime": unix_time, "headline": "<b>Markets rise</b>", "summary": "New data",
                         "source": "Synthetic wire", "url": "https://wire.invalid/21"},
                        {"id": 22, "datetime": int(CAPTURED.timestamp()) + 1, "headline": "Future"},
                    ]),
                    ("finnhub_news:NVDA", CAPTURED, [
                        {"id": 23, "datetime": unix_time, "headline": "Company report", "related": "NVDA"},
                    ]))
        us = self.score(cutoff_at=CAPTURED)
        self.assertEqual({row["post_id"]: row["routed_sector"] for row in us["scores"]},
                         {"https://wire.invalid/21": "BROAD_MARKET", "finnhub:23": "TECH_GROWTH"})
        self.assertEqual(us["audit"]["sources"]["us_news"]["invalid_rows"], 1)
        self.assertIn("Markets rise New data", {item["text"] for item in input_posts(self.network.call_args.args[0])})

        cn_time = "2026-11-27 15:30:00"
        wscn = {"id": 1, "display_time": unix_time, "title": "见闻", "content_text": "A股走强"}
        self.freeze("chinese_news",
                    ("wscn_live:a-stock-channel", CAPTURED, {"data": {"items": [wscn]}}),
                    ("wscn_live:global-channel", CAPTURED, {"data": {"items": [wscn]}}),
                    ("sina_zhibo:152", CAPTURED, {"result": {"data": {"feed": {"list": [
                        {"id": 1, "rich_text": "<p>新浪快讯</p>", "create_time": cn_time},
                        {"id": 2, "rich_text": "缺少发布时间"},
                    ]}}}}),
                    ("eastmoney_flash:102", CAPTURED, {"data": {"fastNewsList": [
                        {"code": "1", "title": "东方财富快讯", "summary": "指数上涨", "showTime": cn_time},
                    ]}}), market=Market.CN, append=True)
        cn = self.score(Market.CN, cutoff_at=CAPTURED)
        self.assertEqual({row["post_id"] for row in cn["scores"]}, {"wscn:1", "sina:1", "eastmoney:1"})
        self.assertTrue(all(row["platform"] == "chinese_news" and row["published_at"] == published.isoformat()
                            and row["available_at"] == CAPTURED.isoformat() for row in cn["scores"]))
        self.assertEqual(cn["audit"]["duplicate_posts"], 1)
        self.assertEqual(cn["audit"]["sources"]["chinese_news"]["invalid_rows"], 1)

    def test_apewisdom_uses_latest_verified_batch_without_combining_rankings(self):
        def row(ticker, rank=1, mentions=5):
            return {"ticker": ticker, "rank": rank, "mentions": mentions, "upvotes": 2}

        early = CAPTURED - timedelta(minutes=5)
        latest = CAPTURED - timedelta(minutes=3)
        self.freeze("apewisdom", ("all-stocks", early, {"results": [row("SPY"), row("XLF", 2)]}))
        self.freeze("apewisdom", ("all-stocks", latest, {"results": [row("XLU")]}),
                    ("all-stocks", latest, {"results": [row("XLU", 2, 99), row("IWM", 3)]}), append=True)
        self.freeze("apewisdom", ("all-stocks", CAPTURED - timedelta(minutes=1), {"results": [row("SMH")]}),
                    ("all-stocks", CAPTURED + timedelta(minutes=1), {"results": [row("QQQ", 2)]}), append=True)
        corrupt = self.freeze("apewisdom", ("all-stocks", CAPTURED, {"results": [row("QQQ")]}), append=True)
        document = json.loads(corrupt.read_bytes())
        document["responses"][0]["sha256"] = "0" * 64
        corrupt.write_text(json.dumps(document), encoding="utf-8")
        result = self.score(cutoff_at=CAPTURED)
        heat = result["audit"]["apewisdom_heat"]
        self.assertEqual(heat["fetched_at"], latest.isoformat())
        self.assertEqual([(item["ticker"], item["mentions"]) for item in heat["tickers"]],
                         [("XLU", 5), ("IWM", 5)])
        self.assertEqual(result["scoring_mode"], "NO_POSTS")
        self.network.assert_not_called()

    def test_invalid_identity_or_hash_is_rejected_before_http(self):
        path = self.freeze("bluesky", ("tech_growth", CAPTURED, {"posts": [self.bluesky(1)]}))
        original = json.loads(path.read_bytes())
        for invalid in ("wrong_market", "bad_hash"):
            with self.subTest(invalid=invalid):
                document = json.loads(json.dumps(original))
                if invalid == "wrong_market":
                    document["market"] = "CN"
                else:
                    document["responses"][0]["sha256"] = "0" * 64
                path.write_text(json.dumps(document), encoding="utf-8")
                result = self.score()
                self.assertEqual(result["scoring_mode"], "NO_POSTS")
                self.assertEqual(result["audit"]["sources"]["bluesky"]["status"], "SNAPSHOT_UNREADABLE_OR_INVALID")
                self.network.assert_not_called()

    def test_scoring_merges_utc_days_and_skips_late_or_corrupt_batches(self):
        previous_day = DAY - timedelta(days=1)
        previous = CAPTURED - timedelta(hours=9)
        first_today = CAPTURED.replace(hour=0, minute=5)
        published = previous - timedelta(minutes=5)
        original = self.bluesky(1, "original bullish $SMH", published, likes=1)
        edited = self.bluesky(1, "edited $SMH", published, likes=9999)
        self.freeze("bluesky", ("broad_market", previous, {"posts": [original]}), day=previous_day)
        self.freeze("bluesky", ("broad_market", first_today, {"posts": [edited, self.bluesky(2, published=published)]}),
                    append=True)
        self.freeze("bluesky", ("broad_market", CAPTURED, {"posts": [self.bluesky(3)]}), append=True)
        corrupt = self.freeze("bluesky", ("tech_growth", CAPTURED - timedelta(minutes=5), {"posts": []}), append=True)
        document = json.loads(corrupt.read_bytes())
        document["responses"][0]["sha256"] = "0" * 64
        corrupt.write_text(json.dumps(document), encoding="utf-8")
        self.freeze("bluesky",
                    ("broad_market", CAPTURED - timedelta(minutes=1), {"posts": [self.bluesky(4)]}),
                    ("tech_growth", CAPTURED + timedelta(minutes=1), {"posts": []}), append=True)

        raw = self.runtime / "data" / "raw" / "US"
        (raw / "bluesky" / "2026-11-28").mkdir()
        self.assertEqual(capture_dates(raw), {previous_day, DAY})
        offset = timezone(timedelta(hours=-10))
        result = self.score(cutoff_at=CAPTURED.astimezone(offset))
        self.assertEqual(result["capture_date"], DAY.isoformat())
        self.assertEqual(result["audit"]["duplicate_posts"], 1)
        self.assertEqual(result["audit"]["eligible_posts"], 3)
        counts = result["audit"]["sources"]["bluesky"]
        self.assertEqual((counts["batches_loaded"], counts["batches_invalid"], counts["batches_late"]), (3, 1, 1))
        self.assertEqual(counts["invalid_responses"], 1)
        first = next(row for row in result["scores"] if row["post_id"] == original["uri"])
        self.assertEqual(first["available_at"], previous.isoformat())
        self.assertEqual(set(row["text"] for row in input_posts(self.network.call_args.args[0])), {
            original["record"]["text"], "bullish $SMH 2", "bullish $SMH 3",
        })

    def test_concurrent_reservations_keep_market_under_daily_limit(self):
        def reserve(start):
            keys = tuple(str(index) for index in range(start, start + 8))
            with ScoreCache(self.database) as cache:
                return cache.reserve(Market.US, DAY, keys, 10)

        with ThreadPoolExecutor(max_workers=2) as executor:
            first, second = executor.map(reserve, (0, 4))
        self.assertEqual(len(first) + len(second), 10)
        self.assertFalse(set(first) & set(second))

    def test_style_reservations_cover_weak_sectors_at_default_and_small_limits(self):
        weak_styles = {
            "CYCLICAL_FINANCE": "bank stocks", "DEFENSIVE_DIVIDEND": "公用事业", "HIGH_BETA_THEME": "small caps",
        }
        posts = [self.bluesky(index, likes=500) for index in range(530)]
        for keyword in weak_styles.values():
            posts.extend(self.bluesky(f"{keyword}-{index}", f"{keyword} {index}", likes=0) for index in range(40))
        self.freeze("bluesky", ("tech_growth", CAPTURED, {"posts": posts}))

        result = self.score()
        self.assertEqual(result["audit"]["submitted_texts"], 500)
        self.assertEqual(result["audit"]["sector_pre_routed_counts"], {
            "BROAD_MARKET": 0, "TECH_GROWTH": 530, **dict.fromkeys(weak_styles, 40),
        })
        for style in weak_styles:
            self.assertEqual(sum(row["routed_sector"] == style for row in result["scores"]), 35)
        self.assertEqual(result["audit"]["unselected_posts"], 150)
        self.assertEqual(result["audit"]["degraded_posts"], 0)

        scaled = self.score(daily_limit=100)
        for style in weak_styles:
            self.assertEqual(sum(row["routed_sector"] == style for row in scaled["scores"]), 7)
        small = self.score(daily_limit=4)
        self.assertCountEqual([row["routed_sector"] for row in small["scores"]], ["TECH_GROWTH", *weak_styles])
        tiny = self.score(daily_limit=2)
        self.assertEqual(len(tiny["scores"]), 2)
        self.assertTrue(all(row["routed_sector"] in weak_styles for row in tiny["scores"]))

    def test_platform_slots_use_the_original_fractional_remainders(self):
        weights = MarketWeights.from_mapping(Market.US, {"alpha": 0.4, "beta": 0.3, "gamma": 0.3}, 0.3)
        posts = tuple(
            MarketPost(SocialPost(platform, str(index), "", CAPTURED, CAPTURED, (), "fixture", 0, 0, 0), Market.US)
            for platform in weights.platforms - {"xhs"} for index in range(6)
        )
        selected = _select_top_posts(posts, weights, 6)
        self.assertCountEqual([item.post.platform for item in selected], ["alpha", "beta", "gamma"] * 2)

    def test_top_limit_stratifies_across_active_platforms_so_rss_is_not_starved(self):
        # High-engagement Bluesky posts must not crowd out zero-engagement RSS feeds.
        self.freeze("bluesky", ("tech_growth", CAPTURED, {
            "posts": [self.bluesky(i, likes=500 + i) for i in range(60)],
        }))
        rss_items = "".join(
            f"<item><title>news {i}</title><guid>n-{i}</guid><pubDate>Fri, 27 Nov 2026 07:{i:02d}:00 GMT</pubDate></item>"
            for i in range(30)
        )
        self.freeze("chinese_news", ("wallstreetcn", CAPTURED,
                                     f'<rss version="2.0"><channel>{rss_items}</channel></rss>'.encode()))
        xueqiu_items = "".join(
            f"<item><title>xq {i}</title><guid>x-{i}</guid><pubDate>Fri, 27 Nov 2026 07:{i:02d}:00 GMT</pubDate></item>"
            for i in range(5)
        )
        self.freeze("xueqiu", ("xueqiu", CAPTURED,
                               f'<rss version="2.0"><channel>{xueqiu_items}</channel></rss>'.encode()))

        result = self.score(daily_limit=30)
        self.assertEqual(result["audit"]["selected_posts"], 30)
        counts = {}
        for row in result["scores"]:
            counts[row["platform"]] = counts.get(row["platform"], 0) + 1
            self.assertIs(type(row["emotion_state"]), str)
            self.assertIs(type(row["sector"]), str)
        # The five Xueqiu posts leave 25 slots to distribute using the active platform weights (0.10 vs 0.20).
        self.assertEqual(counts, {"xueqiu": 5, "chinese_news": 8, "bluesky": 17})

        # CN market with abundant high-like XHS posts must still keep automatic RSS sources in Top N.
        self.freeze("xhs", ("cn.json", CAPTURED, {"market": "CN", "posts": [
            {"post_id": f"xhs-{i}", "text": f"小红书观察 {i}", "likes": 1000 + i,
             "published_at": (CAPTURED - timedelta(minutes=1)).isoformat()}
            for i in range(40)
        ]}), market=Market.CN)
        cls_items = "".join(
            f"<item><title>财联社快讯 {i}</title><guid>c-{i}</guid><pubDate>Fri, 27 Nov 2026 07:{i:02d}:00 GMT</pubDate></item>"
            for i in range(30)
        )
        self.freeze("cls", ("cls", CAPTURED,
                            f'<rss version="2.0"><channel>{cls_items}</channel></rss>'.encode()), market=Market.CN)
        cn_result = self.score(Market.CN, daily_limit=20)
        cn_counts = {}
        for row in cn_result["scores"]:
            cn_counts[row["platform"]] = cn_counts.get(row["platform"], 0) + 1
        # CN XHS weight is 0.40 (8 of 20), leaving 60% (12 of 20) for cls.
        self.assertEqual(cn_counts, {"xhs": 8, "cls": 12})
