from __future__ import annotations

import html
from datetime import datetime, timezone
from urllib.parse import urlsplit

from bot.analyzer import NewsAnalysis

MARKET_LABELS = {
    "forex": "فارکس",
    "global_stock": "سهام جهانی",
    "macro": "اقتصاد کلان",
}
IMPACT_LABELS = {
    "low": ("🟢", "کم"),
    "medium": ("🟠", "متوسط"),
    "high": ("🔴", "زیاد"),
}
SENTIMENT_LABELS = {
    "positive": "مثبت",
    "negative": "منفی",
    "neutral": "خنثی",
}


def format_analysis_message(
    *,
    title: str,
    market: str | None,
    source_name: str,
    published_at: str | None,
    analysis: NewsAnalysis,
    link: str,
) -> str:
    if analysis.title_fa is not None:
        return _format_compact_message(
            source_name=source_name,
            published_at=published_at,
            analysis=analysis,
            link=link,
        )
    impact_emoji, impact_label = IMPACT_LABELS[analysis.impact]
    safe_title = _escape(title[:800])
    safe_market = _escape(MARKET_LABELS.get(market, "نامشخص"))
    safe_source = _escape(source_name[:120])
    safe_time = _escape(_format_time(published_at))
    safe_summary = _escape(analysis.summary_fa[:1200])
    safe_assets = _escape("، ".join(analysis.assets)[:600] or "نامشخص")
    safe_sentiment = _escape(SENTIMENT_LABELS[analysis.sentiment])
    safe_reasoning = _escape(analysis.reasoning_fa[:300])
    safe_impact = _escape(impact_label)
    confidence_line = (
        f"<b>ارزیابی اولیهٔ مدل (غیرکالیبره):</b> "
        f"{analysis.confidence:.0%}"
        if analysis.confidence is not None
        else None
    )
    possible_impact_line = (
        "<b>اثر احتمالی (سناریو، نه واقعیت یا سیگنال):</b> "
        + _escape(analysis.possible_impact_fa[:700])
        if analysis.possible_impact_fa is not None
        else None
    )
    caveat_line = (
        "<i>" + _escape(analysis.deep_caveat_fa[:300]) + "</i>"
        if analysis.deep_caveat_fa is not None
        else None
    )

    safe_link = link[:2048]
    if _is_http_url(safe_link):
        link_line = (
            f'<a href="{_escape(safe_link)}">مشاهدهٔ خبر</a>'
        )
    else:
        link_line = _escape(safe_link)

    lines = [
        f"<b>{safe_title}</b>",
        f"<b>بازار:</b> {safe_market}",
        f"<b>منبع:</b> {safe_source} | <b>زمان انتشار:</b> {safe_time}",
        f"<b>خلاصهٔ ماشینیِ تأییدنشده:</b> {safe_summary}",
        f"<b>دارایی‌ها:</b> {safe_assets}",
        f"<b>اثر اولیه:</b> {impact_emoji} {safe_impact}",
        f"<b>احساس ذکرشده:</b> {safe_sentiment}",
        f"<b>مبنای ارزیابی:</b> {safe_reasoning}",
    ]
    lines.extend(
        line
        for line in (confidence_line, possible_impact_line, caveat_line)
        if line is not None
    )
    lines.extend(
        (
            link_line,
            "<i>خبر و ترجمه مستقلاً راستی‌آزمایی نشده‌اند؛ تحلیل احتمالی است و توصیهٔ سرمایه‌گذاری نیست.</i>",
        )
    )
    return "\n".join(lines)


COMPACT_SENTIMENT = {
    "positive": "مثبت برای دارایی‌های ریسکی",
    "negative": "منفی برای دارایی‌های ریسکی",
    "neutral": "خنثی یا نامشخص",
}
DIRECTION_LABELS = {
    "up": "▲ صعودی",
    "down": "▼ نزولی",
    "mixed": "↔ متناقض",
    "unclear": " نامشخص",
}
LRM = "\u200e"


def _format_compact_message(
    *,
    source_name: str,
    published_at: str | None,
    analysis: NewsAnalysis,
    link: str,
) -> str:
    impact_emoji, impact_label = IMPACT_LABELS[analysis.impact]
    lines = [
        f"{impact_emoji} <b>{_escape((analysis.title_fa or '')[:200])}</b>",
        "",
        _escape(analysis.summary_fa[:1200]),
        "",
        f"📈 <b>اثر روی چارت</b> (اهمیت: {_escape(impact_label)})",
    ]
    lines.extend(
        f"• {LRM}{_escape(asset)}{LRM} {DIRECTION_LABELS[direction]}"
        for asset, direction in analysis.directions
    )
    lines.append(_escape(analysis.reasoning_fa[:300]))
    sentiment = COMPACT_SENTIMENT[analysis.sentiment]
    confidence = (
        f" (اطمینان تقریبی مدل: {analysis.confidence:.0%})"
        if analysis.confidence is not None
        else ""
    )
    lines.extend(("", f"🧭 <b>سنتیمنت:</b> {sentiment}{confidence}"))
    if analysis.possible_impact_fa is not None:
        lines.append(
            "🔎 <b>سناریوی احتمالی:</b> " + _escape(analysis.possible_impact_fa[:700])
        )
    source = _escape(source_name[:120])
    when = _format_clock(published_at)
    safe_link = link[:2048]
    if _is_http_url(safe_link):
        source_line = f'🔗 <a href="{_escape(safe_link)}">{source}</a>'
    else:
        source_line = f"🔗 {source}"
    lines.append(f"{source_line} · {LRM}{when}{LRM}")
    lines.append("<i>تحلیل ماشینی و تأییدنشده است؛ توصیهٔ معاملاتی نیست.</i>")
    return "\n".join(lines)


def _format_clock(value: str | None) -> str:
    if not value:
        return ""
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return ""
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).strftime("%H:%M UTC")


def _escape(value: str) -> str:
    return html.escape(value, quote=True)


def _format_time(value: str | None) -> str:
    if not value:
        return "نامشخص"
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return "نامشخص"
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _is_http_url(value: str) -> bool:
    try:
        parsed = urlsplit(value)
    except ValueError:
        return False
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)
