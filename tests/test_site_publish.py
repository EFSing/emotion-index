import io
import json
import os
import re
import subprocess
import unittest
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from datetime import date, datetime
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from emotion_index.app.cli import main
from emotion_index.app.daily_report import deliver_report, report_market
from emotion_index.app.site_publish import publish_site
from emotion_index.domain.catalog import SECTOR_ORDER
from emotion_index.domain.ledger import LedgerEntry
from emotion_index.domain.market import Market, Sector
from emotion_index.integrations.file_lock import file_lock
from emotion_index.integrations.gdrive_sync import sync_to_gdrive
from emotion_index.integrations.ledger import EmotionLedger
from emotion_index.integrations.pages_publish import PagesPublishError, publish_pages, validate_site_bundle
from emotion_index.integrations.site_store import load_site_inputs
from emotion_index.reporting.site_assets import FAVICON_DATA_URI, FAVICON_SVG, SITE_JS
from emotion_index.reporting.site_html import render_site_html
from emotion_index.research.site_projection import build_public_site_summary, build_site_view_model


GENERATED = "2026-12-07T19:00:00+00:00"
EARLY, PREV, CLOSE, WEEKEND = "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-06"
ROBOTS = '<meta name="robots" content="noindex,nofollow">'
MARKER = '<script id="emotion-site-data" type="application/json">'
HEAT_ROWS = [
    {
        "ticker": "SPY" if rank == 1 else f"STK{rank}",
        "name": "SPDR S&amp;P 500 ETF Trust" if rank == 1 else f"Issuer {rank}",
        "rank": rank, "mentions": 501 - rank, "upvotes": 100,
        "sector": "BROAD_MARKET", "post_text": "hidden ApeWisdom text",
    }
    for rank in range(1, 501)
]


def summary(market, day, *, session="close", score=56):
    anchor = {"anchor_score": score - 3, "available_at": day + "T22:00:00Z",
              "response_path": "/opt/emotion-index/raw.json"}
    track = {
        "composite_score": score, "text_emotion_index": score + 3, "market_anchor": anchor,
        "volume_zscore_20d": 1.4, "volume_baseline_days": 20, "volume_flag": None,
        "euphoria_ratio": 0.25, "panic_ratio": 0.05, "post_count": 13, "scored_post_count": 11,
        "divergence_flags": [],
    }
    if session == "weekend":
        track.update(composite_score=None, market_anchor=None)
    sources = {
        "xueqiu": {"status": "VERIFIED", "parsed_posts": 13, "batches_loaded": 2, "invalid_rows": 1},
        "douyin": {"status": "SNAPSHOT_UNREADABLE_OR_INVALID"},
        "chinese_news": {"status": "SNAPSHOT_AFTER_CUTOFF"},
        "xhs": {"status": "SNAPSHOT_MISSING", "raw_text": "private XHS sample"},
        "C:\\Users\\someone\\feeds": {"status": "VERIFIED"},
    }
    return {
        "schema_version": 2, "market": market, "trading_date": day, "session": session,
        "window_start": day + "T00:00:00Z", "cutoff_at": day + "T23:00:00Z", "history": [],
        **track,
        "effective_weights": {"xueqiu": 1, "hidden-platform": 0.9}, "status_flags": ["DEGRADED_LEXICON", "hidden_flag"],
        "sectors": {
            code: {**track, "effective_weights": {"xueqiu": 1},
                   "divergence_flags": ["EXTREME_EUPHORIA_WARNING"] if code == "TECH_GROWTH" else []}
            for code in SECTOR_ORDER
        },
        "audit": {
            "scoring": {"sources": sources, "text": "private post content", "author_id": "private_author"},
            "anchor": {"status": "VERIFIED", "eligible_observations": ["SPY", "sh000001", "D:/ChatGPT/private"],
                       "batches_loaded": 2, "bad_field": "/etc/emotion-index/.env"},
            "apewisdom_heat": {"tickers": HEAT_ROWS} if market == "US" else {},
        },
        "private": "secret@example.invalid",
    }


def ledger_entry(market, day, *, score=44):
    return LedgerEntry(
        market, date.fromisoformat(day), datetime.fromisoformat(day + "T23:00:00Z"),
        tuple((sector, 8 if sector is Sector.BROAD_MARKET else 1) for sector in Sector),
        text_emotion_index=score + 3, volume_zscore_20d=0.4, anchor_score=score - 3, composite_score=score,
    )


def view(us=(), cn=(), us_ledger=(), cn_ledger=(), **kwargs):
    return build_site_view_model(us, cn, us_ledger, cn_ledger, generated_at_iso=GENERATED, **kwargs)


def json_script(html_text):
    return re.search(r"(?s)" + re.escape(MARKER) + r"(.*?)</script>", html_text).group(1)


