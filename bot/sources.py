from __future__ import annotations

from collections.abc import Sequence

from bot.fetchers.base import Source
from bot.storage import StateStore

SOURCES: tuple[Source, ...] = (
    Source(
        name="investingLive Central Banks",
        market="macro",
        type="rss",
        url="https://investinglive.com/feed/centralbank",
    ),
    Source(
        name="investingLive Breaking News",
        market="macro",
        type="rss",
        url="https://investinglive.com/feed/",
    ),
    Source(
        name="investingLive Forex Orders",
        market="forex",
        type="rss",
        url="https://investinglive.com/feed/forexorders/",
    ),
    Source(
        name="FXStreet News",
        market="forex",
        type="rss",
        url="https://www.fxstreet.com/rss",
    ),
    Source(
        name="CNBC Markets",
        market="global_stock",
        type="rss",
        url="https://www.cnbc.com/id/10001147/device/rss/rss.html",
    ),
    Source(
        name="CNBC Economy",
        market="macro",
        type="rss",
        url="https://www.cnbc.com/id/20910258/device/rss/rss.html",
    ),
    Source(
        name="MarketWatch Top Stories",
        market="global_stock",
        type="rss",
        url="https://feeds.marketwatch.com/marketwatch/topstories",
    ),
    Source(
        name="Investing.com News",
        market="global_stock",
        type="rss",
        url="https://www.investing.com/rss/news.rss",
    ),
    Source(
        name="Reuters (Google News)",
        market="macro",
        type="google_news",
        url=(
            "https://news.google.com/rss/search?"
            "q=site%3Areuters.com+%28markets+OR+forex+OR+economy%29"
        ),
        verification_note="Unofficial Reuters-restricted Google News RSS query.",
    ),
)


async def load_sources(
    store: StateStore, base: Sequence[Source] | None = None
) -> tuple[Source, ...]:
    """Built-in sources (minus removed ones) plus owner-added RSS sources."""
    built_in = SOURCES if base is None else base
    active = [
        source for source in built_in if not await store.source_removed(source.name)
    ]
    for name, url, market in await store.custom_sources():
        active.append(Source(name=name, market=market, type="rss", url=url))  # type: ignore[arg-type]
    return tuple(active)
