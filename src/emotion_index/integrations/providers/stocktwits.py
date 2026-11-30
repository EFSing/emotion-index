"""StockTwits public v2 symbol streams."""

import json

from emotion_index.integrations.providers.http import PaginatedFeed, json_list, with_query


def _next_url(url: str, body: bytes) -> str | None:
    page = json.loads(body)
    cursor = page.get("cursor")
    if not page["messages"] or not isinstance(cursor, dict) or cursor.get("more") is False:
        return None
    max_id = cursor.get("max", cursor.get("min_id"))
    if type(max_id) is int and max_id > 0:
        return with_query(url, max=max_id)
    if isinstance(max_id, str) and max_id.isascii() and max_id.isdigit() and max_id.strip("0"):
        return with_query(url, max=max_id)
    return None


def feeds(config: dict) -> tuple[PaginatedFeed, ...]:
    validate = json_list("messages")
    return tuple(
        PaginatedFeed(
            "stocktwits", symbol, f"https://api.stocktwits.com/api/2/streams/symbol/{symbol}.json", validate,
            max_pages=config["max_pages"], delay_seconds=config["delay_seconds"], next_url=_next_url,
        )
        for symbol in config["symbols"]
    )
