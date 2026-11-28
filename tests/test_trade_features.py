from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import httpx

from bot.analyzer import InvalidAnalysisResponse, NewsAnalysis, validate_analysis
from bot.classification import classify_market
from bot.formatter import format_analysis_message
from bot.pipeline import CallBudgetExceeded, NewsPipeline
from bot.source_manager import SourceResolveError, resolve_feed
from bot.sources import SOURCES, load_sources
from bot.storage import StateStore

PERSIAN_SUMMARY = "طبق گزارش منبع، شاخص دلار بالا رفت. بازار منتظر داده‌های بعدی است."
BASE_ANALYSIS = {
    "summary_fa": PERSIAN_SUMMARY,
    "assets": ["DXY"],
    "sentiment": "negative",
    "impact": "medium",
    "reasoning_fa": "در صورت صحت خبر، فشار بر دارایی‌های ریسکی محتمل است.",
    "confidence": 0.6,
    "relevant": True,
    "title_fa": "شاخص دلار بالا رفت",
    "directions": [{"asset": "DXY", "direction": "up"}],
}

RSS = (
    b'<?xml version="1.0"?><rss version="2.0"><channel><title>Test Feed</title>'
    b"<item><title>Fed holds interest rates steady</title>"
    b"<link>https://example.test/a</link></item>"
    b"<item><title>Local council approves a new park</title>"
    b"<link>https://example.test/b</link></item>"
    b"</channel></rss>"
)


class ClassificationTests(unittest.TestCase):
    def test_common_words_are_not_currency_codes_or_the_fed(self) -> None:
        self.assertIsNone(classify_market("Trump says he will try to reach a deal"))
        self.assertIsNone(classify_market("The mother fed the baby"))

    def test_insider_trades_and_regional_closes_are_dropped(self) -> None:
        self.assertIsNone(
            classify_market("Tronox CEO John Romano buys $139,320 in company stock")
        )
        self.assertIsNone(
            classify_market("France stocks higher at close of trade; CAC 40 up 1.61%")
        )

    def test_target_topics_are_kept(self) -> None:
        self.assertEqual(classify_market("Oil prices jump as OPEC+ delays output"), "forex")
        self.assertEqual(classify_market("Treasury yields rise after jobs report"), "macro")
        self.assertEqual(classify_market("Nvidia surges on AI chip demand"), "global_stock")
        self.assertEqual(
            classify_market("US stocks higher at close of trade; Dow Jones up 0.5%"),
            "global_stock",
        )


class AnalysisFieldTests(unittest.TestCase):
    def test_new_optional_fields_round_trip(self) -> None:
        analysis = validate_analysis(BASE_ANALYSIS)
        self.assertTrue(analysis.relevant)
        self.assertEqual(analysis.directions, (("DXY", "up"),))
        self.assertEqual(validate_analysis(analysis.to_dict()), analysis)

    def test_invalid_direction_is_rejected(self) -> None:
        bad = {**BASE_ANALYSIS, "directions": [{"asset": "DXY", "direction": "sideways"}]}
        with self.assertRaises(InvalidAnalysisResponse):
            validate_analysis(bad)

    def test_compact_message_shows_chart_impact_and_sentiment(self) -> None:
        message = format_analysis_message(
            title="English title",
            market="macro",
            source_name="Source & Co",
            published_at="2026-11-26T17:18:00+00:00",
            analysis=validate_analysis(BASE_ANALYSIS),
            link="https://example.test/a?x=1&y=2",
        )
        self.assertIn("شاخص دلار بالا رفت", message)
        self.assertIn("▲ صعودی", message)
        self.assertIn("سنتیمنت", message)
        self.assertIn("17:18 UTC", message)
        self.assertIn("Source &amp; Co", message)
        self.assertNotIn("English title", message)


class SourceManagementTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = StateStore(str(Path(self.temp_dir.name) / "sources.sqlite3"))
        await self.store.open()

    async def asyncTearDown(self) -> None:
        await self.store.close()
        self.temp_dir.cleanup()

    async def test_custom_source_add_and_remove(self) -> None:
        self.assertTrue(await self.store.add_custom_source("Mine", "https://x.test/rss", "macro"))
        self.assertFalse(await self.store.add_custom_source("Mine", "https://y.test/rss", "macro"))
        names = [source.name for source in await load_sources(self.store)]
        self.assertEqual(names[-1], "Mine")
        await self.store.remove_source("Mine")
        self.assertNotIn("Mine", [s.name for s in await load_sources(self.store)])

    async def test_built_in_source_can_be_removed_and_restored(self) -> None:
        name = SOURCES[0].name
        await self.store.remove_source(name)
        self.assertNotIn(name, [s.name for s in await load_sources(self.store)])
        await self.store.set_source_removed(name, False)
        self.assertIn(name, [s.name for s in await load_sources(self.store)])


