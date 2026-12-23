"""Read published research inputs and atomically refresh research projections."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import ExitStack, closing, contextmanager
from datetime import date
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Iterable

from emotion_index.domain.market import Market
from emotion_index.integrations.file_lock import file_lock

POINT_IN_TIME = "POINT_IN_TIME_VERIFIED"
POST_HOC = "POST_HOC_UNVERIFIED"
EXPORT_SCHEMA = {
    "posts": (
        "market TEXT, trading_date TEXT, platform TEXT, post_id TEXT, author_id TEXT, text TEXT, "
        "tickers_json TEXT, likes INTEGER, replies INTEGER, reposts INTEGER, native_sentiment TEXT, "
        "published_at TEXT, available_at TEXT, cutoff_at TEXT, content_hash TEXT, routed_sector TEXT, "
        "was_llm_scored INTEGER, exclude_from_market_index INTEGER DEFAULT 0",
        "market, trading_date, platform, post_id",
    ),
    "scores": (
        "market TEXT, content_hash TEXT, model_name TEXT, prompt_version TEXT, polarity REAL, "
        "emotion_state TEXT, sector TEXT, is_sarcasm INTEGER, confidence REAL, reason_short TEXT",
        "market, content_hash, model_name, prompt_version",
    ),
    "daily_summary": (
        "market TEXT, trading_date TEXT, sector TEXT, session TEXT, window_start TEXT, cutoff_at TEXT, "
        "scoring_mode TEXT, post_count INTEGER, scored_post_count INTEGER, text_emotion_index REAL, "
        "euphoria_ratio REAL, panic_ratio REAL, volume_zscore_20d REAL, volume_flag TEXT, "
        "volume_baseline_days INTEGER, anchor_score REAL, anchor_available_at TEXT, composite_score REAL, "
        "divergence_flags_json TEXT, text_flags_json TEXT, status_flags_json TEXT, effective_weights_json TEXT, "
        "missing_automatic_platforms_json TEXT",
        "market, trading_date, sector",
    ),
    "market_anchors": (
        "market TEXT, trading_date TEXT, symbol TEXT, source TEXT, close REAL, volume REAL, "
        "available_at TEXT, cutoff_at TEXT",
        "market, trading_date, symbol",
    ),
    "apewisdom_heat": (
        "market TEXT, trading_date TEXT, ticker TEXT, name TEXT, rank INTEGER, mentions INTEGER, "
        "upvotes INTEGER, rank_24h_ago INTEGER, mentions_24h_ago INTEGER, mentions_change_24h INTEGER, "
        "sector TEXT, available_at TEXT, cutoff_at TEXT",
        "market, trading_date, ticker",
    ),
}


def local_path(runtime: Path, *parts: str) -> Path:
    """Refuse directory redirects below the caller's runtime root."""
    path = runtime
    for part in ("", *parts):
        path = path / part
        if path.is_symlink() or path.is_junction():
            raise ValueError(f"Research paths must be local directories or files: {path}")
    return path


def summary_dates(runtime: Path, market: Market) -> set[date]:
    prefix = f"emotion_summary_{market.value}_"
    days = set()
    for path in (runtime / "artifacts" / "daily").glob(f"{prefix}*.json"):
        name = path.stem.removeprefix(prefix).removesuffix("_weekend")
        try:
            day = date.fromisoformat(name)
        except ValueError:
            continue
        if day.isoformat() == name:
            days.add(day)
    return days


def read_daily_summary(runtime: Path, market: Market, day: date) -> dict | None:
    directory = runtime / "artifacts" / "daily"
    for session, suffix, legacy_provenance in (("close", "", POINT_IN_TIME), ("weekend", "_weekend", None)):
        path = directory / f"emotion_summary_{market.value}_{day}{suffix}.json"
        try:
            document = json.loads(path.read_bytes())
        except FileNotFoundError:
            continue
        if (not isinstance(document, dict)
                or (document.get("schema_version"), document.get("market"), document.get("trading_date"),
                    document.get("session")) != (2, market.value, day.isoformat(), session)
                or document.get("provenance", legacy_provenance) != POINT_IN_TIME):
            raise ValueError(f"Invalid point-in-time daily summary: {path}")
        return document
    return None


@contextmanager
def _stage(target: Path):
    with NamedTemporaryFile(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp", delete=False) as stream:
        path = Path(stream.name)
    try:
        yield path
    finally:
        path.unlink(missing_ok=True)


def _insert(connection: sqlite3.Connection, table: str, row: dict) -> None:
    sql_columns = ", ".join(row)
    placeholders = ", ".join("?" for _ in row)
    values = tuple(json.dumps(value, ensure_ascii=False, allow_nan=False) if name.endswith("_json") else value
                   for name, value in row.items())
    connection.execute(f"INSERT INTO {table} ({sql_columns}) VALUES ({placeholders})", values)


def publish_research(
    runtime: Path, market: Market, stem: str, schema: dict[str, tuple[str, str]],
    rows: Iterable[tuple[str, dict]], *, output_format: str = "both", post_hoc: bool = False,
) -> tuple[Path, ...]:
    if output_format not in {"sqlite", "jsonl", "both"}:
        raise ValueError("Unknown research output format")
    parts = ("artifacts", "research", market.value)
    output = local_path(runtime, *parts)
    output.mkdir(parents=True, exist_ok=True)
    suffixes = ("sqlite", "jsonl") if output_format == "both" else (output_format,)
    targets = {suffix: local_path(runtime, *parts, f"{stem}.{suffix}") for suffix in suffixes}
    provenance = ("provenance TEXT NOT NULL CHECK (provenance = 'POST_HOC_UNVERIFIED' AND point_in_time_verified = 0), "
                  "point_in_time_verified INTEGER NOT NULL" if post_hoc else
                  "provenance TEXT NOT NULL CHECK (provenance = 'POINT_IN_TIME_VERIFIED')")

    try:
        with file_lock(local_path(runtime, "tmp", f"{stem}.lock")), ExitStack() as staging:
            staged = {suffix: staging.enter_context(_stage(target)) for suffix, target in targets.items()}
            with ExitStack() as streams:
                connection = None
                jsonl = None
                if "sqlite" in staged:
                    connection = streams.enter_context(closing(sqlite3.connect(staged["sqlite"])))
                    connection.execute("PRAGMA journal_mode = MEMORY")
                    streams.enter_context(connection)
                    for table, (columns, primary_key) in schema.items():
                        connection.execute(f"CREATE TABLE {table} ({columns}, {provenance}, PRIMARY KEY ({primary_key}))")
                if "jsonl" in staged:
                    jsonl = streams.enter_context(staged["jsonl"].open("w", encoding="utf-8", newline="\n"))
                for table, fields in rows:
                    row = {**fields, "provenance": POST_HOC if post_hoc else POINT_IN_TIME}
                    if post_hoc:
                        row["point_in_time_verified"] = 0
                    if connection is not None:
                        _insert(connection, table, row)
                    if jsonl is not None:
                        jsonl.write(json.dumps({"table": table, **row}, ensure_ascii=False, allow_nan=False) + "\n")
            for suffix, path in staged.items():
                os.replace(path, targets[suffix])
    except sqlite3.Error as error:
        raise OSError(f"Failed to refresh research SQLite: {error}") from error
    return tuple(targets.values())
