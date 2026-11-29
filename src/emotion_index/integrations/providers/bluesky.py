"""Public Bluesky feeds from accounts that cover US markets."""

from urllib.parse import urlencode

from emotion_index.integrations.providers.http import Feed, json_list

AUTHORS = (
    "barchart.com",
    "bobeunlimited.bsky.social",
    "cnbc.com",
    "wsj.com",
    "yahoofinance.com",
)


def feeds() -> tuple[Feed, ...]:
    base = "https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed?"
    validate = json_list("feed")
    return tuple(
        Feed("bluesky", f"author:{author}",
             base + urlencode({"actor": author, "filter": "posts_no_replies", "limit": 50}), validate)
        for author in AUTHORS
    )
