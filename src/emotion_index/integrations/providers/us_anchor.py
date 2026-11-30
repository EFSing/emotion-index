"""US anchor inputs from Yahoo Finance, Cboe and optional providers."""

import json
from collections import deque
from csv import DictReader, Error as CsvError
from datetime import datetime
from io import StringIO
from typing import Mapping
from urllib.parse import quote, urlencode

from emotion_index.domain.anchor import DailyBar
from emotion_index.domain.models import parse_utc_timestamp
from emotion_index.integrations.providers.http import Feed

SYMBOLS = ("^VIX", "SPY", "QQQ", "XLF", "IWM", "XLU")
CBOE_VIX_URL = "https://cdn-api.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv"


def _cnn(body: bytes) -> str | None:
    anchor = json.loads(body)["fear_and_greed"]
    score = anchor["score"]
    if type(score) not in {int, float} or not 0 <= score <= 100:
        return "INVALID_ANCHOR"
    parse_utc_timestamp(anchor["timestamp"], "CNN timestamp")
    return None


def _yahoo(body: bytes) -> str | None:
    chart = json.loads(body)["chart"]
    if chart.get("error") or not chart.get("result"):
        return "ANCHOR_DATA_UNAVAILABLE"
    result = chart["result"][0]
    if not result["timestamp"] or not result["indicators"]["quote"][0]["close"]:
        return "ANCHOR_DATA_UNAVAILABLE"
    return None


def _finnhub(body: bytes) -> str | None:
    if not isinstance(json.loads(body)["sentiment"], dict):
        return "INVALID_ANCHOR"
    return None


def cboe_vix_bars(body: bytes, *, limit: int | None = 90) -> tuple[DailyBar, ...]:
    rows = DictReader(StringIO(body.decode("utf-8-sig")))
    try:
        recent = deque(rows, maxlen=limit)
    except CsvError as error:
        raise ValueError("invalid Cboe VIX CSV") from error
    return tuple(DailyBar(datetime.strptime(row["DATE"], "%m/%d/%Y").date(), float(row["CLOSE"]), None)
                 for row in recent)


def _cboe(body: bytes) -> str | None:
    return None if cboe_vix_bars(body) else "ANCHOR_DATA_UNAVAILABLE"


def feeds(env: Mapping[str, str]) -> tuple[Feed, ...]:
    base = "https://query1.finance.yahoo.com/v8/finance/chart/"
    yahoo = tuple(
        Feed("us_anchor", f"yahoo:{symbol}", base + quote(symbol, safe="") + "?range=3mo&interval=1d", _yahoo)
        for symbol in SYMBOLS
    )
    token = env.get("EMOTION_INDEX_FINNHUB_TOKEN", "").strip()
    enabled = env.get("EMOTION_INDEX_FINNHUB_SENTIMENT_ENABLED") == "1" and bool(token)
    finnhub_url = "https://finnhub.io/api/v1/news-sentiment?" + urlencode({"symbol": "SPY"})
    return (
        Feed("us_anchor", "cnn_fear_and_greed", env.get("EMOTION_INDEX_CNN_FEAR_GREED_URL", "").strip(), _cnn),
        *yahoo,
        Feed("us_anchor", "cboe:^VIX", CBOE_VIX_URL, _cboe),
        Feed("us_anchor", "finnhub:SPY", finnhub_url if enabled else "", _finnhub,
             (("X-Finnhub-Token", token),) if enabled else ()),
    )
