"""Finnhub free-tier general and per-company news."""

from datetime import date, timedelta
from typing import Mapping

from emotion_index.integrations.providers.http import Feed, json_list, with_query

BASE_URL = "https://finnhub.io/api/v1"


def feeds(config: dict, env: Mapping[str, str], day: date) -> tuple[Feed, ...]:
    token = env.get("EMOTION_INDEX_FINNHUB_TOKEN", "").strip()
    if not token:
        return ()
    headers = (("X-Finnhub-Token", token),)
    validate = json_list()
    category = config["category"]
    start = day - timedelta(days=config["lookback_days"])
    date_range = {"from": start.isoformat(), "to": day.isoformat()}
    return (
        Feed("us_news", f"finnhub_news:{category}", with_query(f"{BASE_URL}/news", category=category),
             validate, headers),
        *(Feed("us_news", f"finnhub_news:{symbol}",
               with_query(f"{BASE_URL}/company-news", symbol=symbol, **date_range), validate, headers)
          for symbol in config["symbols"]),
    )
