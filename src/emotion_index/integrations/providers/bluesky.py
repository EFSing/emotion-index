"""Public multi-author Bluesky feeds for US market discussion."""

import json

from emotion_index.integrations.providers.http import PaginatedFeed, json_list, with_query


def _next_url(url: str, body: bytes) -> str | None:
    page = json.loads(body)
    cursor = page.get("cursor")
    if page["feed"] and isinstance(cursor, str) and cursor.strip():
        return with_query(url, cursor=cursor)
    return None


def feeds(config: dict) -> tuple[PaginatedFeed, ...]:
    base = "https://public.api.bsky.app/xrpc/app.bsky.feed.getFeed"
    validate = json_list("feed")
    return tuple(
        PaginatedFeed(
            "bluesky", f"feed:{name}", with_query(base, feed=uri, limit=config["limit"]), validate,
            max_pages=config["max_pages"], delay_seconds=config["delay_seconds"], next_url=_next_url,
        )
        for name, uri in config["feeds"].items()
    )
