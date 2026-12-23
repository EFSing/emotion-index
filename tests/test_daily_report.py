import io
import json
import re
import subprocess
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone
from functools import partial
from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import URLError
from urllib.parse import parse_qs, unquote, urlsplit
from zoneinfo import ZoneInfoNotFoundError

from emotion_index.app.cli import main
from emotion_index.app.daily_report import deliver_report, report_market
from emotion_index.app.scoring import score_market
from emotion_index.domain.anchor import DailyBar, MarketSeries
from emotion_index.domain.ledger import LedgerEntry
from emotion_index.domain.market import Market, MarketAnchor, Sector
from emotion_index.domain.models import parse_utc_timestamp
from emotion_index.integrations.capture import (
    _UsEasternFallback, capture_market, exchange_utc_dates, load_capture_receipts,
    market_session_utc_bounds, market_timezone, scheduled_session_date,
)
from emotion_index.integrations.deepseek_client import DeepSeekClient
from emotion_index.integrations.frozen_anchors import load_market_anchors
from emotion_index.integrations.frozen_posts import capture_dates, has_session_capture, latest_report_date
from emotion_index.integrations.ledger import EmotionLedger
from emotion_index.integrations.notifier import BARK_FLAGS, notify_report
from emotion_index.integrations.providers.cn_flash import EASTMONEY_URL, SINA_URL, WSCN_URL
from emotion_index.integrations.providers.douyin import DOUYIN_AUTH_REQUIRED
from emotion_index.integrations.providers.feed_registry import load_feed_registry
from emotion_index.integrations.providers.http import XUEQIU_UNAUTHORIZED
from emotion_index.integrations.storage import atomic_publish_bytes
from emotion_index.reporting.html_report import render_daily_html
from emotion_index.sentiment.market import polarity_to_index
from emotion_index.research.market_anchor import build_market_anchors

DAY = date(2026, 11, 23)
CN_CAPTURE = datetime.combine(DAY, time(8), timezone.utc)
US_CAPTURE = CN_CAPTURE.replace(hour=22, minute=30)
NOW = US_CAPTURE + timedelta(minutes=15)
EUPHORIA = "EXTREME_EUPHORIA_WARNING"
PANIC = "EXTREME_CAPITULATION_ALERT"
WEAK_MARKET = "SOCIAL_OVERHEATED_VS_MARKET_WEAK"
RESILIENT_MARKET = "SOCIAL_PANIC_VS_MARKET_RESILIENT"

SMTP_ENV = {
    "EMOTION_INDEX_SMTP_HOST": "mail.invalid",
    "EMOTION_INDEX_SMTP_FROM": "report@example.invalid",
    "EMOTION_INDEX_SMTP_TO": "first@example.invalid, second@example.invalid",
    "EMOTION_INDEX_SMTP_USER": "fixture-user",
    "EMOTION_INDEX_SMTP_PASSWORD": "fixture-smtp-password",
}
BARK_ENV = {"EMOTION_INDEX_BARK_KEY": "fixture-bark-key", "EMOTION_INDEX_BARK_URL": "https://bark.invalid"}
US_RSS = frozenset(load_feed_registry()["US"]["us_news_rss"].values())


def prior_sessions(length):
    days = []
    day = DAY
    while len(days) < length:
        day -= timedelta(days=1)
        if day.weekday() < 5:
            days.append(day)
    return tuple(reversed(days))


def json_response(body, status=200):
    stream = io.BytesIO(json.dumps(body).encode())
    stream.code = stream.status = status
    return stream


def cls_response(published):
    xml = (
        f"<rss><channel><item><guid>fixture-cn</guid><title>暴跌恐慌 $159915</title>"
        f"<pubDate>{published.isoformat()}</pubDate></item></channel></rss>"
    )
    stream = io.BytesIO(xml.encode())
    stream.code = 200
    return stream


def deepseek_reply(request, timeout):
    messages = json.loads(request.data)["messages"]
    user_payload = json.loads(messages[1]["content"])
    if "tickers" in user_payload:
        attributions = [
            {"ticker": item["ticker"], "reason": "社区多头关注短期走势与催化"}
            for item in user_payload["tickers"]
        ]
        content = json.dumps({"attributions": attributions}, ensure_ascii=False)
        return json_response({"choices": [{"finish_reason": "stop", "message": {"content": content}}]})
    posts = user_payload["posts"]
    scores = [
        {"post_id": post["post_id"], "polarity": 0.9, "emotion_state": "EUPHORIA_FOMO", "is_sarcasm": False,
         "sector": "TECH_GROWTH", "confidence": 0.9, "reason_short": "Synthetic bullish signal"}
        for post in posts
    ]
    content = json.dumps({"scores": scores})
    return json_response({"choices": [{"finish_reason": "stop", "message": {"content": content}}]})


def ledger_row(market, day, count_, cutoff=None, source_polarities=()):
    return LedgerEntry(
        market, day, cutoff or datetime.combine(day, time(23), timezone.utc),
        tuple((sector, count_ if sector is Sector.BROAD_MARKET else 0) for sector in Sector),
        text_emotion_index=52, volume_zscore_20d=0.35, anchor_score=50, composite_score=51,
        source_polarities=source_polarities,
    )


