from __future__ import annotations

import re
from dataclasses import replace

from bot.fetchers.base import FeedEntry, MarketType


def _ci(*patterns: str) -> tuple[re.Pattern[str], ...]:
    """Case-insensitive patterns (generic words and phrases)."""
    return tuple(re.compile(p, re.IGNORECASE) for p in patterns)


def _cs(*patterns: str) -> tuple[re.Pattern[str], ...]:
    """Case-sensitive patterns (currency codes, tickers, proper names)."""
    return tuple(re.compile(p) for p in patterns)


_CURRENCY = r"(?:USD|EUR|GBP|JPY|CHF|CAD|AUD)"

_FOREX_CI = _ci(
    r"\bforex\b",
    r"\bforeign exchange\b",
    r"\bcurrencies?\b",
    r"\bfx\s+(?:market|trading|rates?)\b",
    r"\b(?:US\s+)?dollar(?:\s+index)?\b",
    r"\beuro\b",
    r"\b(?:British\s+)?pound(?:\s+sterling)?\b",
    r"\bsterling\b",
    r"\byen\b",
    r"\bswiss\s+franc\b",
    r"\bgold\b",
    r"\bbullion\b",
    r"\b(?:crude(?:\s+oil)?|brent|oil\s+prices?|oil\s+(?:futures|inventories|stockpiles|output|supply|demand))\b",
    r"\bOPEC\+?\b",
)
_FOREX_CS = _cs(
    rf"\b{_CURRENCY}\b",
    rf"\b{_CURRENCY}\s*[/\-]\s*{_CURRENCY}\b",
    rf"\b{_CURRENCY}{_CURRENCY}\b",
    r"\bDXY\b",
    r"\bXAU(?:\s*/\s*USD|USD)?\b",
    r"\bWTI\b",
)

_MACRO_CI = _ci(
    r"\bcentral\s+banks?\b",
    r"\bfederal\s+reserve\b",
    r"\bFOMC\b",
    r"\bECB\b",
    r"\bBank\s+of\s+England\b",
    r"\bBank\s+of\s+Japan\b",
    r"\bRBA\b|\bReserve\s+Bank\s+of\s+Australia\b",
    r"\bBank\s+of\s+Canada\b",
    r"\bSNB\b|\bSwiss\s+National\s+Bank\b",
    r"\bPBOC\b|\bPeople'?s\s+Bank\s+of\s+China\b",
    r"\binterest\s+rates?\b",
    r"\brate\s+(?:cut|hike|decision|increase|reduction)s?\b",
    r"\bmonetary\s+policy\b",
    r"\binflation\b|\bCPI\b|\bPCE\b|\bPPI\b",
    r"\bGDP\b",
    r"\bnon[-\s]?farm\s+payrolls?\b|\bNFP\b|\bpayrolls?\b",
    r"\b(?:unemployment|jobless\s+claims|jobs?\s+report)\b",
    r"\b(?:retail\s+sales|PMI|ISM|wages?|consumer\s+confidence)\b",
    r"\b(?:economic\s+data|economic\s+growth|industrial\s+production)\b",
    r"\b(?:durable\s+goods|housing\s+starts|trade\s+balance)\b",
    r"\b(?:treasury|bond)\s+yields?\b",
    r"\bTreasur(?:y|ies)\b",
    r"\btariffs?\b",
    r"\btrade\s+(?:war|deal|talks|deficit)\b",
    r"\bsanctions?\b",
    r"\bgovernment\s+shutdown\b|\bdebt\s+ceiling\b",
)
_MACRO_CS = _cs(
    r"\b(?:the\s+)?Fed\b",
    r"\bBoC\b",
)

_STOCK_CI = _ci(
    r"\bS\s*&?\s*P\s*500\b",
    r"\bNasdaq(?:\s+100|\s+composite)?\b",
    r"\bDow\s+Jones\b|\bthe\s+Dow\b",
    r"\bWall\s+Street\b",
    r"\bstock\s+market\b",
    r"\bRussell\s+2000\b",
    r"\bVIX\b",
    r"\bartificial\s+intelligence\b",
    r"\bAI\s+(?:stocks?|chips?|trade|bubble|boom|spending|capex|data\s*cent(?:er|re)s?)\b",
    r"\bsemiconductors?\b",
    r"\bETFs?\b",
    r"\bhedge\s+funds?\b",
    r"\bfund\s+flows?\b",
    r"\b(?:investment\s+)?portfolios?\b",
    r"\b13F\b",
)
_STOCK_CS = _cs(
    r"\bAI\b",
    r"\b(?:Apple|Nvidia|NVIDIA|Microsoft|Tesla|Amazon|Alphabet|Google|Meta|Broadcom)\b",
    r"\b(?:Palantir|TSMC|Micron|Oracle|Intel|AMD|Super\s+Micro|Arm\s+Holdings|OpenAI|Anthropic)\b",
    r"\b(?:BlackRock|Vanguard|Berkshire|Bridgewater|JPMorgan|Goldman\s+Sachs)\b",
    r"\b(?:AAPL|NVDA|MSFT|TSLA|AMZN|GOOGL|GOOG|META|AVGO|PLTR|TSM|MU|ORCL|INTC|SMCI)\b",
)

# Routine items that rarely move a chart: insider trades and non-US index
# closing reports. They are dropped before any model call.
_INSIDER_TRADE = re.compile(
    r"\b(?:buys|sells|bought|sold)\s+\$[\d.,]+\s*[KMB]?\s+(?:in|of)\s+"
    r"(?:the\s+)?(?:company\s+)?(?:stock|shares)\b",
    re.IGNORECASE,
)
_CLOSE_REPORT = re.compile(r"\bat\s+close\s+of\s+trade\b", re.IGNORECASE)
_US_MARKET = re.compile(
    r"\b(?:US|U\.S\.|Wall\s+Street|Nasdaq|S\s*&\s*P|Dow\s+Jones)\b"
)


def _matches(patterns: tuple[re.Pattern[str], ...], text: str) -> bool:
    return any(pattern.search(text) for pattern in patterns)


def is_noise(text: str) -> bool:
    if _INSIDER_TRADE.search(text):
        return True
    return bool(_CLOSE_REPORT.search(text)) and not _US_MARKET.search(text)


def classify_market(text: str) -> MarketType | None:
    if is_noise(text):
        return None
    if _matches(_MACRO_CI, text) or _matches(_MACRO_CS, text):
        return "macro"
    if _matches(_FOREX_CI, text) or _matches(_FOREX_CS, text):
        return "forex"
    if _matches(_STOCK_CI, text) or _matches(_STOCK_CS, text):
        return "global_stock"
    return None


def classify_entry(entry: FeedEntry) -> FeedEntry | None:
    text = " ".join(part for part in (entry.title, entry.summary or "") if part)
    market = classify_market(text)
    if market is None:
        return None
    return replace(entry, market=market)
