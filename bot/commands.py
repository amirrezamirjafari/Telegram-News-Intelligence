from __future__ import annotations

import hashlib
import html
from datetime import datetime
from typing import Final

from telegram import (
    BotCommand,
    BotCommandScopeChat,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
)
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
)

from bot.calendar.models import CalendarEvent
from bot.classification import classify_entry
from bot.config import Settings
from bot.digest import send_deferred_digest
from bot.fetchers.base import Source
from bot.scheduler import OwnerMessageQueue
from bot.source_manager import SourceResolveError, resolve_feed
from bot.sources import SOURCES, load_sources
from bot.storage import SourceState, StateStore

MARKETS: Final[tuple[tuple[str, str], ...]] = (
    ("forex", "فارکس"),
    ("global_stock", "سهام جهانی"),
    ("macro", "اقتصاد کلان"),
)

OWNER_COMMANDS: Final[tuple[BotCommand, ...]] = (
    BotCommand("status", "وضعیت ربات و خبرها"),
    BotCommand("sources", "مدیریت منابع خبری"),
    BotCommand("markets", "مدیریت بازارها"),
    BotCommand("calendar", "رویدادهای اقتصادی امروز"),
    BotCommand("addsource", "افزودن منبع خبری (سایت یا RSS)"),
    BotCommand("removesource", "حذف منبع خبری"),
)


async def publish_owner_commands(
    application: Application, owner_chat_id: int
) -> None:
    await application.bot.set_my_commands(
        OWNER_COMMANDS,
        scope=BotCommandScopeChat(owner_chat_id),
    )


def register_handlers(application: Application) -> None:
    for command, handler in (
        ("start", start_command),
        ("status", status_command),
        ("sources", sources_command),
        ("markets", markets_command),
        ("calendar", calendar_command),
        ("calender", calendar_command),
        ("addsource", addsource_command),
        ("removesource", removesource_command),
        ("digest", digest_command),
        ("pause", pause_command),
        ("resume", resume_command),
    ):
        application.add_handler(CommandHandler(command, handler))
    application.add_handler(
        CallbackQueryHandler(toggle_callback, pattern=r"^(source|market):")
    )
    application.add_handler(
        CallbackQueryHandler(remove_source_callback, pattern=r"^rmsrc:")
    )


async def start_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    if await _authorized_settings(update, context) is None:
        return
    await _messages(context).put(
        "ربات اخبار بازار فعال است.\n"
        "/status — وضعیت منابع و خبرها\n"
        "/sources — روشن یا خاموش‌کردن منابع\n"
        "/addsource — افزودن منبع (آدرس سایت یا RSS)\n"
        "/removesource — حذف منبع\n"
        "/markets — مدیریت بازارها\n"
        "/calendar — رویدادهای مهم امروز\n"
        "/digest — ارسال فوری خلاصهٔ خبرهای کم‌تأثیر و متوسط\n"
        "/pause و /resume — توقف یا ادامهٔ پایش خودکار"
    )


async def status_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    settings = await _authorized_settings(update, context)
    if settings is None:
        return

    store = _store(context)
    counts = await store.story_counts()
    paused = await store.is_paused()
    lines = [
        f"<b>وضعیت پایش:</b> {'متوقف' if paused else 'فعال'}",
        f"<b>خبرهای ذخیره‌شده:</b> {counts.total}",
        f"<b>تحلیل‌شده:</b> {counts.processed}",
        f"<b>تحلیل‌های ناموفق (نیازمند بررسی):</b> {counts.failed_analysis}",
        f"<b>خبرهای کم‌تأثیر و متوسط در انتظار digest:</b> {counts.deferred}",
        f"<b>ارسال‌شده در digest:</b> {counts.digest_delivered}",
        "<b>بر اساس بازار:</b>",
    ]
    lines.extend(
        f"• {label}: {counts.by_market.get(market, 0)}"
        for market, label in MARKETS
    )
    lines.append("<b>آخرین دریافت هر منبع:</b>")
    sources = await load_sources(store, SOURCES)
    for source in sources:
        state = await store.get(source.name)
        enabled = await store.source_enabled(source.name, source.enabled)
        lines.append(
            _source_status_line(source, state, enabled, settings)
        )
    failing = [
        source.name
        for source in sources
        if (state := await store.get(source.name)).consecutive_failures > 0
        or state.disabled
    ]
    lines.append(
        "<b>منابع دارای خطا:</b> "
        + (", ".join(html.escape(name) for name in failing) if failing else "ندارد")
    )
    await _messages(context).put("\n".join(lines), parse_mode="HTML")