class SiteProjectionTests(unittest.TestCase):
    def test_market_views_merge_sessions_and_stay_public(self):
        us_close, us_weekend = summary("US", CLOSE), summary("US", WEEKEND, session="weekend")
        us_weekend["divergence_flags"] = ["SOCIAL_PANIC_VS_MARKET_RESILIENT"]
        model = view(
            [us_close, us_weekend, summary("US", PREV, session="weekend"), summary("US", EARLY)],
            [summary("CN", CLOSE, session="weekend"), summary("CN", CLOSE, score=64)],
            [ledger_entry(Market.US, EARLY), ledger_entry(Market.US, PREV), ledger_entry(Market.US, CLOSE)],
            [ledger_entry(Market.CN, PREV, score=59)],
            max_days=2, max_snapshots=3,
        )
        us, cn = (model["markets"][code] for code in ("US", "CN"))
        self.assertEqual(model["schema_version"], 1)
        self.assertEqual(model["generated_at_utc"], GENERATED)
        self.assertEqual(model["generated_at_beijing"], "2026-12-08T03:00:00+08:00")
        self.assertEqual((us["latest"]["trading_date"], us["latest"]["session"]), (WEEKEND, "weekend"))
        self.assertEqual(us["latest_close"]["trading_date"], CLOSE)
        self.assertEqual(cn["latest"]["session"], "close")
        self.assertEqual(cn["latest"], cn["latest_close"])
        self.assertEqual([s["trading_date"] for s in us["snapshots"]], [WEEKEND, CLOSE, PREV])
        self.assertEqual([s["session"] for s in cn["snapshots"]], ["close", "weekend"])
        self.assertEqual(us["deltas"], {
            "prev_date": PREV, "composite_delta": 12.0, "text_delta": 12.0,
            "anchor_delta": 12.0, "volume_z_delta": 1.0,
        })
        self.assertEqual(us["series"]["dates"], [PREV, CLOSE])
        self.assertEqual(us["series"]["composite_score"], [44.0, 56.0])
        self.assertEqual(us["series"]["post_count"], [8, 13])
        self.assertEqual(us["series"]["euphoria_ratio"], [None, 0.25])
        self.assertEqual(us["series"]["panic_ratio"], [None, 0.05])
        for sector in SECTOR_ORDER:
            metadata = us["latest_close"]["sectors"][sector]
            self.assertTrue(all(metadata[key] for key in (
                "name_zh", "name_en", "scope_zh", "anchor_zh",
            )))
            self.assertIsInstance(metadata["top_tickers"], list)
            self.assertNotIn("representative_tickers", metadata)
            for metric in ("composite_score", "text_emotion_index", "anchor_score"):
                self.assertEqual(us["series"]["sectors"][sector][metric], [None, metadata[metric]])
        self.assertEqual(len(us["latest"]["apewisdom_top"]), 15)
        self.assertEqual(len(us["latest_close"]["apewisdom_top"]), 15)
        self.assertEqual([len(s["apewisdom_top"]) for s in us["snapshots"]], [15, 10, 10])
        self.assertEqual(us["latest"]["apewisdom_top"][0]["name"], "SPDR S&P 500 ETF Trust")
        self.assertNotIn("apewisdom_top", cn["latest"])
        self.assertEqual(us["latest"]["platforms"][0]["parsed_posts"], 13)
        self.assertEqual(us["latest"]["platforms"][0]["batches_loaded"], 2)
        self.assertEqual(us["latest"]["platforms"][0]["effective_weight"], 1.0)
        self.assertEqual(us["latest"]["platforms"][0]["invalid_rows"], 1)
        self.assertEqual(cn["latest"]["anchor_audit"]["eligible_observations"], ["sh000001"])
        self.assertTrue(all("<" not in text for text in us["latest"]["takeaways"]))

        overview = model["overview"]
        self.assertEqual(overview["us_latest_date"], WEEKEND)
        self.assertEqual(overview["cn_latest_score"], 64.0)
        self.assertIsNone(overview["score_spread_us_minus_cn"])
        self.assertEqual(overview["health"], {"verified": 2, "missing": 2, "warn": 2, "danger": 2, "total_platforms": 8})
        self.assertIn(("US", "SOCIAL_PANIC_VS_MARKET_RESILIENT", "warn"),
                      [(a["market"], a["code"], a["level"]) for a in overview["active_alerts"]])
        self.assertIn(("CN", "EXTREME_EUPHORIA_WARNING", "danger"),
                      [(a["market"], a["code"], a["level"]) for a in overview["active_alerts"]])

        html = render_site_html(model)
        public = build_public_site_summary(model)
        html_bytes, summary_bytes = validate_site_bundle(html, public)
        self.assertEqual(json.loads(json_script(html_bytes.decode())), model)
        self.assertEqual(json.loads(summary_bytes), public)
        self.assertEqual(public["markets"]["CN"]["sectors"]["TECH_GROWTH"], 64.0)
        self.assertEqual(public["markets"]["US"]["session"], "weekend")
        self.assertEqual(public["markets"]["US"]["post_count"], 13)
        self.assertEqual(public["markets"]["US"]["health"]["total_platforms"], 4)
        for marker in ("private", "hidden", "author_id", "response_path", "post_text", "STK500", "/opt/"):
            self.assertNotIn(marker.encode(), html_bytes + summary_bytes)

    def test_empty_market_ledger_only_zero_limits_and_spread(self):
        empty = view()
        self.assertEqual(empty["overview"]["health"]["total_platforms"], 0)
        for market in empty["markets"].values():
            self.assertFalse(market["has_data"])
            self.assertIsNone(market["latest"])
            self.assertIsNone(market["latest_close"])
            self.assertEqual(market["series"]["dates"], [])
        one_market = view(us_ledger=[ledger_entry(Market.US, CLOSE)])
        self.assertTrue(one_market["markets"]["US"]["has_data"])
        self.assertFalse(one_market["markets"]["CN"]["has_data"])
        self.assertIsNone(one_market["markets"]["US"]["deltas"]["prev_date"])
        self.assertEqual(one_market["markets"]["US"]["series"]["dates"], [CLOSE])
        limited = view([summary("US", CLOSE)], [summary("CN", CLOSE, score=51)], max_days=0, max_snapshots=0)
        self.assertEqual(limited["overview"]["score_spread_us_minus_cn"], 5.0)
        self.assertEqual(limited["markets"]["CN"]["series"]["dates"], [])
        self.assertEqual(limited["markets"]["US"]["snapshots"], [])
        self.assertIsNotNone(limited["markets"]["US"]["latest"])

    def test_snapshot_scoring_mode_only_exposes_allowed_values(self):
        raw = summary("CN", CLOSE)
        self.assertIsNone(view(cn=[raw])["markets"]["CN"]["latest"]["scoring_mode"])
        for mode, expected in (
            ("DEEPSEEK", "DEEPSEEK"),
            ("DEGRADED_LEXICON", "DEGRADED_LEXICON"),
            ("LEXICON", "LEXICON"),
            ("DEEPSEEK_API_KEY", None),
            (["DEEPSEEK"], None),
        ):
            with self.subTest(mode=mode):
                model = view(cn=[{**raw, "scoring_mode": mode}, summary("CN", PREV)])
                market = model["markets"]["CN"]
                self.assertEqual(market["latest"]["scoring_mode"], expected)
                self.assertEqual(market["snapshots"][0]["scoring_mode"], expected)
                self.assertIsNone(market["snapshots"][1]["scoring_mode"])

    def test_untrusted_issuer_names_and_numeric_fields(self):
        raw = summary("US", CLOSE)
        raw["composite_score"] = float("nan")
        raw["euphoria_ratio"] = "0.5"
        raw["audit"]["apewisdom_heat"]["tickers"] = [
            {"ticker": "SPY", "name": "contact&#64;person.invalid"},
            {"ticker": "QQQ", "name": "sk-syntheticsecret"},
            {"ticker": "file:///tmp/name", "name": "rejected"},
            {"ticker": "DIA", "name": "&#60;/script&#62;"},
        ]
        latest = view([raw])["markets"]["US"]["latest"]
        self.assertIsNone(latest["composite_score"])
        self.assertIsNone(latest["euphoria_ratio"])
        self.assertEqual([item["name"] for item in latest["apewisdom_top"]], ["SPY", "QQQ", "DIA"])


