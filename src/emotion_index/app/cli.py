"""CLI entrypoint for emotion-index."""

from __future__ import annotations

import argparse
import json
from datetime import date, datetime
from pathlib import Path

from emotion_index.app.backfill import backfill_history
from emotion_index.app.daily_report import deliver_report, report_market
from emotion_index.app.research_export import export_research
from emotion_index.app.scoring import score_market
from emotion_index.app.site_publish import publish_site
from emotion_index.domain.market import Market
from emotion_index.domain.models import parse_utc_timestamp
from emotion_index.integrations.capture import capture_market, scheduled_session_date
from emotion_index.integrations.cn_industry_sync import CATALOG_PATH as CN_INDUSTRY_PATH
from emotion_index.integrations.cn_industry_sync import sync_cn_industry_catalog
from emotion_index.integrations.deepseek_client import DEFAULT_DAILY_LIMIT
from emotion_index.integrations.storage import atomic_publish_html, load_snapshot_fixture
from emotion_index.integrations.us_industry_sync import CATALOG_PATH as US_INDUSTRY_PATH
from emotion_index.integrations.us_industry_sync import sync_us_industry_catalog
from emotion_index.reporting.html_report import render_html_report
from emotion_index.research.summary import build_research_projection
from emotion_index.sentiment.scorer import compute_emotion_index
from emotion_index.sources.filter import filter_point_in_time_posts


def _timestamp(value: str) -> datetime:
    try:
        return parse_utc_timestamp(value, "timestamp")
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from None


def run_smoke(fixture_path: Path, output_dir: Path) -> Path:
    window, posts = load_snapshot_fixture(fixture_path)
    audit = filter_point_in_time_posts(window, posts)
    snapshot = compute_emotion_index(window, audit)
    projection = build_research_projection(snapshot)
    html_report = render_html_report(projection)
    filename = f"EMOTION_{window.market}_{window.trading_date}_{window.session}.html"
    return atomic_publish_html(output_dir / filename, html_report)