class DailyReportTests(unittest.TestCase):
    def setUp(self):
        temporary_root = Path(".runtime/tmp")
        temporary_root.mkdir(parents=True, exist_ok=True)
        self.runtime = Path(self.enterContext(TemporaryDirectory(dir=temporary_root)))
        self.enterContext(patch("socket.create_connection", side_effect=AssertionError("Live network is forbidden")))
        self.enterContext(patch("emotion_index.app.scoring.utc_now", return_value=NOW))
        self.enterContext(patch("emotion_index.app.daily_report.utc_now", return_value=NOW))
        self.enterContext(patch("emotion_index.integrations.capture.utc_now", return_value=NOW))
        self.enterContext(patch(
            "emotion_index.app.scoring.DeepSeekClient", partial(DeepSeekClient, clock=lambda: NOW, holidays=frozenset()),
        ))
        self.enterContext(patch(
            "emotion_index.integrations.consensus_store.DeepSeekClient",
            partial(DeepSeekClient, clock=lambda: NOW, holidays=frozenset()),
        ))
        self.deepseek = self.enterContext(patch(
            "emotion_index.integrations.deepseek_client.urlopen", side_effect=deepseek_reply,
        ))
        self.provider = self.enterContext(patch(
            "emotion_index.integrations.providers.http.urlopen", side_effect=self.public_api,
        ))
        self.enterContext(patch(
            "emotion_index.integrations.providers.cn_dragon_tiger.urlopen",
            side_effect=URLError("offline dragon-tiger fixture"),
        ))
        self.enterContext(patch("emotion_index.integrations.providers.cn_dragon_tiger.time.sleep"))
        self.enterContext(patch(
            "emotion_index.integrations.cn_industry_sync.urlopen",
            side_effect=AssertionError("Live CN industry network is forbidden"),
        ))
        self.enterContext(patch(
            "emotion_index.integrations.us_industry_sync.urlopen",
            side_effect=AssertionError("Live US industry network is forbidden"),
        ))
        self.smtp = self.enterContext(patch("emotion_index.integrations.notifier.smtplib.SMTP"))
        self.smtp.return_value.__enter__.return_value.send_message.return_value = {}
        self.bark = self.enterContext(patch(
            "emotion_index.integrations.notifier.urlopen", side_effect=lambda *args, **kwargs: json_response({"code": 200}),
        ))
        self.rclone = self.enterContext(patch("emotion_index.integrations.gdrive_sync.subprocess.run"))
        self.enterContext(patch.dict("os.environ", {
            **SMTP_ENV, **BARK_ENV, "DEEPSEEK_API_KEY": "fixture-deepseek-key",
            "EMOTION_INDEX_DAILY_LIMIT": "300",
            "EMOTION_INDEX_RCLONE_REMOTE": "workdrive", "EMOTION_INDEX_CN_MARKET_HOLIDAYS": "",
            "EMOTION_INDEX_US_MARKET_HOLIDAYS": "", "EMOTION_INDEX_SMTP_TLS": "starttls",
            "EMOTION_INDEX_SMTP_PORT": "587", "EMOTION_INDEX_DOUYIN_ENABLED": "0",
            "EMOTION_INDEX_HITHINK_API_KEY": "", "HITHINK_FINANCE_API_KEY": "",
            "EMOTION_INDEX_FINNHUB_API_KEY": "", "EMOTION_INDEX_FINNHUB_TOKEN": "",
        }))

    def public_api(self, request, timeout):
        url = urlsplit(request.full_url)
        if url.hostname == "public.api.bsky.app":
            posts = [
                {
                    "uri": f"at://did:fixture{number % 2}/post/{number}",
                    "author": {"did": f"did:fixture{number % 2}", "handle": f"author{number % 2}.example"},
                    "record": {"createdAt": (US_CAPTURE - timedelta(minutes=30)).isoformat(),
                               "text": f"FOMO bullish on $QQQ {number}"},
                    "likeCount": number,
                }
                for number in range(10)
            ]
            unrelated = {**posts[0], "uri": "at://did:fixture/post/90",
                         "record": {**posts[0]["record"], "text": "The weather is nice"}}
            repost = {**posts[0], "uri": "at://did:fixture/post/91"}
            return json_response({"feed": ([{"post": post} for post in posts] + [{"post": unrelated},
                                   {"post": repost, "reason": {"$type": "app.bsky.feed.defs#reasonRepost"}}])})
        if url.hostname == "api.stocktwits.com":
            return json_response({"messages": []})
        if url.hostname == "apewisdom.io":
            return json_response({"pages": 1, "results": [{"rank": 1, "ticker": "QQQ", "mentions": 14, "upvotes": 3}]})
        if request.full_url in US_RSS:
            stream = io.BytesIO(b"<rss><channel/></rss>")
            stream.code = 200
            return stream
        if request.full_url.startswith(WSCN_URL + "?"):
            return json_response({"data": {"items": []}})
        if request.full_url.startswith(SINA_URL + "?"):
            return json_response({"result": {"data": {"feed": {"list": []}}}})
        if request.full_url.startswith(EASTMONEY_URL + "?"):
            return json_response({"data": {"fastNewsList": []}})
        if url.hostname == "cnn-fixture.invalid":
            return json_response({"fear_and_greed": {"score": 30, "timestamp": US_CAPTURE.isoformat()}})
        if url.hostname == "cdn-api.cboe.com":
            rows = "\n".join(f"{day:%m/%d/%Y},20,30,18,{28 if day == DAY else 20}"
                             for day in (*prior_sessions(5), DAY))
            stream = io.BytesIO(("DATE,OPEN,HIGH,LOW,CLOSE\n" + rows + "\n").encode())
            stream.code = 200
            return stream
        if url.hostname == "query1.finance.yahoo.com":
            symbol = unquote(url.path.rsplit("/", 1)[1])
            days = (*prior_sessions(5), DAY)
            prices = {"^VIX": 28, "SPY": 99, "QQQ": 98, "XLF": 99, "IWM": 98, "XLU": 101}
            quote = {"close": [20 if symbol == "^VIX" else 100] * 5 + [prices[symbol]]}
            return json_response({"chart": {"error": None, "result": [{
                "timestamp": [datetime.combine(day, time(14, 30), timezone.utc).timestamp() for day in days],
                "indicators": {"quote": [quote]},
            }]}})
        if url.hostname == "web.ifzq.gtimg.cn":
            symbol = parse_qs(url.query)["param"][0].split(",")[0]
            close = "101" if symbol == "sh510880" else "104"
            rows = [[day.isoformat(), "99", "100", "101", "99", "100"] for day in prior_sessions(20)]
            rows.append([DAY.isoformat(), "100", close, "104", "99", "150"])
            key = "qfqday" if symbol in {"sh510880", "sh563300"} else "day"
            return json_response({"code": 0, "data": {symbol: {key: rows}}})
        if url.path == "/xueqiu":
            return json_response({}, 403)
        if url.path == "/cls":
            return cls_response(CN_CAPTURE - timedelta(minutes=30))
        raise AssertionError(f"Unexpected fixture request: {url.hostname}{url.path}")

    def capture(self, market, at, **options):
        ticks = count()
        env = {"EMOTION_INDEX_RSS_CN_CLS_URL": "https://feeds.invalid/cls",
               "EMOTION_INDEX_RSS_CN_XUEQIU_URL": "https://feeds.invalid/xueqiu",
               "EMOTION_INDEX_CNN_FEAR_GREED_URL": "https://cnn-fixture.invalid/fear-and-greed"}
        receipt = capture_market(
            market, self.runtime, env=env, clock=lambda: at + timedelta(seconds=next(ticks)), **options,
        )
        return json.loads(receipt.read_bytes())

    def cli_report(self, market, *options):
        with patch("emotion_index.app.cli.report_market", partial(report_market, runtime=self.runtime)), patch(
            "emotion_index.app.cli.deliver_report", partial(deliver_report, runtime=self.runtime),
        ), redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main(["report", "--market", market.value, *options]), 0)
        html_path, summary_path = map(Path, output.getvalue().splitlines())
        return html_path, summary_path

    def verify_report(self, html_path, json_path, market, day=DAY, session="close"):
        suffix = "_weekend" if session == "weekend" else ""
        self.assertEqual(html_path.name, f"EMOTION_{market.value}_{day}_{session}.html")
        self.assertEqual(json_path.name, f"emotion_summary_{market.value}_{day}{suffix}.json")
        html = html_path.read_text(encoding="utf-8")
        summary = json.loads(json_path.read_bytes())
        audit = re.search(r'<script id="emotion-index-audit" type="application/json">(.*?)</script>', html, flags=re.S)
        self.assertEqual(json.loads(audit[1]), summary)
        self.assertEqual(summary["schema_version"], 2)
        self.assertEqual(summary["market"], market.value)
        self.assertEqual(summary["trading_date"], day.isoformat())
        self.assertEqual(summary["session"], session)
        self.assertEqual(set(summary["sectors"]), {sector.value for sector in Sector if sector is not Sector.BROAD_MARKET})
        self.assertEqual(html.count('<th scope="row">'), 4)
        self.assertEqual(html.count("<svg"), 2)
        self.assertEqual(html.count("<script"), 1)
        html_without_favicon = re.sub(
            r'<link rel="icon" type="image/svg\+xml" href="data:image/svg\+xml,[^"]+">',
            "",
            html,
        )
        self.assertNotRegex(html_without_favicon, r'''(?i)(src|href)\s*=|@import|url\(''')
        self.assertIn("XHS_NOT_PROVIDED", html.split("</header>", 1)[0])
        return html, summary

    def test_cboe_vix_is_used_when_yahoo_has_no_bar_for_the_session(self):
        def stale_yahoo_vix(request, timeout):
            url = urlsplit(request.full_url)
            if url.hostname == "query1.finance.yahoo.com" and unquote(url.path).endswith("/^VIX"):
                return json_response({"chart": {"error": None, "result": [{
                    "timestamp": [datetime.combine(prior_sessions(1)[0], time(14, 30), timezone.utc).timestamp()],
                    "indicators": {"quote": [{"close": [20]}]},
                }]}})
            return self.public_api(request, timeout)

        self.provider.side_effect = stale_yahoo_vix
        self.capture(Market.US, US_CAPTURE)
        _, summary_path = self.cli_report(Market.US)
        anchor = json.loads(summary_path.read_bytes())["audit"]["anchor"]
        self.assertEqual(anchor["vix_source"], "cboe")
        self.assertIn("^VIX", anchor["eligible_observations"])

    def test_anchor_batches_choose_latest_visible_and_anchor_scope_preserves_social_alert(self):
        close = "102"

        def changing_price(request, timeout):
            url = urlsplit(request.full_url)
            if url.hostname == "web.ifzq.gtimg.cn":
                symbol = parse_qs(url.query)["param"][0].split(",")[0]
                if symbol == "sh000001":
                    rows = [[prior_sessions(1)[0].isoformat(), "100", "100"],
                            [DAY.isoformat(), "100", close]]
                    return json_response({"code": 0, "data": {symbol: {"day": rows}}})
            return self.public_api(request, timeout)

        self.provider.side_effect = changing_price
        morning = CN_CAPTURE - timedelta(minutes=15)
        self.capture(Market.CN, morning, append=True, scope="social")
        self.capture(Market.CN, morning, append=True, scope="anchors")
        close = "104"
        receipt = self.capture(Market.CN, CN_CAPTURE, append=True, scope="anchors")
        cutoff = parse_utc_timestamp(receipt["finished_at"], "finished_at")
        close = "120"
        self.capture(Market.CN, CN_CAPTURE + timedelta(minutes=5), append=True, scope="anchors")

        raw = self.runtime / "data" / "raw" / "CN"
        series, _, latest, audit = load_market_anchors(raw, Market.CN, DAY, cutoff)
        benchmark = next(item for item in series if item.symbol == "sh000001")
        self.assertEqual(benchmark.bars[-1].close, 104)
        self.assertGreater(benchmark.available_at, CN_CAPTURE)
        self.assertLessEqual(latest, cutoff)
        self.assertEqual((audit["batches_loaded"], audit["batches_late"], audit["late_responses"]), (2, 1, 7))

        report = report_market(Market.CN, self.runtime, cutoff_at=cutoff)
        self.assertEqual(report.summary["post_count"], 1)
        self.assertIn(XUEQIU_UNAUTHORIZED, report.summary["status_flags"])
        self.assertEqual(report.summary["audit"]["anchor"]["batches_late"], 1)

    def test_cn_anchor_audit_only_counts_the_requested_exchange_day(self):
        self.capture(Market.CN, CN_CAPTURE, append=True, scope="anchors")
        raw = self.runtime / "data" / "raw" / "CN"
        (raw / "cn_anchor" / f"{DAY}.json").write_text("{", encoding="utf-8")

        next_capture = CN_CAPTURE + timedelta(days=1)
        next_day = next_capture.date()
        social = self.capture(Market.CN, next_capture, append=True, scope="social")
        cutoff = parse_utc_timestamp(social["finished_at"], "finished_at")
        with patch("emotion_index.app.daily_report.utc_now", return_value=cutoff), patch(
            "emotion_index.app.scoring.utc_now", return_value=cutoff,
        ):
            report = report_market(Market.CN, self.runtime, capture_date=next_day)
        missing = report.summary["audit"]["anchor"]
        self.assertEqual(missing["status"], "SNAPSHOT_MISSING")
        self.assertEqual((missing["batches_loaded"], missing["batches_invalid"], missing["invalid_responses"]),
                         (0, 0, 0))

        anchor = self.capture(Market.CN, next_capture + timedelta(minutes=5), append=True, scope="anchors")
        _, _, _, late = load_market_anchors(raw, Market.CN, next_day, cutoff)
        self.assertEqual((late["status"], late["batches_loaded"], late["batches_late"]),
                         ("SNAPSHOT_AFTER_CUTOFF", 0, 1))
        anchor_cutoff = parse_utc_timestamp(anchor["finished_at"], "finished_at")
        _, _, _, loaded = load_market_anchors(raw, Market.CN, next_day, anchor_cutoff)
        self.assertEqual((loaded["status"], loaded["batches_loaded"]), ("VERIFIED", 1))

        (raw / "cn_anchor" / f"{next_day}.json").write_text("{", encoding="utf-8")
        _, _, _, invalid = load_market_anchors(raw, Market.CN, next_day, cutoff)
        self.assertEqual(invalid["status"], "SNAPSHOT_UNREADABLE_OR_INVALID")
        self.assertEqual((invalid["batches_invalid"], invalid["invalid_responses"]), (1, 1))

    def test_us_anchor_replay_does_not_count_next_exchange_day_as_late(self):
        self.capture(Market.US, US_CAPTURE, append=True, scope="anchors")
        next_capture = US_CAPTURE + timedelta(days=1)
        next_session = self.capture(Market.US, next_capture, append=True, scope="anchors")
        next_finish = parse_utc_timestamp(next_session["finished_at"], "finished_at")
        raw = self.runtime / "data" / "raw" / "US"
        for cutoff in (next_capture.replace(hour=0), next_finish):
            with self.subTest(cutoff=cutoff):
                _, _, latest, audit = load_market_anchors(raw, Market.US, DAY, cutoff)
                self.assertEqual(audit["status"], "VERIFIED")
                self.assertEqual((audit["batches_loaded"], audit["batches_late"], audit["late_responses"]),
                                 (1, 0, 0))
                self.assertLess(latest, next_capture)

    def test_us_and_cn_cli_reports_use_real_pipeline_with_mocked_external_services(self):
        us_receipt = self.capture(Market.US, US_CAPTURE, append=True, scope="all")
        cn_receipt = self.capture(Market.CN, CN_CAPTURE)
        us_ledger = EmotionLedger(Market.US, self.runtime)
        for index, day in enumerate(prior_sessions(25)):
            us_ledger.upsert(ledger_row(
                Market.US, day, 1 + index % 2,
                source_polarities=(("bluesky", 0.1), ("stocktwits", 0.1)),
            ))
        # The more recent session's replacement is unavailable at the report cutoff.
        previous_day = prior_sessions(1)[0]
        us_ledger.upsert(ledger_row(Market.US, previous_day, 999, NOW))
        score_market(Market.US, self.runtime, capture_date=DAY)
        self.assertEqual(self.deepseek.call_count, 1)
        us_paths = self.cli_report(Market.US, "--daily-limit", "20")
        us_html, us = self.verify_report(*us_paths, Market.US)
        self.assertEqual(us["cutoff_at"], us_receipt["finished_at"])
        self.assertEqual(us["scoring_mode"], "DEEPSEEK")
        self.assertEqual(us["audit"]["scoring"]["cache_hits"], 10)
        self.assertEqual(us["audit"]["scoring"]["daily_limit"], 20)
        self.assertEqual(sum(us["audit"]["scoring"]["sector_pre_routed_counts"].values()), 10)
        self.assertEqual(us["audit"]["scoring"]["deduplicated_same_text_count"], 0)
        self.assertEqual(us["audit"]["scoring"]["native_sentiment_counts"], {"BULLISH": 0, "BEARISH": 0})
        # 1 scoring request (cache miss in score_market); 10 QQQ posts < 15 gate so no consensus attribution call.
        self.assertEqual(self.deepseek.call_count, 1)
        self.assertEqual(us["post_count"], 10)
        self.assertEqual(us["audit"]["apewisdom_heat"]["ticker_count"], 1)
        self.assertEqual(us["audit"]["apewisdom_heat"]["tickers"][0]["ticker"], "QQQ")
        self.assertNotIn("apewisdom", us["audit"]["scoring"]["sources"])
        expected_us_text = polarity_to_index(0.9)
        self.assertAlmostEqual(us["text_emotion_index"], expected_us_text)
        self.assertEqual(us["platform_calibrations"]["bluesky"]["status"], "CALIBRATED")
        self.assertEqual(us["platform_calibrations"]["bluesky"]["window_days"], 20)
        self.assertAlmostEqual(us["platform_calibrations"]["bluesky"]["offset_points"], 0.0)
        self.assertAlmostEqual(us["source_polarities"]["bluesky"], 0.9)
        self.assertLess(us["market_anchor"]["anchor_score"], 45)
        self.assertEqual(us["volume_baseline_days"], 20)
        self.assertGreater(us["volume_zscore_20d"], 1.5)
        self.assertEqual(us["volume_flag"], "VOLUME_SPIKE")
        self.assertEqual(us["history"][0]["trading_date"], prior_sessions(21)[0].isoformat())
        self.assertEqual(us["history"][-1]["trading_date"], prior_sessions(2)[0].isoformat())
        self.assertEqual(us["divergence_flags"], [WEAK_MARKET, EUPHORIA])
        self.assertAlmostEqual(us["composite_score"], (expected_us_text + us["market_anchor"]["anchor_score"]) / 2)
        self.assertTrue(all(item["market_anchor"] is not None for item in us["sectors"].values()))
        # DeepSeek sector classification populates TECH_GROWTH even when tickers only mention broad QQQ.
        self.assertAlmostEqual(us["sectors"]["TECH_GROWTH"]["text_emotion_index"], expected_us_text)
        self.assertEqual(us["sectors"]["TECH_GROWTH"]["scored_post_count"], 10)
        for code in (WEAK_MARKET, EUPHORIA, "VOLUME_SPIKE"):
            self.assertIn(code, us_html)

        self.deepseek.side_effect = TimeoutError
        cn_html, cn = self.verify_report(*self.cli_report(Market.CN, "--notify", "--sync"), Market.CN)
        self.assertEqual(self.deepseek.call_count, 4)
        self.assertEqual(cn["cutoff_at"], cn_receipt["finished_at"])
        self.assertEqual(cn["scoring_mode"], "DEGRADED_LEXICON")
        self.assertEqual(cn["audit"]["scoring"]["daily_limit"], 300)
        self.assertEqual(cn["audit"]["apewisdom_heat"]["status"], "NOT_APPLICABLE")
        self.assertEqual(cn["volume_flag"], "WARMUP")
        self.assertIsNone(cn["volume_zscore_20d"])
        self.assertEqual(cn["post_count"], 1)
        self.assertEqual(cn["panic_ratio"], 1.0)
        self.assertEqual(cn["divergence_flags"], [RESILIENT_MARKET, PANIC])
        self.assertGreater(cn["market_anchor"]["anchor_score"], 55)
        self.assertTrue(all(item["market_anchor"] is not None for item in cn["sectors"].values()))
        self.assertIn(cn["scoring_mode"], cn_html.split("</header>", 1)[0])
        self.assertIn(XUEQIU_UNAUTHORIZED, cn["status_flags"])
        self.assertFalse((self.runtime / "data" / "raw" / "CN" / "xueqiu" / f"{DAY}.json").exists())
        self.assertLessEqual(parse_utc_timestamp(cn["market_anchor"]["available_at"], "anchor"),
                             parse_utc_timestamp(cn["cutoff_at"], "cutoff"))

        self.smtp.assert_called_once_with("mail.invalid", 587, timeout=15)
        connection = self.smtp.return_value.__enter__.return_value
        connection.starttls.assert_called_once()
        connection.login.assert_called_once_with("fixture-user", "fixture-smtp-password")
        sent = connection.send_message.call_args
        self.assertEqual(sent.kwargs["to_addrs"], ["first@example.invalid", "second@example.invalid"])
        attachment, = sent.args[0].iter_attachments()
        self.assertEqual(attachment.get_filename(), f"EMOTION_CN_{DAY}_close.html")
        self.assertEqual(attachment.get_content().rstrip("\n"), cn_html.rstrip("\n"))
        self.bark.assert_called_once()
        request = self.bark.call_args.args[0]
        self.assertEqual(request.full_url, "https://bark.invalid/push")
        self.assertEqual(set(json.loads(request.data)["body"].splitlines()),
                         {PANIC, "DEGRADED_LEXICON", XUEQIU_UNAUTHORIZED})
        self.assert_rclone_commands(dry_run=False)
        for secret in (SMTP_ENV["EMOTION_INDEX_SMTP_PASSWORD"], BARK_ENV["EMOTION_INDEX_BARK_KEY"],
                       "fixture-deepseek-key"):
            self.assertNotIn(secret, cn_html)
        self.assertEqual(len(EmotionLedger(Market.CN, self.runtime).path.read_bytes().splitlines()), 1)

        before = tuple(path.read_bytes() for path in us_paths)
        self.assertEqual(self.cli_report(Market.US), us_paths)
        self.assertEqual(tuple(path.read_bytes() for path in us_paths), before)
        self.assertEqual(self.deepseek.call_count, 4)
        self.assertEqual(len(us_ledger.path.read_bytes().splitlines()), 26)

    def test_cutoff_at_capture_start_excludes_later_responses_from_all_tracks(self):
        self.capture(Market.CN, CN_CAPTURE)
        result = report_market(Market.CN, self.runtime, cutoff_at=CN_CAPTURE).summary
        self.assertEqual(result["cutoff_at"], CN_CAPTURE.isoformat())
        self.assertEqual(result["scoring_mode"], "NO_POSTS")
        self.assertEqual(result["volume_flag"], "NO_SOURCE_DATA")
        self.assertEqual(result["audit"]["scoring"]["late_unavailable_count"], 1)
        self.assertNotIn("first_usable_at", result["audit"]["scoring"]["sources"]["cls"])
        self.assertEqual(result["audit"]["anchor"]["late_responses"], 7)
        self.assertIsNone(result["market_anchor"])
        self.assertIsNone(result["composite_score"])
        self.assertIsNone(result["volume_zscore_20d"])
        self.assertNotIn(XUEQIU_UNAUTHORIZED, result["status_flags"])
        self.deepseek.assert_not_called()
        recorded, = EmotionLedger(Market.CN, self.runtime).read_history(
            before=DAY + timedelta(days=1), cutoff_at=NOW,
        )
        self.assertEqual(recorded.volume_observations(), ())

    def capture_previous_morning(self):
        morning = CN_CAPTURE - timedelta(hours=30)
        self.provider.side_effect = lambda request, timeout: cls_response(morning - timedelta(minutes=10))
        receipt = self.capture(Market.CN, morning, append=True, scope="social")
        sources = {source["platform"]: source for source in receipt["platforms"]}
        self.assertEqual(sources["cls"]["status"], "CAPTURED")
        self.provider.side_effect = self.public_api

    def assert_missing_volume(self, result, cls_status):
        self.assertEqual(result["post_count"], 0)
        self.assertEqual(result["volume_flag"], "NO_SOURCE_DATA")
        self.assertIsNone(result["volume_zscore_20d"])
        cls = result["audit"]["scoring"]["sources"]["cls"]
        self.assertEqual(cls["status"], cls_status)
        self.assertEqual(cls["batches_loaded"], 0)
        self.assertNotIn("first_usable_at", cls)
        recorded, = EmotionLedger(Market.CN, self.runtime).read_history(
            before=DAY + timedelta(days=1), cutoff_at=NOW,
        )
        self.assertEqual(recorded.volume_observations(), ())
        self.deepseek.assert_not_called()

    def test_previous_utc_morning_cannot_supply_volume_when_today_sources_fail(self):
        self.capture_previous_morning()
        self.provider.side_effect = lambda request, timeout: json_response({}, 500)
        self.capture(Market.CN, CN_CAPTURE, append=True, scope="social")

        result = report_market(Market.CN, self.runtime).summary
        self.assert_missing_volume(result, "SNAPSHOT_MISSING")

    def test_previous_utc_morning_cannot_supply_volume_when_today_batch_is_late(self):
        self.capture_previous_morning()
        self.capture(Market.CN, CN_CAPTURE + timedelta(minutes=1), append=True, scope="social")

        result = report_market(Market.CN, self.runtime, cutoff_at=CN_CAPTURE).summary
        self.assert_missing_volume(result, "SNAPSHOT_AFTER_CUTOFF")

    def test_legacy_snapshot_uses_first_in_window_response_for_observed_zero_volume(self):
        self.capture(Market.CN, CN_CAPTURE, append=True, scope="anchors")
        window_start = CN_CAPTURE - timedelta(days=1)
        capture_start = window_start - timedelta(seconds=2)
        ticks = count()
        env = {
            "EMOTION_INDEX_RSS_CN_XUEQIU_URL": "https://feeds.invalid/first",
            "EMOTION_INDEX_RSS_CN_XUEQIU_USER_URL": "https://feeds.invalid/second",
        }

        def empty_feed(request, timeout):
            stream = io.BytesIO(b"<rss><channel></channel></rss>")
            stream.code = 200
            return stream

        self.provider.side_effect = empty_feed
        capture_market(Market.CN, self.runtime, env=env, scope="social",
                       clock=lambda: capture_start + timedelta(seconds=next(ticks)))
        result = report_market(Market.CN, self.runtime, cutoff_at=CN_CAPTURE).summary

        xueqiu = result["audit"]["scoring"]["sources"]["xueqiu"]
        self.assertEqual(xueqiu["first_usable_at"], window_start.isoformat())
        self.assertEqual(result["post_count"], 0)
        self.assertEqual(result["volume_flag"], "WARMUP")
        recorded, = EmotionLedger(Market.CN, self.runtime).read_history(
            before=DAY + timedelta(days=1), cutoff_at=NOW,
        )
        self.assertEqual(tuple(item.post_count for item in recorded.volume_observations()), (0,) * len(Sector))
        self.deepseek.assert_not_called()

    def test_retries_finish_a_staged_report_without_rescoring(self):
        self.capture(Market.US, US_CAPTURE)
        json_path = self.runtime / "artifacts" / "daily" / f"emotion_summary_US_{DAY}.json"

        def fail_commit(path, content):
            if path == json_path:
                raise OSError("simulated summary publication failure")
            return atomic_publish_bytes(path, content)

        with patch("emotion_index.app.daily_report.atomic_publish_bytes", side_effect=fail_commit):
            with self.assertRaisesRegex(OSError, "publication failure"):
                report_market(Market.US, self.runtime)
        self.assertFalse(json_path.exists())
        html_path = json_path.with_name(f"EMOTION_US_{DAY}_close.html")
        html_bytes = html_path.read_bytes()
        with patch("emotion_index.app.daily_report.collect_market_scores", side_effect=AssertionError):
            finished = report_market(Market.US, self.runtime)
            self.verify_report(finished.html_path, finished.summary_path, Market.US)
            self.assertEqual(html_path.read_bytes(), html_bytes)
            self.assertEqual(len(EmotionLedger(Market.US, self.runtime).path.read_bytes().splitlines()), 1)
            with self.assertRaisesRegex(ValueError, "cutoff_at"):
                report_market(Market.US, self.runtime, cutoff_at=US_CAPTURE)
        self.assertFalse((self.runtime / "tmp" / "daily" / json_path.name).exists())

    def test_scheduled_run_skips_configured_closures_and_never_reuses_yesterday(self):
        self.enterContext(patch("emotion_index.integrations.capture.utc_now", return_value=CN_CAPTURE))
        with patch.dict("os.environ", {"EMOTION_INDEX_CN_MARKET_HOLIDAYS": DAY.isoformat()}), patch(
            "emotion_index.app.cli.capture_market", side_effect=AssertionError("Holiday capture"),
        ), patch("emotion_index.app.cli.report_market", side_effect=AssertionError("Holiday report")):
            self.assertEqual(main(["capture", "--market", "CN", "--current-session"]), 0)
            self.assertEqual(main(["report", "--market", "CN", "--current-session"]), 0)
        self.provider.assert_not_called()
        self.capture(Market.CN, CN_CAPTURE - timedelta(days=3))
        with patch("emotion_index.app.cli.report_market", partial(report_market, runtime=self.runtime)), redirect_stderr(
            io.StringIO(),
        ) as errors, self.assertRaises(SystemExit) as failed:
            main(["report", "--market", "CN", "--current-session"])
        self.assertEqual(failed.exception.code, 2)
        self.assertIn(DAY.isoformat(), errors.getvalue())

    def test_us_close_uses_exchange_day_for_winter_and_summer_cross_utc_batches(self):
        for day, anchor_hour, report_hour in ((DAY, 22, 19), (date(2026, 6, 22), 21, 20)):
            with self.subTest(day=day):
                next_day = day + timedelta(days=1)
                anchor_at = datetime.combine(day, time(anchor_hour, 30), timezone.utc)
                report_at = datetime.combine(next_day, time(0, 30), timezone.utc)
                next_session_at = report_at.replace(hour=14)
                self.assertEqual(anchor_at.astimezone(market_timezone(Market.US)).strftime("%H:%M"), "17:30")
                self.assertEqual(report_at.astimezone(market_timezone(Market.US)).hour, report_hour)
                self.assertEqual(exchange_utc_dates(Market.US, day), (day, next_day))

                def public_api(request, timeout):
                    hostname = urlsplit(request.full_url).hostname
                    if hostname == "cnn-fixture.invalid":
                        return json_response({"fear_and_greed": {"score": 30, "timestamp": anchor_at.isoformat()}})
                    if hostname == "public.api.bsky.app":
                        return json_response({"feed": [{"post": {
                            "uri": f"at://did:cross-utc/post/{social_at.isoformat()}",
                            "author": {"did": "did:cross-utc"},
                            "record": {"createdAt": (social_at - timedelta(minutes=10)).isoformat(),
                                       "text": f"Bullish on $QQQ at {social_at.isoformat()}"},
                        }}]})
                    return self.public_api(request, timeout)

                self.provider.side_effect = public_api
                self.capture(Market.US, anchor_at, append=True, scope="anchors")
                social_at = report_at
                final_receipt = self.capture(Market.US, social_at, append=True, scope="social")
                social_at = next_session_at
                self.capture(Market.US, social_at, append=True, scope="social")
                raw = self.runtime / "data" / "raw" / "US"
                receipts = load_capture_receipts(raw, Market.US, day)
                self.assertEqual(len(receipts), 2)
                self.assertEqual(receipts[-1].finished_at.isoformat(), final_receipt["finished_at"])

                with patch("emotion_index.integrations.capture.utc_now", return_value=report_at):
                    self.assertEqual(scheduled_session_date(Market.US), day)
                    with patch.dict("os.environ", {"EMOTION_INDEX_US_MARKET_HOLIDAYS": day.isoformat()}):
                        self.assertIsNone(scheduled_session_date(Market.US))
                    now = next_session_at + timedelta(minutes=5)
                    with patch("emotion_index.app.scoring.utc_now", return_value=now), patch(
                        "emotion_index.app.daily_report.utc_now", return_value=now,
                    ):
                        scored = score_market(Market.US, self.runtime, capture_date=day)
                        self.assertEqual(scored["audit"]["eligible_posts"], 1)
                        self.assertLess(parse_utc_timestamp(scored["cutoff_at"], "cutoff"), next_session_at)
                        html_path, summary_path = self.cli_report(Market.US, "--current-session")
                _, summary = self.verify_report(html_path, summary_path, Market.US, day)
                self.assertEqual(summary["cutoff_at"], final_receipt["finished_at"])
                self.assertEqual(summary["post_count"], 1)
                self.assertIn("cnn_fear_and_greed", summary["audit"]["anchor"]["eligible_observations"])
                self.assertIsNotNone(summary["market_anchor"])

    def test_us_cross_utc_capture_without_receipt_and_cnn_local_timestamp(self):
        late = datetime.combine(DAY + timedelta(days=1), time(0, 30), timezone.utc)
        self.provider.side_effect = lambda request, timeout: (
            json_response({"fear_and_greed": {"score": 30, "timestamp": late.isoformat()}})
            if urlsplit(request.full_url).hostname == "cnn-fixture.invalid" else self.public_api(request, timeout)
        )
        self.capture(Market.US, late, append=True, scope="anchors")
        raw = self.runtime / "data" / "raw" / "US"
        receipt, = (raw / "_receipts" / late.date().isoformat()).glob("*.json")
        receipt.unlink()
        self.assertEqual(capture_dates(raw), {late.date()})
        self.assertTrue(has_session_capture(raw, Market.US, DAY))
        cutoff = late + timedelta(minutes=5)
        _, cnn, _, _ = load_market_anchors(raw, Market.US, DAY, cutoff)
        self.assertEqual(cnn.anchor_score, 30)
        with patch("emotion_index.app.daily_report.utc_now", return_value=cutoff), patch(
            "emotion_index.app.scoring.utc_now", return_value=cutoff,
        ):
            report = report_market(Market.US, self.runtime)
        self.assertEqual(report.summary["trading_date"], DAY.isoformat())

    def test_us_previous_evening_captures_cannot_publish_empty_next_day_report(self):
        next_day = DAY + timedelta(days=1)
        for hour in (0, 3):
            at = datetime.combine(next_day, time(hour, 30), timezone.utc)
            self.capture(Market.US, at, append=True, scope="social")

        raw = self.runtime / "data" / "raw" / "US"
        self.assertEqual(capture_dates(raw), {next_day})
        self.assertTrue(has_session_capture(raw, Market.US, DAY))
        self.assertFalse(has_session_capture(raw, Market.US, next_day))
        self.assertEqual(latest_report_date(raw, Market.US, "close"), DAY)

        now = datetime.combine(next_day, time(17), timezone.utc)
        with patch("emotion_index.integrations.capture.utc_now", return_value=now), patch(
            "emotion_index.app.daily_report.utc_now", return_value=now,
        ), patch("emotion_index.app.scoring.utc_now", return_value=now):
            with self.assertRaisesRegex(ValueError, f"{next_day} 暂无冻结采集记录"):
                report_market(Market.US, self.runtime, capture_date=next_day)
            with (
                patch("emotion_index.app.cli.report_market", partial(report_market, runtime=self.runtime)),
                redirect_stderr(io.StringIO()) as errors,
                self.assertRaises(SystemExit) as failed,
            ):
                main(["report", "--market", "US", "--current-session"])
            self.assertEqual(failed.exception.code, 2)
            self.assertIn(f"{next_day} 暂无冻结采集记录", errors.getvalue())
        self.assertFalse((self.runtime / "artifacts" / "daily").exists())
        self.assertFalse(EmotionLedger(Market.US, self.runtime).path.exists())

        adjacent_utc_day = next_day + timedelta(days=1)
        (raw / "bluesky" / f"{adjacent_utc_day}.json").write_text("{", encoding="utf-8")
        self.assertFalse(has_session_capture(raw, Market.US, next_day))
        self.assertEqual(latest_report_date(raw, Market.US, "close"), DAY)

    def test_latest_close_requires_evidence_beyond_a_previous_sunday_capture(self):
        sunday_capture = datetime.combine(DAY, time(0, 30), timezone.utc)
        self.capture(Market.US, sunday_capture, append=True, scope="social")
        raw = self.runtime / "data" / "raw" / "US"
        with self.assertRaisesRegex(ValueError, "暂无此会话的冻结快照"):
            latest_report_date(raw, Market.US, "close")
        self.assertEqual(latest_report_date(raw, Market.US, "weekend"), DAY - timedelta(days=1))

        (raw / "bluesky" / f"{DAY}.json").write_text("{", encoding="utf-8")
        self.assertTrue(has_session_capture(raw, Market.US, DAY))
        self.assertEqual(latest_report_date(raw, Market.US, "close"), DAY)

    def test_sunday_reports_use_independent_artifacts_and_read_only_ledger(self):
        day = DAY - timedelta(days=1)
        for market, at in ((Market.CN, datetime.combine(day, time(14, 30), timezone.utc)),
                           (Market.US, datetime.combine(DAY, time(0, 30), timezone.utc))):
            with self.subTest(market=market):
                published = at - timedelta(minutes=10)

                def social_api(request, timeout):
                    url = urlsplit(request.full_url)
                    if url.hostname == "public.api.bsky.app":
                        return json_response({"feed": [{"post": {
                            "uri": f"at://did:weekend/post/{index}", "author": {"did": "did:weekend"},
                            "record": {"createdAt": published.isoformat(), "text": text},
                        }} for index, text in enumerate(("Bullish surge on $SMH", "Panic selloff in $XLF"))]})
                    if url.path == "/cls":
                        return cls_response(published)
                    return self.public_api(request, timeout)

                self.provider.side_effect = social_api
                ledger = EmotionLedger(market, self.runtime)
                prior_pols = (("bluesky", 0.0), ("stocktwits", 0.0)) if market is Market.US else ()
                for index, prior in enumerate(prior_sessions(5)):
                    ledger.upsert(ledger_row(market, prior, index + 1, source_polarities=prior_pols))
                before = ledger.path.read_bytes()
                receipt = self.capture(market, at, append=True, scope="social")
                self.assertFalse(any(source["platform"].endswith("_anchor") for source in receipt["platforms"]))
                now = at + timedelta(minutes=5)
                with patch("emotion_index.integrations.capture.utc_now", return_value=now), patch(
                    "emotion_index.app.daily_report.utc_now", return_value=now,
                ), patch("emotion_index.app.scoring.utc_now", return_value=now), patch.dict(
                    "os.environ", {f"EMOTION_INDEX_{market.value}_MARKET_HOLIDAYS": day.isoformat(),
                                   "DEEPSEEK_API_KEY": ""},
                ), patch.object(EmotionLedger, "upsert", side_effect=AssertionError("Weekend ledger write")), patch(
                    "emotion_index.app.daily_report.load_market_anchors", side_effect=AssertionError("Weekend anchors"),
                ):
                    self.assertIsNone(scheduled_session_date(market))
                    self.assertEqual(scheduled_session_date(market, session="weekend"), day)
                    html_path, summary_path = self.cli_report(market, "--current-session", "--session", "weekend",
                                                              "--notify")
                    self.assertEqual(report_market(market, self.runtime, session="weekend").summary_path, summary_path)
                self.assertEqual(ledger.path.read_bytes(), before)
                self.assertFalse(summary_path.with_name(f"emotion_summary_{market.value}_{day}.json").exists())
                html, summary = self.verify_report(html_path, summary_path, market, day, "weekend")
                self.assertEqual(summary["cutoff_at"], receipt["finished_at"])
                self.assertEqual(summary["provenance"], "POINT_IN_TIME_VERIFIED")
                self.assertEqual(summary["audit"]["anchor"]["status"], "WEEKEND_MARKET_CLOSED")
                self.assertEqual(summary["audit"]["anchor"]["eligible_observations"], [])
                self.assertIsNone(summary["market_anchor"])
                self.assertIsNone(summary["composite_score"])
                self.assertEqual(summary["volume_baseline_days"], 5)
                self.assertEqual(len(summary["history"]), 5)
                self.assertIn("周日晚间情绪报告（开盘前瞻）", html)
                self.assertIn("周末休市 · 不计入 20 日交易日声量基线", html)
                self.assertIn("客观盘面锚：周末休市不采集", html)
                self.assertIn(f'{summary["text_emotion_index"]:.2f}<small>/ 100</small>', html.split("</header>")[0])
                if market is Market.US:
                    self.assertRegex(html, r"风格温度：.*最热.*文本极性.*最冷.*文本极性")
                message = self.smtp.return_value.__enter__.return_value.send_message.call_args.args[0]
                subject = f"{market.value} 股市周日晚间情绪报告 · {day}"
                self.assertEqual(message["Subject"], subject)
                body = message.get_body(preferencelist=("plain",)).get_content()
                self.assertEqual(body.splitlines()[:2], [
                    subject, f'大盘社交文本极性 {summary["text_emotion_index"]:.2f} / 100（周末休市，无盘面锚）',
                ])

    def test_weekend_cli_skips_weekdays_and_uses_social_scope(self):
        with patch("emotion_index.app.cli.capture_market") as capture, patch(
            "emotion_index.app.cli.report_market",
        ) as report:
            for command in ("capture", "report"):
                self.assertEqual(main([command, "--market", "US", "--current-session", "--session", "weekend"]), 0)
            capture.assert_not_called()
            report.assert_not_called()
            sunday_et = datetime.combine(DAY, time(0, 30), timezone.utc)
            with patch("emotion_index.integrations.capture.utc_now", return_value=sunday_et), redirect_stdout(
                io.StringIO(),
            ):
                self.assertEqual(main(["capture", "--market", "US", "--current-session", "--session", "weekend"]), 0)
            capture.assert_called_once_with(Market.US, append=False, scope="social")

    def assert_rclone_commands(self, *, dry_run):
        directories = [("data/raw", "raw"), ("data/ledger", "ledger"),
                       ("artifacts/daily", "artifacts/daily"), ("cache", "cache")]
        self.assertEqual(self.rclone.call_count, len(directories))
        for call, (source, dest) in zip(self.rclone.call_args_list, directories, strict=True):
            arguments = ["rclone", "copy", str(self.runtime / source), f"workdrive:EmotionIndex/{dest}",
                         "--exclude", ".*.tmp"]
            if dest == "cache":
                arguments += ["--exclude", "*.sqlite-{journal,wal,shm}"]
            if dry_run:
                arguments.append("--dry-run")
            self.assertEqual(call.args, (arguments,))
            self.assertEqual(call.kwargs, {"check": True, "timeout": 1800})

    def test_sync_preview_and_failed_backup_preserve_raw_then_success_prunes(self):
        self.capture(Market.US, US_CAPTURE)
        report = report_market(Market.US, self.runtime)
        platform = self.runtime / "data" / "raw" / "US" / "bluesky"
        remove = platform / f"{DAY - timedelta(days=60)}.json"
        keep = platform / f"{DAY - timedelta(days=59)}.json"
        unknown = platform / "unrelated.json"
        receipt = (platform.parent / "_receipts" / (DAY - timedelta(days=60)).isoformat()
                   / ("a" * 32 + ".json"))
        old_batch = platform / (DAY - timedelta(days=60)).isoformat() / "223000Z_abcdef01.json"
        old_mixed_batch = platform / (DAY - timedelta(days=61)).isoformat() / "223000Z_abcdef02.json"
        unknown_nested = old_mixed_batch.with_name("unrelated.json")
        keep_batch = platform / (DAY - timedelta(days=59)).isoformat() / old_batch.name
        for path in (remove, keep, unknown, receipt, old_batch, old_mixed_batch, unknown_nested, keep_batch):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"synthetic raw")
        deliver_report(report, self.runtime, notify=True, sync=True, dry_run=True, prune_raw=True)
        self.assert_rclone_commands(dry_run=True)
        self.smtp.assert_not_called()
        self.bark.assert_not_called()
        self.assertTrue(remove.exists())
        self.assertTrue(old_batch.exists())
        self.rclone.reset_mock()
        self.rclone.side_effect = subprocess.CalledProcessError(1, ["rclone"])
        with self.assertRaisesRegex(OSError, "rclone"):
            deliver_report(report, self.runtime, sync=True, prune_raw=True)
        self.assertTrue(remove.exists())
        self.assertTrue(receipt.exists())
        self.assertTrue(old_batch.exists())
        self.rclone.reset_mock(side_effect=True)
        deliver_report(report, self.runtime, sync=True, prune_raw=True)
        self.assert_rclone_commands(dry_run=False)
        self.assertFalse(remove.exists())
        self.assertFalse(receipt.parent.exists())
        self.assertFalse(old_batch.parent.exists())
        self.assertFalse(old_mixed_batch.exists())
        self.assertTrue(keep.exists())
        self.assertTrue(unknown.exists())
        self.assertTrue(keep_batch.exists())
        self.assertTrue(unknown_nested.exists())

    def test_notifier_ignores_other_flags_and_sends_all_documented_alerts(self):
        notify_report("subject", "body", "<html></html>", "fixture.html", (WEAK_MARKET, "XHS_NOT_PROVIDED"),
                      env=BARK_ENV)
        self.bark.assert_not_called()
        for flag in sorted(BARK_FLAGS):
            notify_report("subject", "body", "<html></html>", "fixture.html", (flag,), env=BARK_ENV)
            self.assertEqual(json.loads(self.bark.call_args.args[0].data)["body"], flag)
        self.assertEqual(self.bark.call_count, 5)
        self.smtp.side_effect = OSError("fixture-smtp-password")
        self.bark.reset_mock()
        with self.assertRaisesRegex(OSError, "^日报通知失败：SMTP$"):
            notify_report("subject", "body", "<html></html>", "fixture.html", (EUPHORIA,),
                          env={**SMTP_ENV, **BARK_ENV})
        self.bark.assert_called_once()

    def test_json_audit_cannot_close_the_script_element(self):
        self.capture(Market.US, US_CAPTURE)
        summary = report_market(Market.US, self.runtime).summary
        summary["audit"]["test"] = "</script><img src=example.invalid>"
        html = render_daily_html(json.dumps(summary))
        self.assertNotIn("<img", html)
        payload = html.split('type="application/json">', 1)[1].split("</script>", 1)[0]
        self.assertEqual(json.loads(payload), summary)

    def test_daily_html_explains_sectors_sources_and_warmup_for_both_markets(self):
        self.capture(Market.US, US_CAPTURE)
        self.capture(Market.CN, CN_CAPTURE)
        us_html, us_summary = self.verify_report(*self.cli_report(Market.US), Market.US)
        cn_html, cn_summary = self.verify_report(*self.cli_report(Market.CN), Market.CN)
        us_body = us_html.split('<script id="emotion-index-audit"', 1)[0]
        cn_body = cn_html.split('<script id="emotion-index-audit"', 1)[0]

        for rendered in (us_body, cn_body):
            self.assertIn("今日核心解读", rendered)
            self.assertIn("四大风格板块温度与划分说明", rendered)
            self.assertIn("数据来源与采集透明度", rendered)
            self.assertIn("方法论与指标口径手册", rendered)
            self.assertIn("声量基线冷启动预热中", rendered)
            self.assertIn("北京时间", rendered)
            self.assertEqual(rendered.count("近期热议标的："), 4)
            self.assertNotIn("代表路由标的：", rendered)
            self.assertNotIn("代表路由代码", rendered)

        cn_anchors = ["sh000001", "sh000300", "sh000688", "sh510880", "sh512800", "sh563300", "sz399006"]
        self.assertEqual(cn_summary["audit"]["anchor"]["eligible_observations"], cn_anchors)
        self.assertIn("创业板指 + 科创50", cn_body)
        self.assertIn("上证指数 + 沪深300 量比加权涨跌", cn_body)
        self.assertIn("全市场行业词典动态归类", cn_body)
        self.assertIn("近期热议样本累积中", cn_body)
        self.assertNotIn("科创50 ETF / 中际旭创", cn_body)
        self.assertNotIn("银行 ETF / 证券 ETF", cn_body)
        self.assertNotIn("红利 ETF / 长江电力", cn_body)
        self.assertNotIn("中证2000 / 中证2000 ETF", cn_body)
        self.assertIn(
            "客观盘面锚已校验标的（7 个）：上证指数、沪深300、科创50、红利 ETF、银行 ETF、中证2000 ETF、创业板指",
            cn_body,
        )
        for code in (*cn_anchors, "588000.SH", "512800.SH", "512880.SH", "510880.SH", "932000.CSI", "563300.SH"):
            self.assertNotIn(code, cn_body)

        us_anchors = ["cnn_fear_and_greed", "IWM", "QQQ", "SPY", "XLF", "XLU", "^VIX"]
        self.assertEqual(us_summary["audit"]["anchor"]["eligible_observations"], us_anchors)
        self.assertIn("标普500 ETF + CNN 恐慌贪婪指数 + VIX 恐慌指数水平及 5 日变动", us_body)
        self.assertIn("全市场行业词典动态归类", us_body)
        self.assertNotIn("半导体 ETF / 英伟达", us_body)
        self.assertNotIn("罗素2000 ETF / ARK创新 ETF / 特斯拉", us_body)
        self.assertIn(
            "客观盘面锚已校验标的（7 个）：CNN 恐慌贪婪指数、罗素2000 ETF、纳指100 ETF、标普500 ETF、"
            "金融板块 ETF、公用事业 ETF、VIX 恐慌指数",
            us_body,
        )
        self.assertIn("板块锚取对应代表 ETF（纳指100 ETF / 金融板块 ETF / 公用事业 ETF / 罗素2000 ETF）", us_body)
        self.assertIn("Reddit 散户热度榜", us_body)
        qqq_chip = '<b>纳指100 ETF</b> <span class="ticker-code">$QQQ</span> <em>14 提及</em>'
        self.assertEqual(us_body.count(qqq_chip), 1)
        self.assertNotIn("CNN Fear", us_body)
        self.assertNotRegex(
            us_body.replace(qqq_chip, "", 1),
            r"\b(?:cnn_fear_and_greed|SPY|QQQ|XLF|XLU|IWM|SMH|NVDA|AVGO|MU|COHR|XLI|JPM|XOM|FCX|"
            r"SCHD|TLT|XLV|PG|ARKK|TSLA|PLTR|MSTR)\b|\^VIX",
        )

    def test_us_daily_html_uses_ticker_name_fallbacks_and_escapes_heat_text(self):
        self.capture(Market.US, US_CAPTURE)
        summary = report_market(Market.US, self.runtime).summary
        tickers = [
            {"ticker": "QQQ", "name": "Invesco QQQ Trust", "mentions": 14},
            {"ticker": "GME", "name": "GameStop", "mentions": 9},
            {"ticker": "XYZ", "mentions": 4},
            {"ticker": "ABC", "name": " abc ", "mentions": 2},
            {"ticker": "X<Y", "name": "Alpha & <Beta>", "mentions": "1<2"},
        ]
        summary["audit"]["apewisdom_heat"] = {"ticker_count": len(tickers), "tickers": tickers}
        rendered = render_daily_html(json.dumps(summary))
        body, payload = rendered.split('<script id="emotion-index-audit" type="application/json">', 1)
        self.assertIn('<b>纳指100 ETF</b> <span class="ticker-code">$QQQ</span> <em>14 提及</em>', body)
        self.assertNotIn("Invesco QQQ Trust", body)
        self.assertIn('<b>GameStop</b> <span class="ticker-code">$GME</span> <em>9 提及</em>', body)
        self.assertIn("<b>$XYZ</b> <em>4 提及</em>", body)
        self.assertIn("<b>$ABC</b> <em>2 提及</em>", body)
        self.assertIn(
            '<b>Alpha &amp; &lt;Beta&gt;</b> <span class="ticker-code">$X&lt;Y</span> <em>1&lt;2 提及</em>',
            body,
        )
        self.assertEqual(json.loads(payload.split("</script>", 1)[0]), summary)

    def test_daily_html_escapes_unknown_anchors_and_handles_empty_observations(self):
        self.capture(Market.CN, CN_CAPTURE)
        summary = report_market(Market.CN, self.runtime).summary
        cases = (
            (["sh000001", '未知<&">'], "（2 个）：上证指数、未知&lt;&amp;&quot;&gt;"),
            ([], "（0 个）：暂无"),
        )
        for symbols, expected in cases:
            with self.subTest(symbols=symbols):
                summary["audit"]["anchor"]["eligible_observations"] = symbols
                rendered = render_daily_html(json.dumps(summary))
                body, payload = rendered.split('<script id="emotion-index-audit" type="application/json">', 1)
                self.assertIn(f'<p class="footnote">客观盘面锚已校验标的{expected}</p>', body)
                self.assertEqual(json.loads(payload.split("</script>", 1)[0]), summary)

    def test_cn_daily_report_weights_and_displays_taoguba_with_missing_sources(self):
        def community_rss(request, timeout):
            if request.full_url == "https://feeds.invalid/taoguba/zongban?limit=20":
                published = CN_CAPTURE - timedelta(minutes=20)
                stream = io.BytesIO((
                    f"<rss><channel><item><link>https://forum.invalid/cn/1</link><title>盘中观察</title>"
                    f"<pubDate>{published.isoformat()}</pubDate></item></channel></rss>"
                ).encode())
                stream.code = 200
                return stream
            return self.public_api(request, timeout)

        self.provider.side_effect = community_rss
        capture_market(Market.CN, self.runtime, clock=lambda: CN_CAPTURE, env={
            "EMOTION_INDEX_RSS_CN_CLS_URL": "https://feeds.invalid/cls",
            "EMOTION_INDEX_RSS_CN_TAOGUBA_URL": "https://feeds.invalid/taoguba/zongban?limit=20",
        })
        html, summary = self.verify_report(*self.cli_report(Market.CN), Market.CN)
        weights = summary["effective_weights"]
        self.assertEqual(set(weights), {"cls", "taoguba"})
        self.assertAlmostEqual(weights["cls"], 0.10 / 0.34)
        self.assertAlmostEqual(weights["taoguba"], 0.24 / 0.34)
        self.assertEqual(set(summary["missing_automatic_platforms"]), {"chinese_news", "xueqiu", "jisilu", "douyin"})
        self.assertNotIn(DOUYIN_AUTH_REQUIRED, summary["status_flags"])
        source = summary["audit"]["scoring"]["sources"]["taoguba"]
        self.assertEqual((source["status"], source["parsed_posts"]), ("VERIFIED", 1))
        row, = (row for row in re.findall(r"<tr>.*?</tr>", html) if 'class="plat-name">淘股吧社区' in row)
        self.assertIn("A 股短线与题材散户讨论", row)
        self.assertIn("<span>71%</span>", row)

    def test_douyin_daily_report_scores_video_and_comment_and_displays_source(self):
        stamp = int((CN_CAPTURE - timedelta(minutes=5)).timestamp())
        video_id = "7715348833504382217"
        video = {"ok": True, "data": {"err_no": 0, "data": {"video_list": [
            {"item_id": video_id, "title": "中际旭创走势", "create_time": stamp},
        ]}}}
        comment = {"ok": True, "data": {"result": {"err_no": 0, "data": {"comments": [
            {"cid": "7715350241360724771", "text": "光模块板块值得关注", "create_time": stamp},
        ]}}}}

        def douyin(args, **options):
            payload = video if args[1] == "search" else comment
            return subprocess.CompletedProcess(args, 0, json.dumps(payload).encode(), b"")

        env = {"EMOTION_INDEX_RSS_CN_CLS_URL": "https://feeds.invalid/cls",
               "EMOTION_INDEX_DOUYIN_ENABLED": "1", "EMOTION_INDEX_DOUYIN_BIN": "fixture-douyin"}
        with (
            patch("emotion_index.integrations.providers.douyin.subprocess.run", side_effect=douyin),
            patch("emotion_index.integrations.providers.douyin.sleep"),
        ):
            capture_market(Market.CN, self.runtime, clock=lambda: CN_CAPTURE, env=env, scope="social")
        html, summary = self.verify_report(*self.cli_report(Market.CN), Market.CN)
        self.assertAlmostEqual(summary["effective_weights"]["douyin"], 0.15 / 0.25)
        self.assertEqual(summary["audit"]["scoring"]["sector_pre_routed_counts"]["TECH_GROWTH"], 2)
        self.assertIn('class="plat-name">抖音搜索', html)
        self.assertIn("短视频文案与评论区散户情绪", html)
        self.assertNotIn(DOUYIN_AUTH_REQUIRED, summary["status_flags"])

    def test_douyin_auth_banner_and_bark_use_latest_eligible_platform_receipts(self):
        morning = CN_CAPTURE - timedelta(minutes=20)
        self.capture(Market.CN, morning, append=True, scope="social")
        directory = self.runtime / "data" / "raw" / "CN" / "_receipts" / DAY.isoformat()

        def single_source_receipt(platform, reason, minute):
            timestamp = (morning + timedelta(minutes=minute)).isoformat()
            atomic_publish_bytes(directory / f"fixture-{minute}.json", json.dumps({
                "schema_version": 1, "market": "CN", "capture_date": DAY.isoformat(),
                "started_at": timestamp, "finished_at": timestamp,
                "platforms": [{"platform": platform, "responses": [{"reason": reason}]}],
            }).encode())

        single_source_receipt("douyin", DOUYIN_AUTH_REQUIRED, 5)
        single_source_receipt("xueqiu", None, 10)
        self.capture(Market.CN, CN_CAPTURE, append=True, scope="anchors")
        single_source_receipt("douyin", None, 30)
        report = report_market(Market.CN, self.runtime, cutoff_at=CN_CAPTURE + timedelta(minutes=1))
        self.assertIn(DOUYIN_AUTH_REQUIRED, report.summary["status_flags"])
        self.assertNotIn(XUEQIU_UNAUTHORIZED, report.summary["status_flags"])
        self.assertIn("抖音 CLI 登录凭据过期或缺失", report.html)
        self.assertNotIn("douyin", report.summary["effective_weights"])
        deliver_report(report, self.runtime, notify=True)
        self.bark.assert_called_once()
        self.assertIn(DOUYIN_AUTH_REQUIRED, json.loads(self.bark.call_args.args[0].data)["body"].splitlines())

    def test_yahoo_duplicate_same_day_timestamps_keep_latest_bar_and_recovered_xueqiu_clears_alert(self):
        # Yahoo chart API often appends a second intraday/close timestamp for the latest session.
        original_api = self.public_api

        def api_with_dup_yahoo_and_recovered_xueqiu(request, timeout):
            url = urlsplit(request.full_url)
            if url.hostname == "query1.finance.yahoo.com":
                symbol = unquote(url.path.rsplit("/", 1)[1])
                days = (*prior_sessions(5), DAY)
                prices = {"^VIX": 28, "SPY": 99, "QQQ": 98, "XLF": 99, "IWM": 98, "XLU": 101}
                stamps = [datetime.combine(day, time(14, 30), timezone.utc).timestamp() for day in days]
                stamps.append(datetime.combine(DAY, time(20, 0), timezone.utc).timestamp())
                closes = [20 if symbol == "^VIX" else 100] * 5 + [prices[symbol] + 0.5, prices[symbol]]
                return json_response({"chart": {"error": None, "result": [{
                    "timestamp": stamps, "indicators": {"quote": [{"close": closes}]},
                }]}})
            if url.path == "/xueqiu":
                xml = (
                    f"<rss><channel><item><guid>xq-ok</guid><title>科技股反弹</title>"
                    f"<pubDate>{(CN_CAPTURE - timedelta(minutes=20)).isoformat()}</pubDate>"
                    "</item></channel></rss>"
                )
                stream = io.BytesIO(xml.encode())
                stream.code = 200
                return stream
            return original_api(request, timeout)

        # First CN capture gets Xueqiu 403; second CN capture recovers after cookie renewal.
        self.capture(Market.CN, CN_CAPTURE)
        self.provider.side_effect = api_with_dup_yahoo_and_recovered_xueqiu
        self.capture(Market.CN, CN_CAPTURE + timedelta(minutes=2))
        cn_summary = report_market(Market.CN, self.runtime).summary
        self.assertNotIn(XUEQIU_UNAUTHORIZED, cn_summary["status_flags"])

        self.capture(Market.US, US_CAPTURE)
        us_summary = report_market(Market.US, self.runtime).summary
        self.assertIsNotNone(us_summary["market_anchor"])
        self.assertEqual(us_summary["audit"]["anchor"]["invalid_responses"], 0)


