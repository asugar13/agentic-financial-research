"""Scan market-wide news once for every visitor: central banks, economic data, trade policy, geopolitics."""

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Literal

from pydantic import ValidationError

from financial_research.models import Model
from financial_research.news import exa_api_key
from financial_research.news_coverage import SearchWindow, extraction_instructions, search_windows, window_counts
from financial_research.radar import (
    ExaText, BENCHMARK, Citation, Confidence, MissingExaKey, PricePoint, PriceReaction, ScanCache,
    _fresh, _get, _now, _optional_date, _prices, group_grounding, price_reaction,
)

MarketCategory = Literal["monetary_policy", "economic_data", "trade_policy", "geopolitics", "markets", "other"]
# Market news is the same for everyone, so each windowed scan is shared for 12 hours.
MARKET_TTL = timedelta(hours=12)
# Renamed when the scan moved to weekly windows, so single-search results cached before are not reused.
CACHE_NAME = "MARKET-W"
QUERY = ("Market-moving news for US and global stock markets: central bank and interest rate decisions, "
         "inflation and jobs data, tariffs and trade policy, geopolitical events, major market sell-offs and rallies")

# Exa structured output: at most 10 properties in total and 2 levels of nesting.
MARKET_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "events": {
            "type": "array",
            "description": "Distinct market-wide events in the date range, newest first. Exclude single-company news.",
            "items": {
                "type": "object",
                "properties": {
                    "reported_date": {"type": "string", "description": "Date the news became public, YYYY-MM-DD."},
                    "category": {"type": "string", "enum": list(MarketCategory.__args__)},
                    "headline": {"type": "string", "description": "One factual sentence."},
                    "why_it_matters": {"type": "string", "description": "One sentence on its potential broad market relevance."},
                },
                "required": ["reported_date", "category", "headline", "why_it_matters"],
            },
        }
    },
    "required": ["events"],
}


class MarketError(RuntimeError):
    """Exa could not scan market news and no earlier scan exists."""


class MarketEvent(Model):
    reported_date: date
    category: MarketCategory
    headline: ExaText
    why_it_matters: ExaText
    sources: list[Citation] = []
    confidence: Confidence | None = None
    # The S&P 500 (SPY) from the close before the news to the first close after it.
    market_move: PriceReaction | None = None


class MarketScan(Model):
    start_date: date
    end_date: date
    events: list[MarketEvent]
    benchmark: list[PricePoint] = []
    scanned_at: datetime
    stale: bool = False
    coverage: list[SearchWindow] = []


def parse_market_events(output: Any, *, start: date, end: date) -> list[MarketEvent]:
    content = _get(output, "content")
    if isinstance(content, str):
        content = json.loads(content)
    rows = content.get("events", []) if isinstance(content, dict) else []
    grounding = group_grounding(output, r"events\[(\d+)\]\.\w+")
    events: dict[tuple[date, str], MarketEvent] = {}
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        reported = _optional_date(row.get("reported_date"))
        headline = row.get("headline")
        if reported is None or not start <= reported <= end or not isinstance(headline, str) or not headline.strip():
            continue
        category = row.get("category") if row.get("category") in MarketCategory.__args__ else "other"
        sources, confidence = grounding.get(str(index), ([], None))
        try:
            event = MarketEvent(
                reported_date=reported, category=category, headline=headline.strip(),
                why_it_matters=str(row.get("why_it_matters") or "").strip(), sources=sources, confidence=confidence,
            )
        except ValidationError:
            continue
        # Collapse exact repeats without conflating different developments that share a source.
        identity = (reported, " ".join(event.headline.casefold().split()).rstrip(".!?"))
        if previous := events.get(identity):
            sources = {source.url: source for source in [*previous.sources, *event.sources]}
            levels = [level for level in (previous.confidence, event.confidence) if level is not None]
            event = previous.model_copy(update={
                "sources": list(sources.values()),
                "confidence": min(levels, key=("low", "medium", "high").index) if levels else None,
            })
        events[identity] = event
    return sorted(events.values(), key=lambda event: event.reported_date, reverse=True)


def scan_market(*, days: int = 30, today: date | None = None, cache: ScanCache | None = None) -> MarketScan:
    """One shared scan of market-wide news, reused for 12 hours and falling back to the last good one."""
    cached = cache.read("market", CACHE_NAME, days, MarketScan) if cache else None
    if cached and _fresh(cached.scanned_at, MARKET_TTL):
        return cached
    api_key = exa_api_key()
    if not api_key:
        raise MissingExaKey("Set EXA_API_KEY on the server before scanning market news.")
    end = today or date.today()
    start = end - timedelta(days=days)
    try:
        from exa_py import Exa

        def search(window: tuple[date, date]) -> tuple[list[MarketEvent], SearchWindow]:
            first, last = window
            response = Exa(api_key=api_key, timeout=60).search(
                QUERY, type="auto", category="news", num_results=10, output_schema=MARKET_SCHEMA,
                objective="Build a cited timeline of broad equity-market developments. Prioritize original economic "
                          "releases, central-bank announcements, and contemporaneous reporting that establish facts and dates.",
                contents={"highlights": True}, system_prompt=extraction_instructions(first, last, market=True),
                start_published_date=datetime.combine(first, time.min, timezone.utc).isoformat(),
                end_published_date=datetime.combine(last + timedelta(days=1), time.min, timezone.utc).isoformat(),
            )
            kept = parse_market_events(response.output, start=first, end=last)
            return kept, window_counts(response, first, last, len(kept))

        # The same four-request cap applies to a 30-day or 90-day scan. The windows are
        # independent, so they're searched at the same time; any failure fails the scan.
        windows = search_windows(start, end)
        with ThreadPoolExecutor(max_workers=len(windows)) as pool:
            results = list(pool.map(search, windows))
        events = sorted((event for kept, _ in results for event in kept), key=lambda event: event.reported_date, reverse=True)
        coverage = [counts for _, counts in results]
    except Exception as exc:
        # SDK errors can include response bodies; log them and show a safe message.
        logging.getLogger(__name__).exception("Exa market news scan failed")
        if cached:
            return cached.model_copy(update={"stale": True})
        raise MarketError("Exa could not scan market news right now; try again shortly.") from exc

    # Ten extra days give the first event a previous close; the chart only shows the window.
    history = _prices(BENCHMARK, start - timedelta(days=10), end)
    if history:
        events = [event.model_copy(update={"market_move": price_reaction(event.reported_date, history.prices, None)})
                  for event in events]
    scan = MarketScan(
        start_date=start, end_date=end, events=events, coverage=coverage, scanned_at=_now(),
        benchmark=[PricePoint(date=day, close=round(close, 4)) for day, close in sorted(history.prices.items())
                   if day >= start] if history else [],
    )
    if cache and history:
        cache.write("market", CACHE_NAME, days, scan)
    return scan
