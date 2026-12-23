"""Point-in-time filtering and source deduplication for social media posts."""

from __future__ import annotations

import re
from typing import Mapping

from emotion_index.domain.industry_mapping import resolve_symbol_sector
from emotion_index.domain.market import (
    Market,
    MarketPost,
    MarketSectors,
    MarketSourceAudit,
    MarketWeights,
    Sector,
)
from emotion_index.domain.models import ObservationWindow, SocialPost, SourceAuditSummary
from emotion_index.domain.ticker_extractor import (
    CnTickerExtractor,
    cn_symbol_variants,
    extract_us_cashtags,
)


def filter_point_in_time_posts(
    window: ObservationWindow,
    posts: tuple[SocialPost, ...],
    *,
    configured_platforms: frozenset[str] | None = None,
) -> SourceAuditSummary:
    allowed = {p.lower() for p in window.allowed_platforms}
    if configured_platforms is not None:
        allowed.intersection_update(p.lower() for p in configured_platforms)
    seen_keys: set[tuple[str, str]] = set()
    eligible: list[SocialPost] = []
    late_count = 0
    out_of_window_count = 0
    unsupported_count = 0

    for post in posts:
        platform_key = post.platform.lower()
        dedup_key = (platform_key, post.post_id)
        if dedup_key in seen_keys:
            raise ValueError(f"Duplicate post identity detected: {post.platform}:{post.post_id}")
        seen_keys.add(dedup_key)

        if platform_key not in allowed:
            unsupported_count += 1
            continue

        if post.published_at < window.window_start or post.published_at > window.cutoff_at:
            out_of_window_count += 1
            continue

        if post.available_at > window.cutoff_at:
            late_count += 1
            continue

        eligible.append(post)

    eligible.sort(key=lambda item: (item.published_at, item.platform, item.post_id))
    return SourceAuditSummary(
        total_input_posts=len(posts),
        eligible_posts=tuple(eligible),
        late_unavailable_count=late_count,
        out_of_window_count=out_of_window_count,
        unsupported_platform_count=unsupported_count,
    )


def route_market_post(post: SocialPost, sectors: MarketSectors) -> MarketPost:
    """Prefer a unique exact symbol match, then try the configured style keywords."""
    symbols: set[str] = set()
    for ticker in post.tickers:
        upper = ticker.strip().upper()
        if not upper:
            continue
        symbols.add(upper)
        if sectors.market is Market.CN:
            symbols.update(cn_symbol_variants(upper))
    matches = {
        sector for symbol, sector in sectors.by_symbol
        if symbol in symbols and sector is not Sector.BROAD_MARKET
    }
    if len(matches) != 1:
        matches = _keyword_sectors(post.text.casefold(), sectors.by_keyword)
    sector = matches.pop() if len(matches) == 1 else Sector.BROAD_MARKET
    return MarketPost(post, sectors.market, sector)


def route_sector_by_industry(
    post: SocialPost,
    market: Market,
    sectors: MarketSectors,
    *,
    industry_lookup: Mapping[str, str] | None = None,
    cn_etfs: Mapping[str, str] | None = None,
    cn_indices: Mapping[str, str] | None = None,
    cn_extractor: CnTickerExtractor | None = None,
    llm_sector: Sector | None = None,
) -> Sector:
    """Dynamically route a post to one of the four style sectors via industry priors.

    Rules:
    1. Gather mentioned symbols (explicit tickers + full-market CN extractor / US $CASHTAG).
    2. Ignore pure BROAD_MARKET and unrecognized symbols; map the rest via structural priors.
    3. Unique style -> that style; 2+ distinct styles -> BROAD_MARKET (anti-cross-talk).
    4. No non-broad symbol matched -> fall back to unique keyword match, then llm_sector.
    """
    raw_symbols: list[str] = list(post.tickers)
    if market is Market.CN and cn_extractor is not None:
        raw_symbols.extend(cn_extractor.extract(post.text))
    elif market is Market.US:
        raw_symbols.extend(extract_us_cashtags(post.text))

    fallback_map = dict(sectors.by_symbol)
    style_matches: set[Sector] = set()
    for sym in raw_symbols:
        resolved = resolve_symbol_sector(
            market,
            sym,
            industry_lookup=industry_lookup,
            cn_etfs=cn_etfs,
            cn_indices=cn_indices,
            fallback_sectors=fallback_map,
        )
        if resolved is not None and resolved is not Sector.BROAD_MARKET:
            style_matches.add(resolved)

    if len(style_matches) == 1:
        return next(iter(style_matches))
    if len(style_matches) > 1:
        return Sector.BROAD_MARKET

    kw_matches = _keyword_sectors(post.text.casefold(), sectors.by_keyword)
    if len(kw_matches) == 1:
        return next(iter(kw_matches))
    if len(kw_matches) > 1:
        return Sector.BROAD_MARKET

    if llm_sector is not None and llm_sector is not Sector.BROAD_MARKET:
        return llm_sector
    return Sector.BROAD_MARKET


def _keyword_sectors(text: str, keywords: tuple[tuple[str, Sector], ...]) -> set[Sector]:
    spans: dict[tuple[int, int], set[Sector]] = {}
    for keyword, sector in keywords:
        escaped = re.escape(keyword)
        pattern = rf"(?a:\b{escaped}\b)" if keyword.isascii() else escaped
        for match in re.finditer(pattern, text):
            spans.setdefault(match.span(), set()).add(sector)

    # A phrase such as "AI agents" gives the standalone "AI" at the same location its context.
    sectors = set()
    covered_until = 0
    for start, end in sorted(spans, key=lambda span: (span[0], -span[1])):
        if end > covered_until:
            sectors.update(spans[start, end])
            covered_until = end
    return sectors


def select_market_posts(
    window: ObservationWindow, posts: tuple[MarketPost, ...], weights: MarketWeights,
) -> MarketSourceAudit:
    market = Market(window.market)
    if weights.market != market:
        raise ValueError("weights must belong to the observation market")
    market_posts = tuple(item for item in posts if item.market == market)
    audit = filter_point_in_time_posts(
        window, tuple(item.post for item in market_posts), configured_platforms=weights.platforms,
    )
    by_identity = {(item.post.platform.lower(), item.post.post_id): item for item in market_posts}
    return MarketSourceAudit(
        window=window,
        eligible_posts=tuple(
            by_identity[(post.platform.lower(), post.post_id)] for post in audit.eligible_posts
        ),
        late_unavailable_count=audit.late_unavailable_count,
        out_of_window_count=audit.out_of_window_count,
        unsupported_platform_count=audit.unsupported_platform_count,
    )