class LedgerAndAnchorTests(unittest.TestCase):
    def test_ledger_concurrent_upserts_replace_once_and_filter_at_cutoff(self):
        temporary_root = Path(".runtime/tmp")
        temporary_root.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=temporary_root) as temp:
            runtime = Path(temp)
            ledger = EmotionLedger(Market.US, runtime)
            days = prior_sessions(10)
            entries = [ledger_row(Market.US, day, idx) for idx, day in enumerate(days)]
            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(ledger.upsert, entries + list(reversed(entries))))
            before = ledger.path.read_bytes()
            ledger.upsert(entries[0])
            self.assertEqual(ledger.path.read_bytes(), before)
            updated = replace(entries[-1], cutoff_at=NOW, composite_score=60)
            ledger.upsert(updated)
            self.assertEqual(ledger.read_history(before=DAY, cutoff_at=US_CAPTURE), tuple(entries[:-1]))
            self.assertEqual(ledger.read_history(before=DAY, cutoff_at=NOW)[-1], updated)
            self.assertEqual(len(ledger.path.read_bytes().splitlines()), 10)
            self.assertEqual(EmotionLedger(Market.CN, runtime).read_history(before=DAY, cutoff_at=NOW), ())
            with self.assertRaisesRegex(ValueError, "earlier cutoff"):
                ledger.upsert(entries[-1])

    def test_anchor_uses_vix_five_session_change_and_excludes_stale_or_late_components(self):
        bars = tuple(DailyBar(day, 20, None) for day in prior_sessions(5))
        vix = MarketSeries("^VIX", US_CAPTURE, (*bars, DailyBar(DAY, 25, None)))
        stale = MarketSeries("QQQ", US_CAPTURE, bars)
        late = MarketSeries("SPY", NOW, (*bars, DailyBar(DAY, 1000, None)))
        cnn = MarketAnchor(Market.US, DAY, NOW, 100)
        anchor, = build_market_anchors(Market.US, DAY, US_CAPTURE, (vix, stale, late), cnn)
        self.assertAlmostEqual(anchor.anchor_score, 15.0)
        self.assertEqual(anchor.available_at, US_CAPTURE)
        self.assertEqual(build_market_anchors(Market.US, DAY, US_CAPTURE, (stale, late), cnn), ())

    def test_cn_anchor_uses_twenty_day_mean_volume_to_confirm_price_direction(self):
        bars = tuple(DailyBar(day, 100, 100) for day in prior_sessions(20))
        ordinary = MarketSeries("sh000300", CN_CAPTURE, (*bars, DailyBar(DAY, 102, 100)))
        busy = replace(ordinary, bars=(*bars, DailyBar(DAY, 102, 160)))
        mean_anchor, = build_market_anchors(Market.CN, DAY, CN_CAPTURE, (ordinary,))
        busy_anchor, = build_market_anchors(Market.CN, DAY, CN_CAPTURE, (busy,))
        self.assertAlmostEqual(mean_anchor.anchor_score, 70)
        self.assertAlmostEqual(busy_anchor.anchor_score, 80)


