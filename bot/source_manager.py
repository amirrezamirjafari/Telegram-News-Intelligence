from __future__ import annotations

import html
import re
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import feedparser
import httpx

from bot.fetchers.base import USER_AGENT, FeedEntry
from bot.fetchers.rss import RssFetcher

MAX_FEED_BYTES = 5_000_000
MAX_NAME_LENGTH = 40
_LINK_TAG = re.compile(r"<link\b[^>]*>", re.IGNORECASE)
_FEED_TYPE = re.compile(r"application/(?:rss|atom)\+xml", re.IGNORECASE)
_HREF = re.compile(r"href\s*=\s*[\"']([^\"']+)[\"']", re.IGNORECASE)


class SourceResolveError(ValueError):
    """Raised with a Persian, user-facing message."""


@dataclass(frozen=True)
class ResolvedFeed:
    name: str
    url: str
    entries: tuple[FeedEntry, ...]


async def resolve_feed(
    url: str, client: httpx.AsyncClient | None = None
) -> ResolvedFeed:
    """Accept a feed URL or a site URL and return a validated RSS/Atom feed."""
    parts = urlsplit(url.strip())
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise SourceResolveError("آدرس باید با http:// یا https:// شروع شود.")

    owns_client = client is None
    http = client or httpx.AsyncClient(
        headers={"User-Agent": USER_AGENT},
        timeout=httpx.Timeout(15.0, connect=8.0),
        follow_redirects=True,
    )
    try:
        content, final_url = await _download(http, url.strip())
        parsed = _parse(content)
        if not parsed.entries:
            feed_url = _discover_feed_url(content, final_url)
            if feed_url is None:
                raise SourceResolveError(
                    "در این آدرس فید RSS معتبری پیدا نشد. آدرس خود فید را بفرستید."
                )
            content, final_url = await _download(http, feed_url)
            parsed = _parse(content)
            if not parsed.entries:
                raise SourceResolveError("فید پیدا‌شده خبری ندارد یا قابل خواندن نیست.")
    finally:
        if owns_client:
            await http.aclose()

    title = " ".join(html.unescape(str(parsed.feed.get("title", ""))).split())
    name = (title or (urlsplit(final_url).hostname or "منبع جدید"))[:MAX_NAME_LENGTH]
    # parse_entries does not use `self`, so no fetcher instance is needed.
    entries, _ = RssFetcher.parse_entries(None, content)  # type: ignore[arg-type]
    return ResolvedFeed(name=name, url=final_url, entries=entries)


async def _download(client: httpx.AsyncClient, url: str) -> tuple[bytes, str]:
    try:
        response = await client.get(url)
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        raise SourceResolveError(
            f"سایت پاسخ نامعتبر داد (HTTP {exc.response.status_code})."
        ) from exc
    except httpx.HTTPError as exc:
        raise SourceResolveError("اتصال به این آدرس ممکن نشد.") from exc
    if len(response.content) > MAX_FEED_BYTES:
        raise SourceResolveError("حجم پاسخ بیش از حد بزرگ است.")
    return response.content, str(response.url)


def _parse(content: bytes) -> feedparser.FeedParserDict:
    return feedparser.parse(content)


def _discover_feed_url(content: bytes, base_url: str) -> str | None:
    text = content.decode("utf-8", errors="ignore")
    for tag in _LINK_TAG.findall(text):
        if "alternate" in tag.lower() and _FEED_TYPE.search(tag):
            href = _HREF.search(tag)
            if href:
                return urljoin(base_url, html.unescape(href.group(1)))
    return None