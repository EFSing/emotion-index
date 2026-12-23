"""Persistent content scores and daily DeepSeek submission accounting."""

from __future__ import annotations

import json
import sqlite3
import unicodedata
from dataclasses import asdict
from datetime import date
from hashlib import sha256
from pathlib import Path

from emotion_index.domain.market import Market
from emotion_index.integrations.deepseek_client import (
    ATTRIBUTION_PROMPT_VERSION, MODEL_NAME, PROMPT_VERSION, DeepSeekScore,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS llm_scores (
    content_hash TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    model_name TEXT NOT NULL,
    score_json TEXT NOT NULL,
    PRIMARY KEY (content_hash, prompt_version, model_name)
);
CREATE TABLE IF NOT EXISTS llm_submissions (
    request_day TEXT NOT NULL,
    market TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    model_name TEXT NOT NULL,
    PRIMARY KEY (request_day, market, content_hash, prompt_version, model_name),
    UNIQUE (request_day, content_hash, prompt_version, model_name)
);
CREATE TABLE IF NOT EXISTS consensus_attributions (
    market TEXT NOT NULL,
    as_of_date TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    model_name TEXT NOT NULL,
    attributions_json TEXT NOT NULL,
    PRIMARY KEY (market, as_of_date, payload_hash, prompt_version, model_name)
);
"""


def normalize_text(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).split())


def content_hash(platform: str, normalized_text: str) -> str:
    return sha256((platform + normalized_text).encode("utf-8")).hexdigest()


class ScoreCache:
    def __init__(
        self, path: Path = Path(".runtime/cache/llm_scores.sqlite"), *,
        read_only: bool = False, submission_namespace: str = "",
    ) -> None:
        self.path = path
        self.read_only = read_only
        self.submission_only = bool(submission_namespace)
        self.submission_version = PROMPT_VERSION + submission_namespace

    def __enter__(self) -> ScoreCache:
        if self.read_only:
            self.connection = None
            if self.path.is_file():
                self.connection = sqlite3.connect(self.path.absolute().as_uri() + "?mode=ro", uri=True, timeout=30)
                self.connection.execute("BEGIN")
            return self
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path, timeout=30)
        try:
            self.connection.executescript(SCHEMA)
        except sqlite3.Error:
            self.connection.close()
            raise
        return self

    def __exit__(self, *exc: object) -> None:
        if self.connection is not None:
            self.connection.close()

    def get(self, key: str) -> DeepSeekScore | None:
        if self.connection is None:
            return None
        row = self.connection.execute(
            "SELECT score_json FROM llm_scores WHERE content_hash=? AND prompt_version=? AND model_name=?",
            (key, PROMPT_VERSION, MODEL_NAME),
        ).fetchone()
        return DeepSeekScore.from_json(json.loads(row[0])) if row else None

    def versions(self, key: str) -> tuple[tuple[str, str, DeepSeekScore], ...]:
        if self.connection is None:
            return ()
        rows = self.connection.execute(
            "SELECT model_name, prompt_version, score_json FROM llm_scores WHERE content_hash=? "
            "ORDER BY model_name, prompt_version", (key,),
        )
        return tuple((model, prompt, DeepSeekScore.from_json(json.loads(score))) for model, prompt, score in rows)

    def store(self, scores: dict[str, DeepSeekScore]) -> None:
        with self.connection:
            self.connection.executemany(
                "INSERT INTO llm_scores VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
                ((key, PROMPT_VERSION, MODEL_NAME, json.dumps(asdict(score))) for key, score in scores.items()),
            )

    def submitted_keys(self, day: date) -> frozenset[str]:
        rows = self.connection.execute(
            "SELECT content_hash FROM llm_submissions WHERE request_day=? AND prompt_version=? AND model_name=?",
            (day.isoformat(), self.submission_version, MODEL_NAME),
        )
        return frozenset(key for key, in rows)

    def reserve(self, market: Market, day: date, keys: tuple[str, ...], daily_limit: int) -> tuple[str, ...]:
        """Claim uncached content before HTTP. A failure still consumes its submission slots."""
        accepted = []
        with self.connection:
            self.connection.execute("BEGIN IMMEDIATE")
            used, = self.connection.execute(
                "SELECT count(*) FROM llm_submissions WHERE request_day=? AND market=?",
                (day.isoformat(), market.value),
            ).fetchone()
            remaining = max(0, daily_limit - used)
            for key in keys:
                if len(accepted) == remaining:
                    break
                if not self.submission_only and self.get(key) is not None:
                    continue
                cursor = self.connection.execute(
                    "INSERT INTO llm_submissions VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                    (day.isoformat(), market.value, key, self.submission_version, MODEL_NAME),
                )
                if cursor.rowcount:
                    accepted.append(key)
        return tuple(accepted)

    def get_consensus_attributions(
        self, market: Market, as_of_date: str, payload_hash: str,
    ) -> dict[str, str] | None:
        if self.connection is None:
            return None
        try:
            row = self.connection.execute(
                "SELECT attributions_json FROM consensus_attributions "
                "WHERE market=? AND as_of_date=? AND payload_hash=? AND prompt_version=? AND model_name=?",
                (market.value, as_of_date, payload_hash, ATTRIBUTION_PROMPT_VERSION, MODEL_NAME),
            ).fetchone()
        except sqlite3.OperationalError:
            return None
        if not row:
            return None
        loaded = json.loads(row[0])
        return {str(k): str(v) for k, v in loaded.items()} if isinstance(loaded, dict) else None

    def store_consensus_attributions(
        self, market: Market, as_of_date: str, payload_hash: str, attributions: dict[str, str],
    ) -> None:
        with self.connection:
            self.connection.execute(
                "INSERT INTO consensus_attributions VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (
                    market.value, as_of_date, payload_hash, ATTRIBUTION_PROMPT_VERSION, MODEL_NAME,
                    json.dumps(attributions, ensure_ascii=False),
                ),
            )