class ResolveFeedTests(unittest.IsolatedAsyncioTestCase):
    def client(self, routes: dict[str, tuple[int, bytes]]) -> httpx.AsyncClient:
        def handler(request: httpx.Request) -> httpx.Response:
            status, body = routes.get(str(request.url), (404, b""))
            return httpx.Response(status, content=body)

        return httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=True)

    async def test_direct_feed(self) -> None:
        async with self.client({"https://site.test/feed": (200, RSS)}) as client:
            feed = await resolve_feed("https://site.test/feed", client)
        self.assertEqual(feed.name, "Test Feed")
        self.assertEqual(len(feed.entries), 2)

    async def test_site_url_discovers_its_feed(self) -> None:
        html_page = (
            b'<html><head><link rel="alternate" type="application/rss+xml" '
            b'href="/feed.xml"></head></html>'
        )
        routes = {
            "https://site.test/": (200, html_page),
            "https://site.test/feed.xml": (200, RSS),
        }
        async with self.client(routes) as client:
            feed = await resolve_feed("https://site.test/", client)
        self.assertEqual(feed.url, "https://site.test/feed.xml")

    async def test_invalid_inputs_raise_user_facing_errors(self) -> None:
        async with self.client({"https://site.test/": (200, b"<html></html>")}) as client:
            with self.assertRaises(SourceResolveError):
                await resolve_feed("https://site.test/", client)
            with self.assertRaises(SourceResolveError):
                await resolve_feed("ftp://site.test/feed", client)
            with self.assertRaises(SourceResolveError):
                await resolve_feed("https://missing.test/feed", client)


class FakeGemini:
    def __init__(self, relevant: bool | None, impact: str = "medium") -> None:
        self.relevant = relevant
        self.impact = impact

    async def analyze(self, title: str, summary: str | None, budget: object):
        if not await budget():  # type: ignore[operator]
            raise CallBudgetExceeded("budget")
        data = {**BASE_ANALYSIS, "impact": self.impact, "relevant": self.relevant}
        return validate_analysis(data)

    async def close(self) -> None:
        return None


class FakeDeepSeek:
    async def analyze(self, *args: object) -> NewsAnalysis:
        raise AssertionError("DeepSeek must not be called")

    async def close(self) -> None:
        return None


class Messages:
    def __init__(self) -> None:
        self.items: list[str] = []

    async def put(self, message: str, parse_mode: str | None = None) -> None:
        self.items.append(message)


class ImmediateDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = StateStore(str(Path(self.temp_dir.name) / "fresh.sqlite3"))
        await self.store.open()
        await self.store.record_story("Src", "Dollar index rises sharply today", "https://e.test/1", "s", market="forex")
        self.messages = Messages()

    async def asyncTearDown(self) -> None:
        await self.store.close()
        self.temp_dir.cleanup()

    async def status(self) -> str:
        cursor = await self.store._connection().execute("SELECT analysis_status FROM seen_stories")
        row = await cursor.fetchone()
        await cursor.close()
        return row[0]

    def pipeline(self, gemini: FakeGemini, immediate: bool) -> NewsPipeline:
        return NewsPipeline(
            gemini,  # type: ignore[arg-type]
            FakeDeepSeek(),  # type: ignore[arg-type]
            gemini_calls_per_cycle=5,
            deepseek_daily_call_cap=5,
            immediate_delivery=immediate,
        )

    async def test_relevant_medium_story_is_sent_immediately(self) -> None:
        await self.pipeline(FakeGemini(True), True).process_pending_stories(self.store, self.messages)
        self.assertEqual(len(self.messages.items), 1)
        self.assertEqual(await self.status(), "processed")

    async def test_irrelevant_story_is_filtered_silently(self) -> None:
        await self.pipeline(FakeGemini(False, "high"), True).process_pending_stories(self.store, self.messages)
        self.assertEqual(self.messages.items, [])
        self.assertEqual(await self.status(), "irrelevant")

    async def test_digest_mode_still_defers(self) -> None:
        await self.pipeline(FakeGemini(True), False).process_pending_stories(self.store, self.messages)
        self.assertEqual(self.messages.items, [])
        self.assertEqual(await self.status(), "deferred")
        