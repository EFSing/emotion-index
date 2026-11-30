"""ApeWisdom public Reddit stock mention aggregates."""

import json

from emotion_index.integrations.providers.http import PaginatedFeed, json_list


def _next_url(url: str, body: bytes) -> str | None:
    page = json.loads(body)
    prefix, _, number = url.rpartition("/")
    current = int(number)
    pages = page.get("pages")
    if not page["results"] or (type(pages) is int and current >= pages):
        return None
    return f"{prefix}/{current + 1}"


def feeds(config: dict) -> tuple[PaginatedFeed, ...]:
    name = config["filter"]
    return (PaginatedFeed(
        "apewisdom", name, f"https://apewisdom.io/api/v1.0/filter/{name}/page/1", json_list("results"),
        max_pages=config["max_pages"], next_url=_next_url,
    ),)