class SiteGateTests(unittest.TestCase):
    def setUp(self):
        model = view()
        self.html = render_site_html(model)
        self.public = build_public_site_summary(model)

    def test_embed_escapes_script_closer_and_utf8_round_trips(self):
        model = view()
        model["example"] = "研究 </script> <b>示例</b>"
        html = render_site_html(model)
        self.assertIn("<\\/script>", html)
        self.assertEqual(json.loads(json_script(html))["example"], model["example"])
        approved, _ = validate_site_bundle(html, self.public)
        self.assertIn("双市场情绪指数看板".encode(), approved)

    def test_rejects_missing_or_unreliable_html_metadata(self):
        for page in (
            "", self.html.replace(ROBOTS, ""), self.html.replace(ROBOTS, f"<!-- {ROBOTS} -->"),
            self.html.replace(ROBOTS, ROBOTS + '<meta name="robots" content="index">'),
            self.html.replace(MARKER, '<script type="application/json">'),
            self.html.replace(MARKER, '<div id="emotion-site-data"></div>' + MARKER),
            self.html.replace("</script>", ""), self.html.replace(MARKER, "<template>" + MARKER),
        ):
            with self.subTest(page=page[:35]), self.assertRaises(PagesPublishError):
                validate_site_bundle(page, self.public)

    def test_rejects_malformed_nonfinite_and_ambiguous_json(self):
        source = json_script(self.html)
        for bad_json in ('{"schema_version":1', "[]", '{"schema_version":true}', '{"schema_version":2}',
                         '{"schema_version":1,"schema_version":1}', '{"schema_version":1,"value":NaN}',
                         '{"schema_version":1,"value":Infinity}', '{"schema_version":1,"value":1e400}'):
            with self.subTest(bad_json=bad_json), self.assertRaises(PagesPublishError):
                validate_site_bundle(self.html.replace(source, bad_json), self.public)
        for bad_summary in ({}, {"schema_version": True}, {**self.public, "value": float("inf")}):
            with self.subTest(bad_summary=bad_summary), self.assertRaises(PagesPublishError):
                validate_site_bundle(self.html, bad_summary)

    def test_rejects_private_values_and_json_fields_on_both_surfaces(self):
        fragments = (
            "sk-syntheticABC123", "bEaReR synthetic-credential", "xq_a_token",
            "EMOTION_INDEX_SMTP_PASSWORD", "EMOTION_INDEX_BARK_KEY", "DEEPSEEK_API_KEY",
            "Cookie: sid=abc", "/opt/emotion-index", "/var/lib/emotion-index/cache",
            "/etc/emotion-index/env", r"C:\Users\someone\Downloads", r"D:\ChatGPT\projects\emotion-index",
            "file:///tmp/data", "site-user@example.invalid",
        )
        for marker in fragments:
            with self.subTest(marker=marker):
                page = self.html.replace("</main>", f"<span>{marker}</span></main>")
                with self.assertRaises(PagesPublishError) as plaintext:
                    validate_site_bundle(page, self.public)
                self.assertNotIn(marker, str(plaintext.exception))
                with self.assertRaises(PagesPublishError):
                    validate_site_bundle(self.html, {**self.public, "detail": marker})
        for private_field in ("post_text", "author_id", "cookie", "password", "device_key"):
            with self.subTest(private_field=private_field), self.assertRaises(PagesPublishError):
                validate_site_bundle(self.html, {**self.public, "details": [{private_field: "arbitrary"}]})
        source = json_script(self.html)
        encoded_secret = r'{"schema_version":1,"detail":"sk\u002dsyntheticABC123"}'
        with self.assertRaises(PagesPublishError):
            validate_site_bundle(self.html.replace(source, encoded_secret), self.public)
        with self.assertRaises(PagesPublishError):
            validate_site_bundle(self.html, {**self.public, "note": "custom-fixture-key"},
                                 forbidden_secrets=("custom-fixture-key",))
        with patch.dict(os.environ, {"EMOTION_INDEX_RSS_CN_XUEQIU_COOKIE": "opaque-fixture"}):
            with self.assertRaises(PagesPublishError):
                validate_site_bundle(self.html, {**self.public, "note": "opaque-fixture"})