class ExchangeTimeTests(unittest.TestCase):
    def test_fallback_handles_spring_gap_autumn_fold_and_utc_bounds(self):
        eastern = _UsEasternFallback()
        for utc, hhmm, name, fold in (
            ("2026-03-08T06:59:59+00:00", "01:59:59", "EST", 0),
            ("2026-03-08T07:00:00+00:00", "03:00:00", "EDT", 0),
            ("2026-11-01T05:59:59+00:00", "01:59:59", "EDT", 0),
            ("2026-11-01T06:00:00+00:00", "01:00:00", "EST", 1),
            ("2026-11-01T07:00:00+00:00", "02:00:00", "EST", 0),
        ):
            with self.subTest(utc=utc):
                stamp = datetime.fromisoformat(utc)
                local = stamp.astimezone(eastern)
                self.assertEqual((local.strftime("%H:%M:%S"), local.tzname(), local.fold), (hhmm, name, fold))
                self.assertEqual(local.astimezone(timezone.utc), stamp)
        gap = datetime(2026, 3, 8, 2, 30, tzinfo=eastern)
        self.assertEqual(gap.utcoffset(), timedelta(hours=-5))
        self.assertEqual(gap.replace(fold=1).utcoffset(), timedelta(hours=-4))
        with patch("emotion_index.integrations.capture.ZoneInfo", side_effect=ZoneInfoNotFoundError):
            self.assertIsInstance(market_timezone(Market.US), _UsEasternFallback)
            for day, hours in ((date(2026, 3, 8), 23), (date(2026, 11, 1), 25)):
                start, end = market_session_utc_bounds(Market.US, day)
                self.assertEqual(end - start + timedelta(microseconds=1), timedelta(hours=hours))
        self.assertEqual(exchange_utc_dates(Market.CN, DAY), (DAY - timedelta(days=1), DAY))
        with self.assertRaisesRegex(ValueError, "session"):
            scheduled_session_date(Market.CN, session="invalid")


