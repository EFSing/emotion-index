"""Public multi-author Bluesky feeds for US market discussion."""

from urllib.parse import urlencode

from emotion_index.integrations.providers.http import Feed, json_list

PUBLIC_FEEDS = (
    ("stock_market", "at://did:plc:u7et7kmw7evmiefdmlf2gztd/app.bsky.feed.generator/aaai6g5vh2irq"),
    ("trading", "at://did:plc:vo7tbj7e6pzsvjf2ghihkjun/app.bsky.feed.generator/aaafqx3dmqud2"),
    ("bluestocks", "at://did:plc:t26pw5zbvjkx5z5eo3axomoc/app.bsky.feed.generator/stock-market"),
)


def feeds() -> tuple[Feed, ...]:
    base = "https://public.api.bsky.app/xrpc/app.bsky.feed.getFeed?"
    validate = json_list("feed")
    return tuple(
        Feed("bluesky", f"feed:{name}", base + urlencode({"feed": uri, "limit": 65}), validate)
        for name, uri in PUBLIC_FEEDS
    )
