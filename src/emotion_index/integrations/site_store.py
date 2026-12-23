"""Load frozen site inputs and replace generated site files atomically."""

import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from emotion_index.domain.ledger import LedgerEntry
from emotion_index.domain.market import Market
from emotion_index.integrations.capture import utc_now
from emotion_index.integrations.ledger import EmotionLedger
from emotion_index.integrations.storage import atomic_replace_bytes


_SUMMARY_NAME = re.compile(r"emotion_summary_(US|CN)_([0-9]{4}-[0-9]{2}-[0-9]{2})(_weekend)?\.json")


@dataclass(frozen=True)
class SiteInputs:
    summaries: dict[Market, tuple[dict, ...]]
    ledgers: dict[Market, tuple[LedgerEntry, ...]]
    generated_at_iso: str
    invalid_summary_count: int


def _reject_constant(value: str) -> None:
    raise ValueError("invalid JSON number")


def load_site_inputs(runtime: Path) -> SiteInputs:
    summaries: dict[Market, list[dict]] = {market: [] for market in Market}
    invalid = 0
    for path in sorted((runtime / "artifacts" / "daily").glob("emotion_summary_*.json")):
        match = _SUMMARY_NAME.fullmatch(path.name)
        if match is None:
            continue
        market_code, day, suffix = match.groups()
        session = "weekend" if suffix else "close"
        try:
            date.fromisoformat(day)
            if path.is_symlink() or not path.is_file():
                raise ValueError("invalid summary file")
            payload = json.loads(path.read_text(encoding="utf-8"), parse_constant=_reject_constant)
            if (
                not isinstance(payload, dict) or type(payload.get("schema_version")) is not int
                or payload["schema_version"] != 2 or payload.get("market") != market_code
                or payload.get("trading_date") != day or payload.get("session", session) != session
            ):
                raise ValueError("invalid summary identity")
        except (OSError, ValueError, RecursionError):
            invalid += 1
            continue
        summaries[Market(market_code)].append({**payload, "session": session})

    return SiteInputs(
        {market: tuple(rows) for market, rows in summaries.items()},
        {market: EmotionLedger(market, runtime).read_entries() for market in Market},
        utc_now().isoformat(),
        invalid,
    )


def write_site_bundle(
    output: Path, summary_output: Path, bundle: tuple[bytes, bytes], *, favicon_svg: str | None = None,
) -> None:
    if output.resolve() == summary_output.resolve():
        raise ValueError("站点 HTML 与 JSON 摘要必须写入不同文件。")
    html_bytes, summary_bytes = bundle
    atomic_replace_bytes(output, html_bytes)
    atomic_replace_bytes(summary_output, summary_bytes)
    if favicon_svg is not None:
        favicon_path = output.parent / "favicon.svg"
        if favicon_path.resolve() in {output.resolve(), summary_output.resolve()}:
            raise ValueError("站点 favicon.svg 路径不得与 HTML 或摘要文件冲突。")
        atomic_replace_bytes(favicon_path, favicon_svg.encode("utf-8"))
