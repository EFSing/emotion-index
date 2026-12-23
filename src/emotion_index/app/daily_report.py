"""Build and freeze one market's daily report from captured inputs."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from emotion_index.app.scoring import collect_market_scores
from emotion_index.app.site_publish import publish_site
from emotion_index.domain.ledger import LedgerEntry
from emotion_index.domain.market import Market, MarketPost, PostSentiment, Sector, VolumeFlag
from emotion_index.domain.models import parse_utc_timestamp
from emotion_index.domain.ticker_extractor import CnTickerExtractor
from emotion_index.integrations.capture import (
    REPORT_SESSIONS, load_capture_receipts, market_local_date, market_session_utc_bounds, utc_now,
)
from emotion_index.integrations.cn_catalog_sync import load_cn_stock_catalog
from emotion_index.integrations.cn_industry_sync import maybe_refresh_cn_industry_catalog
from emotion_index.integrations.consensus_store import (
    load_cn_display_names, load_cn_prefixed_display_codes, read_research_consensus_rows,
    resolve_consensus_attributions, rows_from_live_scoring,
)
from emotion_index.integrations.file_lock import file_lock
from emotion_index.integrations.frozen_anchors import load_market_anchors
from emotion_index.integrations.frozen_posts import has_session_capture, latest_report_date, load_market_config
from emotion_index.integrations.gdrive_sync import prune_raw_snapshots, sync_to_gdrive
from emotion_index.integrations.ledger import EmotionLedger
from emotion_index.integrations.notifier import notify_report
from emotion_index.integrations.providers.cn_dragon_tiger import (
    configured_cn_extra_holidays, load_cn_dragon_tiger_window,
)
from emotion_index.integrations.research_export import POINT_IN_TIME
from emotion_index.integrations.storage import (
    atomic_publish_bytes, atomic_publish_html, read_optional_bytes, remove_if_present,
)
from emotion_index.integrations.us_industry_sync import load_us_industry_catalog, resolve_dynamic_us_industries
from emotion_index.reporting.html_report import daily_summary, render_daily_html
from emotion_index.research.consensus import (
    ConsensusPostRecord, build_bull_bear_consensus, compute_sector_top_tickers,
)
from emotion_index.research.market_anchor import build_market_anchors
from emotion_index.research.three_track import build_market_snapshot
from emotion_index.sentiment.market import aggregate_market_text
from emotion_index.sources.filter import route_sector_by_industry


@dataclass(frozen=True)
class DailyReport:
    html_path: Path
    summary_path: Path
    html: str
    summary: dict


def _build_summary(
    runtime: Path, market: Market, day: date, ledger: EmotionLedger,
    cutoff_at: datetime | None, window_start: datetime | None, daily_limit: int | None, allow_peak: bool,
    session: str,
) -> dict:
    if session not in REPORT_SESSIONS:
        raise ValueError("session must be close or weekend")
    now = utc_now()
    raw_market = runtime / "data" / "raw" / market.value
    receipts = load_capture_receipts(raw_market, market, day)
    _, session_end = market_session_utc_bounds(market, day)
    probe_cutoff = min(now, session_end)
    if cutoff_at is None:
        cutoff_at = max((receipt.finished_at for receipt in receipts if receipt.finished_at <= probe_cutoff), default=None)

    if session == "weekend":
        series, cnn, latest_anchor = (), None, None
        anchor_audit = {
            "status": "WEEKEND_MARKET_CLOSED", "eligible_observations": [], "late_responses": 0,
            "invalid_responses": 0, "batches_loaded": 0, "batches_invalid": 0, "batches_late": 0,
        }
    else:
        series, cnn, latest_anchor, anchor_audit = load_market_anchors(raw_market, market, day, cutoff_at or probe_cutoff)
    scored = collect_market_scores(
        market, runtime, capture_date=day, cutoff_at=cutoff_at, window_start=window_start,
        daily_limit=daily_limit, allow_peak=allow_peak, latest_observation=latest_anchor, session=session,
    )
    cutoff_at = scored.audit.window.cutoff_at
    anchors = build_market_anchors(market, day, cutoff_at, series, cnn)
    history = ledger.read_history(before=day, cutoff_at=cutoff_at)[-20:]
    observations = tuple(observation for entry in history for observation in entry.volume_observations())
    platform_history = tuple(
        obs for entry in history if (obs := entry.platform_polarity_observation()) is not None
    )
    scoring_audit = scored.document["audit"].copy()
    heat = scoring_audit.pop("apewisdom_heat")
    volume_observed = any(
        scored.audit.window.window_start <= parse_utc_timestamp(source["first_usable_at"], "first_usable_at") <= cutoff_at
        for source in scoring_audit["sources"].values() if "first_usable_at" in source
    )
    is_live_today = day == market_local_date(market, now)
    _, sector_cfg = load_market_config(market)
    sector_map = {symbol: sector.value for symbol, sector in sector_cfg.by_symbol}
    cn_names = None
    cn_prefixed_codes = None
    cn_etfs = None
    cn_indices = None
    cn_extractor = None
    dragon_tiger_by_ticker = None

    if market is Market.CN:
        cn_catalog = load_cn_stock_catalog()
        cn_ind_doc = maybe_refresh_cn_industry_catalog(runtime, now=now, allow_network=is_live_today)
        industry_lookup = cn_ind_doc.get("stock_industries") or {}
        cn_etfs = cn_catalog.get("etfs") or {}
        cn_indices = cn_catalog.get("indices") or {}
        cn_names = load_cn_display_names()
        cn_prefixed_codes = load_cn_prefixed_display_codes()
        cn_extractor = CnTickerExtractor(cn_catalog)
        cn_extra_holidays = configured_cn_extra_holidays()
        dragon_tiger_by_ticker = load_cn_dragon_tiger_window(
            runtime,
            day,
            today=market_local_date(Market.CN, now),
            allow_fetch=is_live_today,
            extra_holidays=cn_extra_holidays,
        )
    else:
        us_candidates = [sym for item in scored.audit.eligible_posts for sym in item.post.tickers]
        if is_live_today and us_candidates:
            industry_lookup = resolve_dynamic_us_industries(
                runtime, us_candidates, allow_network=True, now=now,
            )
        else:
            industry_lookup = load_us_industry_catalog(runtime)

    def _dynamic_sector_router(item: MarketPost, score_item: PostSentiment | None) -> Sector:
        llm_sec = score_item.sector if score_item is not None else None
        return route_sector_by_industry(
            item.post,
            market,
            sector_cfg,
            industry_lookup=industry_lookup,
            cn_etfs=cn_etfs,
            cn_indices=cn_indices,
            cn_extractor=cn_extractor,
            llm_sector=llm_sec,
        )

    text = aggregate_market_text(
        scored.audit,
        scored.sentiments,
        scored.weights,
        platform_history=platform_history,
        sector_scores=scored.consensus_sentiments,
        sector_router=_dynamic_sector_router,
    )
    snapshot = build_market_snapshot(text, observations, anchors, volume_observed=volume_observed)
    eligible_receipts = [receipt for receipt in reversed(receipts) if receipt.finished_at <= cutoff_at]
    xueqiu_flags = next((receipt.flags for receipt in eligible_receipts if receipt.checked_xueqiu), ())
    douyin_flags = next((receipt.douyin_flags for receipt in eligible_receipts if receipt.checked_douyin), ())
    capture_flags = (*xueqiu_flags, *douyin_flags)
    audit_json = json.dumps({"scoring": scoring_audit, "anchor": anchor_audit, "apewisdom_heat": heat}, allow_nan=False)
    summary = daily_summary(snapshot, history, audit_json, capture_flags)

    raw_rows = [
        *read_research_consensus_rows(runtime, market, as_of_date=day.isoformat(), window_days=5),
        *rows_from_live_scoring(
            day.isoformat(), scored.audit.eligible_posts, (*scored.sentiments, *scored.consensus_sentiments),
        ),
    ]
    consensus_records = [ConsensusPostRecord(**row) for row in raw_rows]
    top_tickers_by_sector = compute_sector_top_tickers(
        market,
        consensus_records,
        as_of_date=day.isoformat(),
        window_days=5,
        industry_lookup=industry_lookup,
        sector_map=sector_map,
        cn_names=cn_names,
        cn_etfs=cn_etfs,
        cn_indices=cn_indices,
        cn_prefixed_codes=cn_prefixed_codes,
        limit=5,
    )
    for sec_code, sec_payload in summary["sectors"].items():
        sec_payload["top_tickers"] = top_tickers_by_sector.get(sec_code, [])

    summary["bull_bear_consensus"] = _build_consensus_payload(
        runtime,
        market,
        day.isoformat(),
        scored.audit.eligible_posts,
        (*scored.sentiments, *scored.consensus_sentiments),
        allow_peak=allow_peak,
        records=consensus_records,
        sector_map=sector_map,
        cn_names=cn_names,
        cn_prefixed_codes=cn_prefixed_codes,
        industry_lookup=industry_lookup,
        cn_etfs=cn_etfs,
        cn_indices=cn_indices,
        dragon_tiger_by_ticker=dragon_tiger_by_ticker,
    )
    if session == "weekend":
        summary["provenance"] = POINT_IN_TIME
    return summary


def _build_consensus_payload(
    runtime: Path,
    market: Market,
    as_of_date: str,
    eligible_posts,
    sentiments,
    *,
    allow_peak: bool = False,
    records: list[ConsensusPostRecord] | None = None,
    sector_map: dict[str, str] | None = None,
    cn_names: dict[str, str] | None = None,
    cn_prefixed_codes: frozenset[str] | None = None,
    industry_lookup: dict[str, str] | None = None,
    cn_etfs: dict[str, str] | None = None,
    cn_indices: dict[str, str] | None = None,
    dragon_tiger_by_ticker: dict[str, dict] | None = None,
) -> dict:
    if sector_map is None:
        _, sector_cfg = load_market_config(market)
        sector_map = {symbol: sector.value for symbol, sector in sector_cfg.by_symbol}
    if market is Market.CN:
        if cn_names is None:
            cn_names = load_cn_display_names()
        if cn_prefixed_codes is None:
            cn_prefixed_codes = load_cn_prefixed_display_codes()
    if records is None:
        raw_rows = [
            *read_research_consensus_rows(runtime, market, as_of_date=as_of_date, window_days=5),
            *rows_from_live_scoring(as_of_date, eligible_posts, sentiments),
        ]
        records = [ConsensusPostRecord(**row) for row in raw_rows]
    _, attr_inputs = build_bull_bear_consensus(
        market,
        records,
        as_of_date=as_of_date,
        sector_map=sector_map,
        cn_names=cn_names,
        cn_prefixed_codes=cn_prefixed_codes,
        industry_lookup=industry_lookup,
        cn_etfs=cn_etfs,
        cn_indices=cn_indices,
        dragon_tiger_by_ticker=dragon_tiger_by_ticker,
    )
    attributions, attr_source = resolve_consensus_attributions(
        runtime, market, as_of_date, attr_inputs, allow_peak=allow_peak,
    )
    payload, _ = build_bull_bear_consensus(
        market,
        records,
        as_of_date=as_of_date,
        sector_map=sector_map,
        cn_names=cn_names,
        cn_prefixed_codes=cn_prefixed_codes,
        attributions=attributions,
        attribution_source=attr_source,
        industry_lookup=industry_lookup,
        cn_etfs=cn_etfs,
        cn_indices=cn_indices,
        dragon_tiger_by_ticker=dragon_tiger_by_ticker,
    )
    return payload


def _ledger_entry(summary: dict) -> LedgerEntry:
    counts = ()
    if summary["volume_flag"] != VolumeFlag.NO_SOURCE_DATA.value:
        counts = ((Sector.BROAD_MARKET, summary["post_count"]),) + tuple(
            (sector, summary["sectors"][sector.value]["post_count"])
            for sector in Sector if sector is not Sector.BROAD_MARKET
        )
    anchor = summary["market_anchor"]
    raw_polarities = summary.get("source_polarities") or {}
    source_polarities = tuple(sorted((platform, float(value)) for platform, value in raw_polarities.items()))
    return LedgerEntry(
        Market(summary["market"]), date.fromisoformat(summary["trading_date"]),
        parse_utc_timestamp(summary["cutoff_at"], "cutoff_at"), counts, summary["text_emotion_index"],
        summary["volume_zscore_20d"], anchor["anchor_score"] if anchor else None, summary["composite_score"],
        source_polarities,
    )


def report_market(
    market: Market, runtime: Path = Path(".runtime"), *, capture_date: date | None = None,
    cutoff_at: datetime | None = None, window_start: datetime | None = None,
    daily_limit: int | None = None, allow_peak: bool = False, session: str = "close",
) -> DailyReport:
    if session not in REPORT_SESSIONS:
        raise ValueError("session must be close or weekend")
    raw_market = runtime / "data" / "raw" / market.value
    day = capture_date or latest_report_date(raw_market, market, session)
    if cutoff_at is not None and (cutoff_at.utcoffset() is None or market_local_date(market, cutoff_at) < day):
        raise ValueError("--cutoff-at 必须带时区，且不得早于所选交易所本地日期。")
    output = runtime / "artifacts" / "daily"
    html_path = output / f"EMOTION_{market.value}_{day}_{session}.html"
    suffix = "_weekend" if session == "weekend" else ""
    summary_path = output / f"emotion_summary_{market.value}_{day}{suffix}.json"
    pending = runtime / "tmp" / "daily" / summary_path.name
    ledger = EmotionLedger(market, runtime)
    with file_lock(runtime / "tmp" / f"report-{market.value}.lock"):
        content = read_optional_bytes(summary_path)
        if content is None:
            content = read_optional_bytes(pending)
        if content is None:
            if not has_session_capture(raw_market, market, day):
                raise ValueError(f"{market.value} {day} 暂无冻结采集记录。")
            summary = _build_summary(runtime, market, day, ledger, cutoff_at, window_start, daily_limit, allow_peak, session)
            content = (json.dumps(summary, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode("utf-8")
            # Freeze the exact computation across interruptions before making public files visible.
            atomic_publish_bytes(pending, content)
        else:
            summary = json.loads(content)
            if (summary["schema_version"], summary["market"], summary["trading_date"], summary["session"]) != (
                2, market.value, day.isoformat(), session,
            ):
                raise ValueError("日报快照身份不匹配。")
            for name, requested in (("cutoff_at", cutoff_at), ("window_start", window_start)):
                if requested is not None and parse_utc_timestamp(summary[name], name) != requested:
                    raise ValueError(f"日报已冻结，{name} 与现有快照冲突。")
        html = render_daily_html(content.decode("utf-8"))
        atomic_publish_html(html_path, html)
        if session == "close":
            ledger.upsert(_ledger_entry(summary))
        # Consumers use the immutable summary as the publication marker.
        atomic_publish_bytes(summary_path, content)
        remove_if_present(pending)
    return DailyReport(html_path, summary_path, html, summary)


def deliver_report(
    report: DailyReport, runtime: Path = Path(".runtime"), *, notify: bool = False,
    sync: bool = False, dry_run: bool = False, prune_raw: bool = False, publish_site_flag: bool = False,
) -> None:
    summary = report.summary
    failures = []
    if notify and not dry_run:
        flags = list(summary["status_flags"]) + list(summary["divergence_flags"])
        for sector in summary["sectors"].values():
            flags.extend(sector["divergence_flags"])
        if summary["session"] == "weekend":
            subject = f'{summary["market"]} 股市周日晚间情绪报告 · {summary["trading_date"]}'
            score = summary["text_emotion_index"]
            headline = f"大盘社交文本极性 {score:.2f} / 100" if score is not None else "大盘社交文本极性缺少可用数据"
            body_lines = (subject, f"{headline}（周末休市，无盘面锚）")
        else:
            subject = f'{summary["market"]} 股市情绪日报 · {summary["trading_date"]}'
            score = summary["composite_score"]
            headline = f"大盘合成总分 {score:.2f} / 100" if score is not None else "大盘合成总分缺少可用数据"
            body_lines = (subject, headline)
        body = "\n".join((*body_lines, f'有效帖子 {summary["post_count"]} 条', *sorted(set(flags))))
        try:
            notify_report(subject, body, report.html, report.html_path.name, tuple(flags))
        except OSError as error:
            failures.append(str(error))
    if sync:
        try:
            sync_to_gdrive(runtime, dry_run=dry_run)
            if prune_raw and not dry_run:
                prune_raw_snapshots(runtime, today=utc_now().date())
        except (OSError, ValueError) as error:
            failures.append(str(error))
    if publish_site_flag:
        try:
            publish_site(runtime, push=True, dry_run=dry_run, skip_if_unconfigured=True)
        except (OSError, ValueError) as error:
            failures.append(f"站点发布失败：{error}")
    if failures:
        raise OSError("；".join(failures))