async def sources_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    if await _authorized_settings(update, context) is None:
        return
    sources = await load_sources(_store(context), SOURCES)
    enabled_map = {
        index: await _store(context).source_enabled(source.name, source.enabled)
        for index, source in enumerate(sources)
    }
    await _messages(context).put(
        "برای روشن یا خاموش‌کردن هر منبع، دکمهٔ آن را انتخاب کنید:",
        reply_markup=_source_keyboard(enabled_map, sources),
    )


async def markets_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    if await _authorized_settings(update, context) is None:
        return
    enabled_map = {
        market: await _store(context).market_enabled(market)
        for market, _label in MARKETS
    }
    await _messages(context).put(
        "بازارهای فعال برای دریافت خبر:",
        reply_markup=_market_keyboard(enabled_map),
    )


async def calendar_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    settings = await _authorized_settings(update, context)
    if settings is None:
        return

    now = datetime.now(settings.timezone)
    todays_events = [
        event
        for event in await _store(context).calendar_events()
        if event.impact == "high"
        and event.event_at.astimezone(settings.timezone).date() == now.date()
    ]
    if not todays_events:
        await _messages(context).put("امروز رویداد اقتصادی پر‌اهمیت ثبت نشده است.")
        return

    await _messages(context).put(
        "\n\n".join(_format_calendar_event(event, settings) for event in todays_events),
        parse_mode="HTML",
    )


async def addsource_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    if await _authorized_settings(update, context) is None:
        return
    messages = _messages(context)
    args = context.args or []
    if not args:
        await messages.put(
            "آدرس سایت یا فید RSS را بعد از دستور بفرستید (نام اختیاری است):\n"
            "/addsource https://example.com/feed نام‌منبع"
        )
        return

    store = _store(context)
    try:
        feed = await resolve_feed(args[0])
    except SourceResolveError as exc:
        await messages.put(f"افزودن منبع ناموفق بود: {exc}")
        return

    for built_in in SOURCES:
        if built_in.url == feed.url and await store.source_removed(built_in.name):
            await store.set_source_removed(built_in.name, False)
            await messages.put(f"منبع «{built_in.name}» دوباره فعال شد.")
            return

    name = " ".join(args[1:]).strip()[:40] or feed.name
    current = await load_sources(store, SOURCES)
    taken = {source.name.casefold() for source in (*current, *SOURCES)}
    if feed.url in {source.url for source in current}:
        await messages.put("این منبع قبلاً اضافه شده است.")
        return
    if name.casefold() in taken or not await store.add_custom_source(
        name, feed.url, "macro"
    ):
        await messages.put(
            "منبعی با این نام وجود دارد؛ نام دیگری بعد از آدرس بنویسید."
        )
        return

    # Existing items become the baseline so only new stories are delivered.
    seeded = 0
    for entry in feed.entries:
        classified = classify_entry(entry)
        if classified is None:
            continue
        await store.record_story(
            name,
            classified.title,
            classified.link,
            classified.summary,
            market=classified.market,
            published_at=(
                classified.published_at.isoformat()
                if classified.published_at is not None
                else None
            ),
            analysis_status="seeded",
        )
        seeded += 1
    await messages.put(
        f"✅ منبع «{name}» اضافه شد. {seeded} خبر موجود به‌عنوان پایه ثبت شد "
        "و از این به بعد فقط خبرهای تازهٔ مرتبط ارسال می‌شود."
    )


async def removesource_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    if await _authorized_settings(update, context) is None:
        return
    sources = await load_sources(_store(context), SOURCES)
    if not sources:
        await _messages(context).put("هیچ منبعی باقی نمانده است.")
        return
    await _messages(context).put(
        "منبعی که می‌خواهید حذف شود را انتخاب کنید:",
        reply_markup=_remove_keyboard(sources),
    )


async def remove_source_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    if query is None:
        return
    if await _authorized_settings(update, context) is None:
        await query.answer()
        return
    store = _store(context)
    key = (query.data or "").partition(":")[2]
    sources = await load_sources(store, SOURCES)
    target = next((item for item in sources if _source_key(item.name) == key), None)
    if target is None:
        await query.answer("این منبع دیگر وجود ندارد.", show_alert=True)
        return
    await store.remove_source(target.name)
    remaining = await load_sources(store, SOURCES)
    if remaining:
        await query.edit_message_reply_markup(
            reply_markup=_remove_keyboard(remaining)
        )
    else:
        await query.edit_message_text("همهٔ منابع حذف شدند.")
    await query.answer(f"{target.name} حذف شد")


async def digest_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    if await _authorized_settings(update, context) is None:
        return
    delivered = await send_deferred_digest(_store(context), _messages(context))
    if delivered == 0:
        await _messages(context).put(
            "خبر کم‌تأثیر یا متوسطِ آمادهٔ ارسال وجود ندارد."
        )


