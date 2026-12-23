"""Build a sanitized dashboard from the runtime and optionally publish Pages."""

from dataclasses import dataclass
from pathlib import Path

from emotion_index.domain.industry_mapping import resolve_symbol_sector
from emotion_index.domain.market import Market
from emotion_index.integrations.file_lock import file_lock
from emotion_index.integrations.frozen_posts import load_market_config
from emotion_index.integrations.pages_publish import SitePublication, pages_settings, publish_pages, validate_site_bundle
from emotion_index.integrations.site_store import load_site_inputs, write_site_bundle
from emotion_index.integrations.us_industry_sync import load_us_industry_catalog
from emotion_index.reporting.site_assets import FAVICON_SVG
from emotion_index.reporting.site_html import render_site_html
from emotion_index.research.site_projection import build_public_site_summary, build_site_view_model


@dataclass(frozen=True)
class SiteBuildResult:
    html_path: Path
    summary_path: Path
    invalid_summary_count: int
    publication: SitePublication | None


def publish_site(
    runtime: Path = Path(".runtime"), *, output: Path | None = None, summary_output: Path | None = None,
    remote_url: str | None = None, branch: str | None = None, ssh_command: str | None = None,
    push: bool = False, dry_run: bool = False, max_days: int = 180, skip_if_unconfigured: bool = False,
) -> SiteBuildResult:
    configured_remote, configured_branch = pages_settings()
    remote = remote_url if remote_url is not None else configured_remote
    target_branch = branch if branch is not None else configured_branch or "gh-pages"
    if push and not remote and not dry_run:
        if not skip_if_unconfigured:
            raise ValueError("请设置 EMOTION_INDEX_PAGES_REMOTE_URL 或传入 --remote-url。")
        push = False

    site = runtime / "artifacts" / "site"
    html_path = output if output is not None else site / "index.html"
    summary_path = summary_output if summary_output is not None else site / "dashboard-summary.json"
    with file_lock(runtime / "tmp" / "site-publish.lock"):
        inputs = load_site_inputs(runtime)
        _, us_sector_cfg = load_market_config(Market.US)
        us_fallback = dict(us_sector_cfg.by_symbol)
        us_industry_lookup = load_us_industry_catalog(runtime)
        us_sectors = {symbol: sector.value for symbol, sector in us_sector_cfg.by_symbol}
        for sym in us_industry_lookup:
            if sym not in us_sectors:
                resolved = resolve_symbol_sector(
                    Market.US, sym, industry_lookup=us_industry_lookup, fallback_sectors=us_fallback,
                )
                if resolved is not None:
                    us_sectors[sym] = resolved.value
        view_model = build_site_view_model(
            inputs.summaries[Market.US], inputs.summaries[Market.CN],
            inputs.ledgers[Market.US], inputs.ledgers[Market.CN],
            generated_at_iso=inputs.generated_at_iso, max_days=max_days,
            us_sectors=us_sectors,
        )
        html = render_site_html(view_model)
        summary = build_public_site_summary(view_model)
        write_site_bundle(html_path, summary_path, validate_site_bundle(html, summary), favicon_svg=FAVICON_SVG)
        publication = None
        if push or dry_run:
            publication = publish_pages(
                html, summary, remote_url=remote, branch=target_branch, ssh_command=ssh_command,
                dry_run=dry_run, favicon_svg=FAVICON_SVG,
            )
    return SiteBuildResult(html_path, summary_path, inputs.invalid_summary_count, publication)