class SiteIntegrationTests(unittest.TestCase):
    def setUp(self):
        scratch = Path(".runtime/tmp").resolve()
        scratch.mkdir(parents=True, exist_ok=True)
        self.root = Path(self.enterContext(TemporaryDirectory(prefix="site-test-", dir=scratch)))
        self.runtime = self.root / "runtime"
        self.enterContext(patch.dict(os.environ, {
            "EMOTION_INDEX_PAGES_REMOTE_URL": "", "EMOTION_INDEX_PAGES_BRANCH": "",
            "EMOTION_INDEX_RCLONE_LOCK_FILE": "", "RCLONE_CONFIG": "",
        }))

    def write_summary(self, name, content):
        path = self.runtime / "artifacts" / "daily" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")
        return path

    def test_loads_frozen_data_without_modify_or_creating_ledger(self):
        legacy = summary("US", CLOSE)
        legacy.pop("session")
        first = self.write_summary(f"emotion_summary_US_{CLOSE}.json", legacy)
        self.write_summary(f"emotion_summary_CN_{WEEKEND}_weekend.json", summary("CN", WEEKEND, session="weekend"))
        self.write_summary(f"emotion_summary_CN_{CLOSE}.json", summary("US", CLOSE))
        self.write_summary(f"emotion_summary_US_{PREV}.json", "not JSON")
        self.write_summary("emotion_summary_US_2026-02-31.json", summary("US", "2026-02-31"))
        self.write_summary(f"emotion_summary_CN_{EARLY}.json", {**summary("CN", EARLY), "schema_version": 1})
        self.write_summary(f"emotion_summary_CN_{PREV}_copy.json", "ignored filename")
        us_ledger = EmotionLedger(Market.US, self.runtime)
        row = ledger_entry(Market.US, EARLY)
        us_ledger.upsert(row)
        ledger_files = list((self.runtime / "data" / "ledger").iterdir())
        original = first.read_bytes()
        with patch("emotion_index.integrations.site_store.utc_now", return_value=datetime.fromisoformat(GENERATED)):
            inputs = load_site_inputs(self.runtime)
        self.assertEqual(inputs.generated_at_iso, GENERATED)
        self.assertEqual(inputs.invalid_summary_count, 4)
        self.assertEqual([item["session"] for item in inputs.summaries[Market.US]], ["close"])
        self.assertEqual([item["session"] for item in inputs.summaries[Market.CN]], ["weekend"])
        self.assertEqual(inputs.ledgers, {Market.US: (row,), Market.CN: ()})
        self.assertEqual(first.read_bytes(), original)
        self.assertEqual(ledger_files, list((self.runtime / "data" / "ledger").iterdir()))
        self.assertFalse(EmotionLedger(Market.CN, self.runtime).lock.exists())

    def test_repeated_push_to_local_bare_remote_has_one_root_and_exact_files(self):
        remote = self.root / "offline bare repository.git"
        subprocess.run(["git", "init", "--bare", "--quiet", str(remote)], check=True, timeout=15)
        git = ["git", "-C", str(remote)]
        prior = None
        for score in (51, 67):
            model = view([summary("US", CLOSE, score=score)])
            html, public = render_site_html(model), build_public_site_summary(model)
            with patch.dict(os.environ, {"GIT_DIR": str(remote), "GIT_INDEX_FILE": str(self.root / "unused")}):
                published = publish_pages(html, public, remote_url=str(remote), favicon_svg=FAVICON_SVG)
            self.assertTrue(published.pushed)
            self.assertNotEqual(published.commit, prior)
            prior = published.commit
            ref = "refs/heads/gh-pages"
            ancestry = subprocess.check_output(
                [*git, "rev-list", "--parents", ref], text=True, timeout=15,
            ).splitlines()
            self.assertEqual(ancestry, [published.commit])
            names = subprocess.check_output(
                [*git, "ls-tree", "--name-only", ref], text=True, timeout=15,
            ).splitlines()
            self.assertEqual(set(names), {"index.html", ".nojekyll", "dashboard-summary.json", "favicon.svg"})
            approved_html, approved_json = validate_site_bundle(html, public)
            self.assertEqual(subprocess.check_output([*git, "show", f"{ref}:index.html"], timeout=15), approved_html)
            self.assertEqual(subprocess.check_output([*git, "show", f"{ref}:dashboard-summary.json"], timeout=15),
                             approved_json)
            self.assertEqual(subprocess.check_output([*git, "show", f"{ref}:.nojekyll"], timeout=15), b"")
            self.assertEqual(subprocess.check_output([*git, "show", f"{ref}:favicon.svg"], timeout=15),
                             FAVICON_SVG.encode("utf-8"))
        self.assertFalse((self.root / "unused").exists())

    def test_pages_rejects_unsafe_destinations_and_hides_push_error(self):
        model = view()
        html, public = render_site_html(model), build_public_site_summary(model)
        for branch in ("", "main", "MASTER", "Head", "-release", "refs/heads/release", "release..pages"):
            with self.subTest(branch=branch), self.assertRaises(PagesPublishError):
                publish_pages(html, public, dry_run=True, branch=branch)
        for remote in (None, "--dangerous-option", "private\nrepository", "git@example.invalid:\x1fprivate"):
            with self.subTest(remote=remote), self.assertRaises(PagesPublishError):
                publish_pages(html, public, remote_url=remote)
        missing = self.root / "hidden-remote-fixture.git"
        with self.assertRaisesRegex(PagesPublishError, "Git") as error:
            publish_pages(html, public, remote_url=str(missing))
        self.assertNotIn(missing.name, str(error.exception))

    def test_pages_resolves_ssh_command_in_order_and_only_for_push(self):
        model = view()
        html, public = render_site_html(model), build_public_site_summary(model)
        real_run = subprocess.run
        pushes = []

        def git_run(command, **kwargs):
            if "push" not in command:
                self.assertNotIn("GIT_SSH_COMMAND", kwargs["env"])
                return real_run(command, **kwargs)
            pushes.append((command[-5:], kwargs["env"]["GIT_SSH_COMMAND"], kwargs["timeout"]))
            return subprocess.CompletedProcess(command, 0, stdout="")

        with patch("emotion_index.integrations.pages_publish.subprocess.run", side_effect=git_run), patch.dict(
            os.environ, {"GIT_SSH_COMMAND": "ambient ssh", "EMOTION_INDEX_PAGES_SSH_COMMAND": "configured ssh"},
        ):
            target = "git@example.invalid:project/dashboard.git"
            publish_pages(html, public, remote_url=target)
            publish_pages(html, public, remote_url=target, ssh_command="explicit ssh")
            publish_pages(html, public, remote_url=target, dry_run=True)
            with patch.dict(os.environ, {"EMOTION_INDEX_PAGES_SSH_COMMAND": ""}):
                publish_pages(html, public, remote_url=target)
        args = ["push", "--force", "--", target, "HEAD:refs/heads/gh-pages"]
        self.assertEqual(pushes, [
            (args, "configured ssh", 120), (args, "explicit ssh", 120), (args, "ambient ssh", 120),
        ])

    def test_rclone_copy_runs_inside_the_shared_lock_with_each_path_precedence(self):
        (self.runtime / "data" / "raw").mkdir(parents=True)
        config = self.root / "shared" / "rclone.conf"
        override = self.root / "override.lock"
        for explicit, configured, expected in (
            ("", str(config), config.with_name("rclone.lock")),
            (str(override), str(config), override),
            ("", "", self.runtime / "tmp" / "rclone.lock"),
        ):
            events = []

            @contextmanager
            def lock(path):
                self.assertEqual(path, expected)
                with file_lock(path):
                    events.append("locked")
                    yield
                    events.append("released")

            def run(command, *, check, timeout):
                self.assertEqual(events, ["locked"])
                self.assertEqual(command[:2], ["rclone", "copy"])
                self.assertEqual(command[-1], "--dry-run")
                self.assertTrue(check and timeout == 1800)
                events.append("copy")

            with self.subTest(path=expected), patch.dict(
                os.environ, {"RCLONE_CONFIG": configured, "EMOTION_INDEX_RCLONE_LOCK_FILE": explicit},
            ), patch("emotion_index.integrations.gdrive_sync.file_lock", side_effect=lock), patch(
                "emotion_index.integrations.gdrive_sync.subprocess.run", side_effect=run,
            ):
                sync_to_gdrive(self.runtime, dry_run=True)
            self.assertEqual(events, ["locked", "copy", "released"])
            self.assertTrue(expected.is_file())

    def test_cli_dry_run_uses_local_outputs_and_explicit_push_requires_remote(self):
        raw = summary("US", CLOSE)
        self.write_summary(f"emotion_summary_US_{CLOSE}.json", raw)
        EmotionLedger(Market.US, self.runtime).upsert(ledger_entry(Market.US, PREV))
        html = self.root / "site.html"
        summary_path = self.root / "summary.json"
        with patch("emotion_index.app.cli.publish_site", partial(publish_site, self.runtime)), redirect_stdout(
            io.StringIO(),
        ) as output:
            self.assertEqual(main(["publish-site", "--dry-run", "--max-days", "1", "--branch", "dashboard",
                                   "--output", str(html), "--summary-output", str(summary_path)]), 0)
        self.assertRegex(output.getvalue().splitlines()[-1], r"^dashboard: [0-9a-f]{40,64}$")
        model = json.loads(json_script(html.read_text(encoding="utf-8")))
        self.assertEqual(model["markets"]["US"]["series"]["dates"], [CLOSE])
        self.assertEqual(json.loads(summary_path.read_bytes())["markets"]["US"]["trading_date"], CLOSE)
        with patch("emotion_index.app.cli.publish_site", partial(publish_site, self.runtime)), redirect_stderr(
            io.StringIO(),
        ) as error, self.assertRaises(SystemExit) as status:
            main(["publish-site", "--push"])
        self.assertEqual(status.exception.code, 2)
        self.assertIn("EMOTION_INDEX_PAGES_REMOTE_URL", error.getvalue())

    def test_report_cli_builds_locally_and_sync_survives_pages_failure(self):
        daily_json = self.write_summary(f"emotion_summary_CN_{CLOSE}.json", summary("CN", CLOSE))
        original = daily_json.read_bytes()
        daily_html = daily_json.with_name(f"EMOTION_CN_{CLOSE}_close.html")
        site_dir = self.runtime / "artifacts" / "site"
        command = ["report", "--market", "CN", "--capture-date", CLOSE, "--publish-site", "--sync"]
        with (
            patch("emotion_index.app.cli.report_market", partial(report_market, runtime=self.runtime)),
            patch("emotion_index.app.cli.deliver_report", partial(deliver_report, runtime=self.runtime)),
            patch("emotion_index.app.daily_report.sync_to_gdrive") as sync,
            patch("emotion_index.app.site_publish.publish_pages", side_effect=PagesPublishError("fixture push failed"))
            as pages,
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(main(command), 0)
            pages.assert_not_called()
            sync.assert_called_once_with(self.runtime, dry_run=False)
            self.assertTrue(daily_html.is_file())
            self.assertEqual(daily_json.read_bytes(), original)
            self.assertTrue((site_dir / "index.html").is_file())
            data = json.loads((site_dir / "dashboard-summary.json").read_bytes())
            self.assertEqual(data["markets"]["CN"]["trading_date"], CLOSE)
            sync.reset_mock()
            with patch.dict(os.environ, {"EMOTION_INDEX_PAGES_REMOTE_URL": "offline-fixture"}), redirect_stderr(
                io.StringIO(),
            ) as error, self.assertRaises(SystemExit) as status:
                main(command)
            self.assertEqual(status.exception.code, 2)
            self.assertIn("fixture push failed", error.getvalue())
            pages.assert_called_once()
            sync.assert_called_once_with(self.runtime, dry_run=False)
            self.assertEqual(daily_json.read_bytes(), original)


class SiteHtmlRenderTests(unittest.TestCase):
    @staticmethod
    def _collect_ids(html_text: str) -> list[str]:
        from html.parser import HTMLParser

        ids: list[str] = []

        class _IdScanner(HTMLParser):
            def handle_starttag(self, tag, attrs):
                for key, value in attrs:
                    if key == "id" and value is not None:
                        ids.append(value)

        scanner = _IdScanner()
        scanner.feed(html_text)
        scanner.close()
        return ids

    def test_renders_bilingual_structure_four_tabs_charts_explainers_and_passes_gate(self):
        us_close = {
            **summary("US", CLOSE, score=62),
            "scoring_mode": "DEEPSEEK",
            "platform_calibrations": {
                "bluesky": {
                    "status": "CALIBRATED", "window_days": 12, "offset_polarity": 0.16,
                    "offset_points": 8.0, "raw_polarity": 0.26, "calibrated_polarity": 0.10,
                },
            },
        }
        us_weekend = {**summary("US", WEEKEND, session="weekend", score=71), "scoring_mode": "DEEPSEEK"}
        cn_close = {
            **summary("CN", CLOSE, score=48),
            "scoring_mode": "DEGRADED_LEXICON",
            "divergence_flags": ["SOCIAL_OVERHEATED_VS_MARKET_WEAK"],
        }
        model = view(
            [us_close, us_weekend, summary("US", PREV, score=54)],
            [cn_close, summary("CN", PREV, score=50)],
            [ledger_entry(Market.US, EARLY, score=45), ledger_entry(Market.US, PREV, score=54)],
            [ledger_entry(Market.CN, EARLY, score=47), ledger_entry(Market.CN, PREV, score=50)],
        )
        html = render_site_html(model)
        public = build_public_site_summary(model)
        approved_html, _ = validate_site_bundle(html, public)
        rendered = approved_html.decode("utf-8")
        self.assertEqual(
            model["markets"]["US"]["latest_close"]["platform_calibrations"]["bluesky"]["offset_points"], 8.0,
        )

        ids = self._collect_ids(rendered)
        self.assertEqual(len(ids), len(set(ids)), f"Duplicate DOM IDs found: {ids}")

        for expected in (
            "https://cdn.plot.ly/plotly-2.35.2.min.js",
            "双市场总览", "Overview", "美股市场", "US Market", "A 股市场", "CN Market", "数据源健康", "Data Health",
            "Composite Score", "Text Polarity", "Market Anchor", "Volume Z-Score 20D",
            "Technology &amp; Growth", "Cyclicals &amp; Financials", "Defensives &amp; Dividends",
            "High-Beta Themes &amp; Small Caps",
            "看什么", "当前",
            "周末休市 · 无盘面锚", "上一交易日收盘合成总分", "2026-12-06 周日", "2026-12-04 收盘",
            "DeepSeek 语义打分", "词典降级告警 · DEGRADED_LEXICON",
            "chart-overview-compare", "chart-us-tracks", "chart-us-volume", "chart-us-sectors",
            "chart-cn-tracks", "chart-cn-volume", "chart-cn-sectors",
            '<div class="td-val">', "标普500 ETF", "上证指数", "Google Drive", "noindex,nofollow",
            "ApeWisdom Social Buzz Ranking",
        ):
            self.assertIn(expected, rendered)

    def test_renders_empty_single_market_and_ledger_only_without_error(self):
        cases = (
            ("empty", view()),
            ("us_only", view([summary("US", CLOSE, score=58)], [])),
            ("ledger_only", view(us_ledger=[ledger_entry(Market.US, PREV), ledger_entry(Market.US, CLOSE)])),
        )
        for name, model in cases:
            with self.subTest(case=name):
                html = render_site_html(model)
                public = build_public_site_summary(model)
                approved_html, _ = validate_site_bundle(html, public)
                rendered = approved_html.decode("utf-8")
                ids = self._collect_ids(rendered)
                self.assertEqual(len(ids), len(set(ids)), f"Duplicate DOM IDs in {name}")
                main_body = rendered.split("<main", 1)[1].split("</main>", 1)[0]
                self.assertNotIn("NaN", main_body)
                self.assertNotIn("undefined", main_body)
                if name == "empty":
                    self.assertIn("双市场暂无极端情绪或背离警报", main_body)

    def test_apewisdom_unclassified_direction_bar_and_dual_market_consensus(self):
        us_close = {
            **summary("US", CLOSE, score=63),
            "scoring_mode": "DEEPSEEK",
            "direction_breakdown": {
                "scored_count": 48, "bullish_count": 28, "neutral_count": 10, "bearish_count": 10,
                "bullish_ratio": 0.5833, "neutral_ratio": 0.2083, "bearish_ratio": 0.2083,
                "directional_count": 38, "directional_bull_ratio": 0.7368,
            },
            "sectors": {
                code: {
                    **summary("US", CLOSE, score=63)["sectors"][code],
                    "direction_breakdown": (
                        {
                            "scored_count": 20, "bullish_count": 12, "neutral_count": 4, "bearish_count": 4,
                            "bullish_ratio": 0.6, "neutral_ratio": 0.2, "bearish_ratio": 0.2,
                            "directional_count": 16, "directional_bull_ratio": 0.75,
                        } if code == "TECH_GROWTH" else {
                            "scored_count": 0, "bullish_count": 0, "neutral_count": 0, "bearish_count": 0,
                            "bullish_ratio": 0.0, "neutral_ratio": 0.0, "bearish_ratio": 0.0,
                            "directional_count": 0, "directional_bull_ratio": None,
                        } if code == "DEFENSIVE_DIVIDEND" else {
                            "scored_count": 8, "bullish_count": 5, "neutral_count": 1, "bearish_count": 2,
                            "bullish_ratio": 0.625, "neutral_ratio": 0.125, "bearish_ratio": 0.25,
                            "directional_count": 7, "directional_bull_ratio": 0.7143,
                        }
                    ),
                }
                for code in SECTOR_ORDER
            },
            "bull_bear_consensus": {
                "window_start": "2026-12-01", "window_end": "2026-12-04", "window_trading_days": 4,
                "consensus_threshold": 0.60, "min_directional_posts": 5,
                "sampled_posts": 12400, "scored_posts": 1820, "directional_posts": 1140,
                "bullish_qualified_count": 12, "bearish_qualified_count": 1,
                "attribution_source": "DEEPSEEK",
                "bullish_top": [
                    {
                        "ticker": "GOOGL", "display_code": "GOOGL", "name": "谷歌母公司 A 类股",
                        "sector": "TECH_GROWTH", "total_mentions": 32, "scored_count": 25,
                        "bullish_count": 20, "bearish_count": 0, "neutral_count": 5, "directional_count": 20,
                        "bull_ratio": 1.0, "bear_ratio": 0.0, "bull_pct": 100.0, "bear_pct": 0.0,
                        "ratio_display": "> 95%", "reason": "云业务增速超预期叠加AI变现改善",
                    },
                    {
                        "ticker": "DTE", "display_code": "DTE", "name": "DTE",
                        "sector": "UNCLASSIFIED", "total_mentions": 9, "scored_count": 7,
                        "bullish_count": 5, "bearish_count": 1, "neutral_count": 1, "directional_count": 6,
                        "bull_ratio": 0.8333, "bear_ratio": 0.1667, "bull_pct": 83.3, "bear_pct": 16.7,
                        "ratio_display": "83%", "reason": "电网负荷增长带动公用事业预期",
                    },
                ],
                "bearish_top": [
                    {
                        "ticker": "INTC", "display_code": "INTC", "name": "英特尔",
                        "sector": "TECH_GROWTH", "total_mentions": 15, "scored_count": 12,
                        "bullish_count": 2, "bearish_count": 8, "neutral_count": 2, "directional_count": 10,
                        "bull_ratio": 0.2, "bear_ratio": 0.8, "bull_pct": 20.0, "bear_pct": 80.0,
                        "ratio_display": "80%", "reason": "代工亏损与市场份额承压",
                    },
                ],
                "contested_top": [
                    {
                        "ticker": "TSLA", "display_code": "TSLA", "name": "特斯拉",
                        "sector": "HIGH_BETA_THEME", "total_mentions": 40, "scored_count": 30,
                        "bullish_count": 11, "bearish_count": 10, "neutral_count": 9, "directional_count": 21,
                        "bull_ratio": 0.5238, "bear_ratio": 0.4762, "bull_pct": 52.4, "bear_pct": 47.6,
                    },
                ],
            },
            "audit": {
                "scoring": {"sources": {"stocktwits": {"status": "VERIFIED", "parsed_posts": 48, "batches_loaded": 2}}},
                "anchor": {"status": "VERIFIED", "eligible_observations": ["SPY"]},
                "apewisdom_heat": {
                    "tickers": [
                        {"ticker": "GOOG", "name": "Alphabet", "rank": 1, "mentions": 120, "upvotes": 500, "sector": "BROAD_MARKET"},
                        {"ticker": "DTE", "name": "DTE Energy", "rank": 2, "mentions": 80, "upvotes": 300, "sector": "BROAD_MARKET"},
                        {"ticker": "ASTS", "name": "AST SpaceMobile", "rank": 3, "mentions": 70, "upvotes": 260, "sector": "UNKNOWN_CAT"},
                        {"ticker": "VOO", "name": "Vanguard S&P 500", "rank": 4, "mentions": 60, "upvotes": 200, "sector": "BROAD_MARKET"},
                    ],
                },
            },
        }
        # Legacy US snapshot (no direction_breakdown, no bull_bear_consensus)
        us_legacy = summary("US", PREV, score=52)
        cn_close = {
            **summary("CN", CLOSE, score=58),
            "scoring_mode": "DEEPSEEK",
            "direction_breakdown": {
                "scored_count": 30, "bullish_count": 15, "neutral_count": 6, "bearish_count": 9,
                "bullish_ratio": 0.5, "neutral_ratio": 0.2, "bearish_ratio": 0.3,
                "directional_count": 24, "directional_bull_ratio": 0.625,
            },
            "bull_bear_consensus": {
                "window_start": "2026-11-30", "window_end": "2026-12-04", "window_trading_days": 5,
                "consensus_threshold": 0.60, "min_directional_posts": 5,
                "sampled_posts": 860, "scored_posts": 620, "directional_posts": 410,
                "bullish_qualified_count": 1, "bearish_qualified_count": 0,
                "attribution_source": "DEEPSEEK",
                "bullish_top": [
                    {
                        "ticker": "SH600519", "display_code": "600519", "name": "贵州茅台",
                        "sector": "UNCLASSIFIED", "total_mentions": 18, "scored_count": 14,
                        "bullish_count": 9, "bearish_count": 2, "neutral_count": 3, "directional_count": 11,
                        "bull_ratio": 0.8182, "bear_ratio": 0.1818, "bull_pct": 81.8, "bear_pct": 18.2,
                        "ratio_display": "82%", "reason": "旺季动销企稳叠加分红预期增强",
                    },
                ],
                "bearish_top": [],
                "contested_top": [],
            },
        }
        # Cold-start CN snapshot with empty consensus lists
        cn_empty_consensus = {
            **summary("CN", PREV, score=50),
            "bull_bear_consensus": {
                "window_start": "2026-12-03", "window_end": "2026-12-03", "window_trading_days": 1,
                "consensus_threshold": 0.60, "min_directional_posts": 5,
                "sampled_posts": 12, "scored_posts": 8, "directional_posts": 4,
                "bullish_qualified_count": 0, "bearish_qualified_count": 0,
                "attribution_source": "NONE",
                "bullish_top": [], "bearish_top": [], "contested_top": [],
            },
        }
        us_sectors = {"GOOG": "TECH_GROWTH", "GOOGL": "TECH_GROWTH", "VOO": "BROAD_MARKET", "SPY": "BROAD_MARKET"}
        model = view(
            [us_close, us_legacy],
            [cn_close, cn_empty_consensus],
            us_sectors=us_sectors,
        )
        html = render_site_html(model)
        public = build_public_site_summary(model)
        approved_html, _ = validate_site_bundle(html, public)
        rendered = approved_html.decode("utf-8")

        # Unique DOM IDs
        ids = self._collect_ids(rendered)
        self.assertEqual(len(ids), len(set(ids)), f"Duplicate DOM IDs found: {ids}")

        # 0) Inline SVG favicon in <head>
        head_html = rendered.split("</head>", 1)[0]
        self.assertIn(f'<link rel="icon" type="image/svg+xml" href="{FAVICON_DATA_URI}">', head_html)
        self.assertNotIn("consensus-right-stack", rendered)
        self.assertNotIn("consensus-right-stack", SITE_JS)

        # 1) ApeWisdom sector tags: GOOG -> 科技成长, DTE/ASTS -> 其他/未归类, VOO -> 大盘宽基
        ape_section = rendered.split('id="apewisdom-wrap-us"', 1)[1].split("</section>", 1)[0]
        self.assertIn("科技成长", ape_section)
        self.assertIn("其他/未归类", ape_section)
        self.assertIn("is-unclassified", ape_section)
        self.assertIn("大盘宽基", ape_section)
        self.assertEqual(ape_section.count("其他/未归类"), 2)
        self.assertEqual(ape_section.count("大盘宽基"), 1)

        # 2) Direction breakdown bar + sample badge rules
        us_panel = rendered.split('id="panel-us"', 1)[1].split('id="panel-cn"', 1)[0]
        us_sectors_html = us_panel.split('id="sectors-grid-us"', 1)[1].split("</section>", 1)[0]
        self.assertIn("日频多空分布", us_panel)
        self.assertIn("看多", us_panel)
        self.assertIn("中性", us_panel)
        self.assertIn("看空", us_panel)
        self.assertIn("20 帖", us_sectors_html)
        self.assertIn("8 帖", us_sectors_html)
        self.assertNotIn("n=20", us_sectors_html)
        self.assertNotIn("n=8", us_sectors_html)
        # TECH_GROWTH has 20 帖 (no warning), DEFENSIVE_DIVIDEND has 0 (hidden), other 2 have 8 帖 (warned)
        self.assertEqual(us_sectors_html.count("dir-sample-warn"), 2)
        self.assertNotIn(">0 帖<", us_sectors_html)

        # 3) Module placement order: sectors -> consensus -> apewisdom (US) -> platforms
        self.assertLess(us_panel.index('id="sectors-grid-us"'), us_panel.index('id="consensus-wrap-us"'))
        self.assertLess(us_panel.index('id="consensus-wrap-us"'), us_panel.index('id="apewisdom-wrap-us"'))
        self.assertLess(us_panel.index('id="apewisdom-wrap-us"'), us_panel.index('id="platforms-wrap-us"'))

        cn_panel = rendered.split('id="panel-cn"', 1)[1].split('id="panel-health"', 1)[0]
        self.assertLess(cn_panel.index('id="sectors-grid-cn"'), cn_panel.index('id="consensus-wrap-cn"'))
        self.assertLess(cn_panel.index('id="consensus-wrap-cn"'), cn_panel.index('id="platforms-wrap-cn"'))

        # 4) US consensus board contents & no duplicate code when name == display_code
        us_cons = us_panel.split('id="consensus-wrap-us"', 1)[1].split("</section>", 1)[0]
        for expected in (
            "2026-12-01 — 2026-12-04（4 个交易日）",
            "共识阈值 ≥ 60%", "观点门槛 ≥ 5 帖", "TOP 10", "1 只达标", "候选关注",
            "谷歌母公司 A 类股", "GOOGL", "&gt; 95%", "20 帖", "云业务增速超预期叠加AI变现改善",
            "英特尔", "INTC", "80%", "10 帖", "特斯拉", "TSLA", "52% 多", "48% 空",
            "1.2万", "1,820", "1,140",
            "基于全市场社区观点与动态热股通道统计（独立于主情绪指数）",
            "按统计置信度排序，避免小样本虚高",
        ):
            self.assertIn(expected, us_cons)
        self.assertNotIn("n=20", us_cons)
        self.assertNotIn("n=10", us_cons)
        self.assertNotIn("观点门槛 ≥ 5 条", us_cons)

        # Verify default min_directional_posts=15 renders "观点门槛 ≥ 15 帖" when omitted
        us_default_min = {
            **us_close,
            "bull_bear_consensus": {
                k: v for k, v in us_close["bull_bear_consensus"].items() if k != "min_directional_posts"
            },
        }
        default_min_html = render_site_html(view([us_default_min], []))
        self.assertIn("观点门槛 ≥ 15 帖", default_min_html)
        # DTE has no Chinese name, so must NOT render duplicate "DTE DTE"
        self.assertNotIn('consensus-name">DTE</span><span class="consensus-code tabular">DTE</span>', us_cons)
        # Contested band sits full-width AFTER consensus-grid and BEFORE consensus-transparency
        self.assertLess(us_cons.index("consensus-grid"), us_cons.index("consensus-col-contested"))
        self.assertLess(us_cons.index("consensus-col-contested"), us_cons.index("consensus-transparency"))
        us_grid_inner = us_cons.split('<div class="consensus-grid">', 1)[1].split("consensus-col-contested", 1)[0]
        self.assertIn("consensus-col-bull", us_grid_inner)
        self.assertIn("consensus-col-bear", us_grid_inner)
        self.assertIn("contested-list is-single", us_cons)

        # 5) CN consensus board contents + empty bearish state + compact empty contested bar
        cn_cons = cn_panel.split('id="consensus-wrap-cn"', 1)[1].split("</section>", 1)[0]
        for expected in (
            "2026-11-30 — 2026-12-04", "贵州茅台", "600519", "82%",
            "本期无 ≥60% 集中看空标的", "本期无高热度显著分歧标的", "860", "620", "410",
            "consensus-col-contested is-empty",
        ):
            self.assertIn(expected, cn_cons)

        # 6) Empty / legacy snapshot HTML safety
        legacy_only = view([us_legacy], [cn_empty_consensus])
        legacy_html = render_site_html(legacy_only)
        validate_site_bundle(legacy_html, build_public_site_summary(legacy_only))
        legacy_main = legacy_html.split("<main", 1)[1].split("</main>", 1)[0]
        self.assertNotIn("NaN", legacy_main)
        self.assertNotIn("undefined", legacy_main)
        self.assertNotIn("dir-bar-wrap", legacy_main)
        self.assertEqual(legacy_main.count("本期暂无达标多空共识标的（样本积累中）"), 2)
        self.assertIn("该历史快照未包含近 5 日多空共识统计。", legacy_main)