def _scoring_options(parser: argparse.ArgumentParser, *, date_help: str) -> None:
    parser.add_argument("--allow-peak", action="store_true", help="Allow DeepSeek requests during peak hours")
    parser.add_argument("--daily-limit", type=int,
                        help=f"Maximum unique texts per day and market (EMOTION_INDEX_DAILY_LIMIT or {DEFAULT_DAILY_LIMIT})")
    parser.add_argument("--capture-date", type=date.fromisoformat, help=date_help)
    parser.add_argument("--cutoff-at", type=_timestamp,
                        help="Timezone-aware decision cutoff (default: latest frozen observation)")
    parser.add_argument("--window-start", type=_timestamp,
                        help="Timezone-aware publication window start (default: 24 hours before cutoff)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="emotion-index", description="Social media stock market emotion index CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    smoke_parser = subparsers.add_parser("smoke", help="Run offline synthetic smoke verification")
    smoke_parser.add_argument(
        "--fixture",
        type=Path,
        default=Path("configs/smoke_demo.json"),
        help="Path to synthetic snapshot fixture JSON",
    )
    smoke_parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path(".runtime/artifacts/smoke"),
        help="Target directory for smoke HTML output",
    )
    capture_parser = subparsers.add_parser("capture", help="Freeze public source responses for one market")
    capture_parser.add_argument("--market", choices=[market.value for market in Market], required=True)
    capture_parser.add_argument("--session", choices=("close", "weekend"), default="close")
    capture_parser.add_argument("--current-session", action="store_true", help="Run only on the selected exchange session")
    capture_parser.add_argument("--append", action="store_true", help="Freeze a new immutable batch for each platform")
    capture_parser.add_argument("--scope", choices=("all", "social", "anchors"),
                                help="Capture scope (default: all for close, social for weekend)")
    score_parser = subparsers.add_parser(
        "score", help="Score one market's frozen social posts as JSON",
        epilog="Reads DEEPSEEK_API_KEY and optional EMOTION_INDEX_DEEPSEEK_HOLIDAYS (extra comma-separated ISO dates added to built-in statutory holidays).",
    )
    score_parser.add_argument("--market", choices=[market.value for market in Market], required=True)
    _scoring_options(score_parser, date_help="Capture date (default: latest UTC capture date for this market)")
    report_parser = subparsers.add_parser("report", help="Freeze the HTML daily report and read-only JSON summary")
    report_parser.add_argument("--market", choices=[market.value for market in Market], required=True)
    report_parser.add_argument("--session", choices=("close", "weekend"), default="close")
    _scoring_options(report_parser, date_help="Exchange-local report date (default: latest captured session)")
    report_parser.add_argument("--current-session", action="store_true",
                               help="Report only the current exchange date for the selected session")
    report_parser.add_argument("--notify", action="store_true", help="Use the configured SMTP and Bark channels")
    report_parser.add_argument("--sync", action="store_true", help="Archive runtime data with rclone copy")
    report_parser.add_argument("--publish-site", action="store_true", help="Build the dashboard and push if Pages is configured")
    report_parser.add_argument("--dry-run", action="store_true", help="Preview transfers and skip notifications")
    report_parser.add_argument("--prune-raw", action="store_true", help="Keep 60 days of raw data after successful sync")

    site_parser = subparsers.add_parser("publish-site", help="Build a public dual-market dashboard from frozen reports")
    site_parser.add_argument("--output", type=Path, help="Dashboard HTML output path")
    site_parser.add_argument("--summary-output", type=Path, help="Public dashboard JSON output path")
    site_parser.add_argument("--max-days", type=int, default=180, help="Maximum trading days per market in the dashboard")
    site_parser.add_argument("--push", action="store_true", help="Push to the configured GitHub Pages remote")
    site_parser.add_argument("--dry-run", action="store_true", help="Verify an isolated Git root commit without pushing")
    site_parser.add_argument("--remote-url", help="Override EMOTION_INDEX_PAGES_REMOTE_URL")
    site_parser.add_argument("--branch", help="Override EMOTION_INDEX_PAGES_BRANCH (defaults to gh-pages)")

    export_parser = subparsers.add_parser("export", help="Export verified live research data without scoring")
    export_parser.add_argument("--market", choices=[market.value for market in Market], required=True)
    export_parser.add_argument("--start", type=date.fromisoformat, help="Inclusive first UTC capture date")
    export_parser.add_argument("--end", type=date.fromisoformat, help="Inclusive last UTC capture date")
    export_parser.add_argument("--format", choices=("sqlite", "jsonl", "both"), default="sqlite")

    backfill_parser = subparsers.add_parser("backfill", help="Collect isolated post-hoc historical research data")
    backfill_parser.add_argument("--market", choices=[market.value for market in Market], required=True)
    backfill_parser.add_argument("--start", type=date.fromisoformat, required=True, help="Inclusive start date")
    backfill_parser.add_argument("--end", type=date.fromisoformat, required=True, help="Inclusive end date")
    backfill_parser.add_argument("--score-mode", choices=("none", "lexicon", "deepseek"), default="lexicon")
    backfill_parser.add_argument("--max-posts-per-day", type=int, default=100,
                                 help="Limit unique scored texts per UTC research date (default 100)")
    backfill_parser.add_argument("--allow-peak", action="store_true", help="Allow DeepSeek requests during peak hours")
    backfill_parser.add_argument("--include-bluesky", action="store_true", help="Include bounded US public feed pages")

    sync_cn_parser = subparsers.add_parser(
        "sync-cn-industries", help="Sync A-share industry catalog (THS primary, Sina fallback)",
    )
    sync_cn_parser.add_argument("--output", type=Path, default=CN_INDUSTRY_PATH, help="Target JSON path")
    sync_cn_parser.add_argument("--no-fallback", action="store_true", help="Fail instead of falling back to Sina")

    sync_us_parser = subparsers.add_parser(
        "sync-us-industries", help="Sync US Chinese industry catalog baseline",
    )
    sync_us_parser.add_argument("--output", type=Path, default=US_INDUSTRY_PATH, help="Target JSON path")
    sync_us_parser.add_argument("--offline", action="store_true", help="Build from curated built-in map only")

    args = parser.parse_args(argv)
    if args.command == "smoke":
        run_smoke(args.fixture, args.output_dir)
        return 0
    if args.command == "capture":
        market = Market(args.market)
        scope = args.scope or ("social" if args.session == "weekend" else "all")
        if args.session == "weekend" and scope != "social":
            capture_parser.error("weekend capture requires --scope social")
        try:
            if args.current_session and scheduled_session_date(market, session=args.session) is None:
                return 0
            receipt = capture_market(market, append=args.append, scope=scope)
        except (OSError, ValueError) as error:
            capture_parser.exit(2, f"{capture_parser.prog}: {error}\n")
        print(receipt)
        return 0
    if args.command == "score":
        try:
            result = score_market(Market(args.market), capture_date=args.capture_date, cutoff_at=args.cutoff_at,
                                  window_start=args.window_start, daily_limit=args.daily_limit,
                                  allow_peak=args.allow_peak)
        except (OSError, ValueError) as error:
            score_parser.exit(2, f"{score_parser.prog}: {error}\n")
        print(json.dumps(result, ensure_ascii=True, allow_nan=False))
        return 0
    if args.command == "report":
        if args.prune_raw and not args.sync:
            report_parser.error("--prune-raw requires --sync")
        if args.dry_run and not (args.sync or args.publish_site):
            report_parser.error("--dry-run requires --sync or --publish-site")
        if args.current_session and args.capture_date is not None:
            report_parser.error("--current-session and --capture-date are mutually exclusive")
        market = Market(args.market)
        try:
            day = scheduled_session_date(market, session=args.session) if args.current_session else args.capture_date
            if args.current_session and day is None:
                return 0
            report = report_market(
                market, capture_date=day, cutoff_at=args.cutoff_at, window_start=args.window_start,
                daily_limit=args.daily_limit, allow_peak=args.allow_peak, session=args.session,
            )
            print(report.html_path)
            print(report.summary_path)
            deliver_report(
                report, notify=args.notify, sync=args.sync, dry_run=args.dry_run, prune_raw=args.prune_raw,
                publish_site_flag=args.publish_site,
            )
        except (OSError, ValueError) as error:
            report_parser.exit(2, f"{report_parser.prog}: {error}\n")
        return 0
    if args.command == "publish-site":
        try:
            result = publish_site(
                output=args.output, summary_output=args.summary_output, max_days=args.max_days,
                push=args.push, dry_run=args.dry_run, remote_url=args.remote_url, branch=args.branch,
            )
        except (OSError, ValueError) as error:
            site_parser.exit(2, f"{site_parser.prog}: {error}\n")
        print(result.html_path)
        print(result.summary_path)
        if result.invalid_summary_count:
            print(f"Invalid daily summaries skipped: {result.invalid_summary_count}")
        if result.publication is not None:
            print(f"{result.publication.branch}: {result.publication.commit}")
        return 0
    if args.command in {"export", "backfill"}:
        try:
            market = Market(args.market)
            if args.command == "export":
                paths = export_research(market, start=args.start, end=args.end, output_format=args.format)
            else:
                paths = backfill_history(
                    market, start=args.start, end=args.end, score_mode=args.score_mode,
                    max_posts_per_day=args.max_posts_per_day, allow_peak=args.allow_peak,
                    include_bluesky=args.include_bluesky,
                )
        except (OSError, ValueError) as error:
            command_parser = export_parser if args.command == "export" else backfill_parser
            command_parser.exit(2, f"{command_parser.prog}: {error}\n")
        for path in paths:
            print(path)
        return 0
    if args.command == "sync-cn-industries":
        try:
            catalog = sync_cn_industry_catalog(args.output, allow_fallback=not args.no_fallback)
        except (OSError, ValueError, RuntimeError) as error:
            sync_cn_parser.exit(2, f"{sync_cn_parser.prog}: {error}\n")
        print(
            f"{args.output} (source={catalog['source']}, industries={len(catalog['industries'])}, "
            f"stocks={len(catalog['stock_industries'])})"
        )
        return 0
    if args.command == "sync-us-industries":
        try:
            catalog = sync_us_industry_catalog(args.output, fetch_wikipedia=not args.offline)
        except (OSError, ValueError, RuntimeError) as error:
            sync_us_parser.exit(2, f"{sync_us_parser.prog}: {error}\n")
        print(
            f"{args.output} (source={catalog['source']}, symbols={len(catalog['industries'])})"
        )
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