async def pause_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    if await _authorized_settings(update, context) is None:
        return
    await _store(context).set_paused(True)
    await _messages(context).put(
        "پایش خودکار متوقف شد. برای ادامه از /resume استفاده کنید."
    )


async def resume_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    if await _authorized_settings(update, context) is None:
        return
    await _store(context).set_paused(False)
    await _messages(context).put("پایش خودکار از سر گرفته شد.")


async def toggle_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    if query is None:
        return
    if await _authorized_settings(update, context) is None:
        await query.answer()
        return
    data = query.data or ""
    if data.startswith("source:"):
        sources = await load_sources(_store(context), SOURCES)
        try:
            index = int(data.partition(":")[2])
            source = sources[index]
        except (IndexError, ValueError):
            await query.answer("منبع نامعتبر است.", show_alert=True)
            return
        enabled = await _store(context).toggle_source_enabled(
            source.name, source.enabled
        )
        enabled_map = {
            source_index: await _store(context).source_enabled(
                item.name, item.enabled
            )
            for source_index, item in enumerate(sources)
        }
        await query.edit_message_reply_markup(
            reply_markup=_source_keyboard(enabled_map, sources)
        )
        await query.answer(f"{source.name}: {'روشن' if enabled else 'خاموش'}")
        return

    market = data.partition(":")[2]
    if market not in {item[0] for item in MARKETS}:
        await query.answer("بازار نامعتبر است.", show_alert=True)
        return
    enabled = await _store(context).toggle_market_enabled(market)
    enabled_map = {
        key: await _store(context).market_enabled(key)
        for key, _label in MARKETS
    }
    await query.edit_message_reply_markup(
        reply_markup=_market_keyboard(enabled_map)
    )
    await query.answer(f"{_market_label(market)}: {'روشن' if enabled else 'خاموش'}")


async def _authorized_settings(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> Settings | None:
    settings: Settings = context.application.bot_data["settings"]
    chat = update.effective_chat
    if chat is None or chat.id != settings.owner_chat_id:
        return None
    return settings


def _store(context: ContextTypes.DEFAULT_TYPE) -> StateStore:
    return context.application.bot_data["state_store"]


def _messages(context: ContextTypes.DEFAULT_TYPE) -> OwnerMessageQueue:
    return context.application.bot_data["owner_messages"]


def _source_keyboard(
    enabled_map: dict[int, bool],
    sources: tuple[Source, ...] | None = None,
) -> InlineKeyboardMarkup:
    sources = SOURCES if sources is None else sources
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    f"{'✅' if enabled_map[index] else '❌'} {source.name}",
                    callback_data=f"source:{index}",
                )
            ]
            for index, source in enumerate(sources)
        ]
    )


def _source_key(name: str) -> str:
    return hashlib.sha1(name.encode("utf-8")).hexdigest()[:10]


def _remove_keyboard(sources: tuple[Source, ...]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    f"🗑 {source.name}",
                    callback_data=f"rmsrc:{_source_key(source.name)}",
                )
            ]
            for source in sources
        ]
    )


def _market_keyboard(enabled_map: dict[str, bool]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    f"{'✅' if enabled_map[market] else '❌'} {label}",
                    callback_data=f"market:{market}",
                )
            ]
            for market, label in MARKETS
        ]
    )


def _source_status_line(
    source: Source,
    state: SourceState,
    enabled: bool,
    settings: Settings,
) -> str:
    if not enabled:
        state_label = "خاموش"
    elif state.disabled:
        state_label = "غیرفعال پس از خطا"
    elif state.consecutive_failures:
        state_label = f"خطا {state.consecutive_failures}"
    else:
        state_label = "فعال"
    last_fetched = _format_time(state.last_fetched_at, settings)
    error = (
        f" — {html.escape(state.last_error)}"
        if state.last_error and state.consecutive_failures
        else ""
    )
    return (
        f"• {html.escape(source.name)}: {state_label}; "
        f"آخرین دریافت: {last_fetched}{error}"
    )


def _format_calendar_event(event: CalendarEvent, settings: Settings) -> str:
    event_time = event.event_at.astimezone(settings.timezone).strftime(
        "%H:%M %Z"
    )
    return (
        f"<b>{html.escape(event.title)}</b>\n"
        f"{html.escape(event.currency)} — {event_time}"
    )


def _format_time(value: str | None, settings: Settings) -> str:
    if value is None:
        return "هنوز دریافت نشده"
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return "نامشخص"
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=settings.timezone)
    return parsed.astimezone(settings.timezone).strftime("%Y-%m-%d %H:%M")


def _market_label(market: str) -> str:
    return next(label for key, label in MARKETS if key == market)