class SystemdTemplateTests(unittest.TestCase):
    def test_calendar_and_service_commands_match_market_sessions(self):
        directory = Path(__file__).resolve().parents[1] / "deploy" / "systemd"
        shanghai, new_york, weekdays = "Asia/Shanghai", "America/New_York", "Mon..Fri"
        schedule = (
            ("cn-intraday", weekdays, shanghai, "08:15 09:30 11:35 13:30 15:05 18:30 20:30", "social"),
            ("cn-capture", weekdays, shanghai, "16:00", "all"),
            ("cn-report", weekdays, shanghai, "22:30", "social report"),
            ("cn-weekend-capture", "Sun", shanghai, "12:00 16:00 19:30", "social"),
            ("cn-weekend-report", "Sun", shanghai, "22:30", "social report"),
            ("us-intraday", weekdays, new_york, "07:00 09:30 12:30 15:30 18:45 22:30", "social"),
            ("us-capture", weekdays, new_york, "17:30", "all"),
            ("us-daily", "Tue..Sat", shanghai, "08:30", "social report"),
            ("us-weekend-capture", "Sun", new_york, "12:00 16:00 18:45", "social"),
            ("us-weekend-report", "Mon", shanghai, "08:30", "social report"),
        )
        names = {f"emotion-index-{name}" for name, *_ in schedule}
        for extension in ("timer", "service"):
            self.assertEqual({path.stem for path in directory.glob(f"*.{extension}")}, names)
        for service, days, zone, times, actions in schedule:
            with self.subTest(service=service):
                timer = (directory / f"emotion-index-{service}.timer").read_text()
                calendars = [line for line in timer.splitlines() if line.startswith("OnCalendar=")]
                self.assertEqual(calendars, [f"OnCalendar={days} *-*-* {time_}:00 {zone}" for time_ in times.split()])
                self.assertIn("Persistent=false", timer)
                self.assertIn("AccuracySec=1s", timer)
                unit = (directory / f"emotion-index-{service}.service").read_text()
                self.assertIn("EnvironmentFile=/etc/emotion-index/emotion-index.env", unit)
                self.assertIn("Type=oneshot", unit)
                if service == "us-daily":
                    self.assertIn("After=network-online.target emotion-index-us-capture.service", unit)
                market = service[:2].upper()
                session = " --session weekend" if "weekend" in service else ""
                opts = f"--market {market} --current-session{session}"
                prefix = ("ExecStart=/usr/bin/flock /opt/emotion-index/.runtime/tmp/scheduled.lock "
                          "/opt/emotion-index/.venv/bin/emotion-index ")
                expected = [
                    f"{prefix}report {opts} --notify --sync --prune-raw --publish-site" if action == "report"
                    else f"{prefix}capture {opts} --append --scope {action}"
                    for action in actions.split()
                ]
                self.assertEqual([line for line in unit.splitlines() if line.startswith("ExecStart=")], expected)
                self.assertNotIn("--allow-peak", unit)


if __name__ == "__main__":
    unittest.main()
