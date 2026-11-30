"""Upcoming events for the holdings and the market, researched by the Exa Agent API.

The Agent API, not /search: building a calendar means finding each event and then checking its date against an
official source (the company's investor-relations site, the Federal Reserve, the Bureau of Labor Statistics).
Each company's calendar (and the market's) is cached on its own and shared by everyone who holds it, so cost
grows with tickers, not users. One run researches every holding that isn't cached yet, passed in as input rows,
and a second run, at the same time, researches the market calendar.
In testing, low effort was cheaper ($0.025 a run) but kept missing events; medium effort (about $0.10 and 30-50
seconds a run) found the dividends and shareholder meetings low effort missed. With companies and the market in one
run, the Fed meeting was still missed; on its own, the market run found every Fed and economic release date.
"""

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from typing import Any, Literal

from pydantic import ValidationError

from financial_research.models import Model
from financial_research.news import exa_api_key
from financial_research.radar import (
    Citation, Confidence, ExaText, MissingExaKey, ScanCache, _fresh, _get, _now, _optional_date, group_grounding,
)

MARKET = "MARKET"
CACHE_KIND = "upcoming"
UpcomingCategory = Literal["earnings", "product", "regulatory", "corporate", "macro", "other"]
# A calendar barely changes within a day, so each company's calendar is shared for 24 hours.
UPCOMING_TTL = timedelta(hours=24)
HORIZON_DAYS = 120
EFFORT = "medium"
PER_ROW = 4
# The run usually finishes in under a minute; past this, stop waiting and cancel it.
TIMEOUT_MS = 150_000

EVENT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "ticker": {"type": "string", "description": f"Ticker from the input row, or {MARKET} for market-wide events."},
        "event_date": {"type": "string", "description": "YYYY-MM-DD. For an expected date, the best-supported single day."},
        "date_status": {"type": "string", "enum": ["confirmed", "expected"]},
        "category": {"type": "string", "enum": list(UpcomingCategory.__args__)},
        "event": {"type": "string", "description": "One factual sentence."},
        "why_it_matters": {"type": "string", "description": "One sentence on why investors watch it."},
    },
    "required": ["ticker", "event_date", "date_status", "category", "event", "why_it_matters"],
}


class UpcomingError(RuntimeError):
    """The Agent run failed and no earlier calendar exists for these holdings."""


class Holding(Model):
    ticker: str
    name: str | None = None


class UpcomingEvent(Model):
    ticker: str
    event_date: date
    date_status: Literal["confirmed", "expected"]
    category: UpcomingCategory
    event: ExaText
    why_it_matters: ExaText = ""
    sources: list[Citation] = []
    confidence: Confidence | None = None


class Calendar(Model):
    """One company's (or the market's) upcoming events: the unit that is cached and shared."""

    ticker: str
    name: str | None = None
    events: list[UpcomingEvent]
    scanned_at: datetime


class UpcomingScan(Model):
    start_date: date
    end_date: date
    tickers: list[str]
    # Saved with each calendar, so a reopened page can name companies before prices load.
    names: dict[str, str] = {}
    events: list[UpcomingEvent]
    # The oldest calendar shown, so the page never overstates freshness.
    scanned_at: datetime
    # What this request spent; None when every calendar came from the cache.
    cost_dollars: float | None = None
    stale: bool = False


def _schema(rows: int) -> dict[str, Any]:
    return {"type": "object", "required": ["events"], "properties": {
        "events": {"type": "array", "maxItems": PER_ROW * rows, "items": EVENT_SCHEMA}}}


def _month(day: date) -> str:
    return f"{day:%B} {day.year}"


def _request(rows: list[dict[str, str]], start: date, end: date) -> dict[str, Any]:
    next_month = (start.replace(day=1) + timedelta(days=32)).replace(day=1)
    return {
        # In testing, a looser request gave each company only its earnings date, and "next" made the Agent skip the
        # current month, so the mix per row and the months are spelled out.
        "query": (
            f"Today is {start}. For each company row in the input, list up to {PER_ROW} scheduled events from {start} "
            f"to {end}, covering different kinds of event: the next earnings release, plus any dividend record or "
            "payment dates, shareholder meetings, investor days or major conferences, product launches, regulatory "
            f"decisions or clinical trial readouts. For the {MARKET} row, if present, list {PER_ROW} US events in "
            f"{_month(start)} and {_month(next_month)}: Federal Reserve FOMC rate decisions first, then CPI releases "
            "and jobs reports. Check each date against official sources where possible."
        ),
        "system_prompt": (
            f"Only include events dated from {start} to {end}. Never invent a date. Mark a date confirmed only when an "
            "official source (the company's investor-relations site or filings, a regulator, the Federal Reserve, "
            "the Bureau of Labor Statistics) states it; otherwise mark it expected. Facts only, not investment advice."
        ),
        "input": {"data": rows},
        "output_schema": _schema(len(rows)),
        "effort": EFFORT,
    }


def parse_upcoming(output: Any, *, tickers: list[str], start: date, end: date) -> list[UpcomingEvent]:
    """Keep dated, in-window rows for the requested tickers, with each row's citations and weakest confidence."""
    content = _get(output, "structured")
    if isinstance(content, str):
        content = json.loads(content)
    rows = content.get("events", []) if isinstance(content, dict) else []
    # The Agent grounds whole rows ("structured.events[0]") or single fields; group both by row.
    grounding = group_grounding(output, r"(?:structured\.)?events\[(\d+)\](?:\.\w+)?")
    allowed = set(tickers)
    events: dict[tuple[str, date, str], UpcomingEvent] = {}
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        ticker = str(row.get("ticker") or "").strip().upper()
        when = _optional_date(row.get("event_date"))
        if ticker not in allowed or when is None or not start <= when <= end:
            continue
        sources, confidence = grounding.get(str(index), ([], None))
        try:
            event = UpcomingEvent(
                ticker=ticker, event_date=when,
                date_status=row.get("date_status") if row.get("date_status") in ("confirmed", "expected") else "expected",
                category=row.get("category") if row.get("category") in UpcomingCategory.__args__ else "other",
                event=str(row.get("event") or "").strip(), why_it_matters=str(row.get("why_it_matters") or "").strip(),
                sources=sources, confidence=confidence,
            )
        except ValidationError:
            continue
        if event.event:
            events.setdefault((ticker, when, event.event.casefold()), event)
    return sorted(events.values(), key=lambda event: (event.event_date, event.ticker == MARKET, event.ticker))


def _research(holdings: list[Holding], keys: list[str], api_key: str, start: date, end: date) -> tuple[list[UpcomingEvent], float | None]:
    """One Agent run for the given holdings (and the market, if its key is listed)."""
    from exa_py import Exa

    names = {holding.ticker: holding.name for holding in holdings}
    rows = [{"ticker": key, "name": "US economy and stock market" if key == MARKET else names.get(key) or key}
            for key in keys]
    runs = Exa(api_key=api_key, timeout=60).agent.runs
    run = runs.create(**_request(rows, start, end))
    try:
        finished = runs.poll_until_finished(run.id, poll_interval=3000, timeout_ms=TIMEOUT_MS)
    except TimeoutError:
        # Stop paying for a run nobody is waiting for.
        try:
            runs.cancel(run.id)
        except Exception:
            pass
        raise
    if finished.status != "completed" or finished.output is None:
        raise RuntimeError(f"Agent run ended as {finished.status}")
    cost = finished.cost_dollars.total if finished.cost_dollars else None
    return parse_upcoming(finished.output, tickers=keys, start=start, end=end), cost


def _assemble(holdings: list[Holding], calendars: dict[str, Calendar], start: date, *,
              cost: float | None = None, stale: bool = False) -> UpcomingScan:
    # Saved calendars can outlive some of their events; show only what is still ahead.
    end = start + timedelta(days=HORIZON_DAYS)
    events = [event for calendar in calendars.values() for event in calendar.events if start <= event.event_date <= end]
    return UpcomingScan(
        start_date=start, end_date=end, tickers=[holding.ticker for holding in holdings],
        names={key: calendar.name for key, calendar in calendars.items() if calendar.name},
        events=sorted(events, key=lambda event: (event.event_date, event.ticker == MARKET, event.ticker)),
        scanned_at=min(calendar.scanned_at for calendar in calendars.values()), cost_dollars=cost, stale=stale,
    )


def _keys(holdings: list[Holding]) -> list[str]:
    return [holding.ticker for holding in holdings] + [MARKET]


def read_cached(holdings: list[Holding], *, cache: ScanCache, today: date | None = None) -> UpcomingScan | None:
    """The saved calendar for these holdings, only if every part is fresh; never starts a paid run."""
    calendars = {key: cache.read(CACHE_KIND, key, HORIZON_DAYS, Calendar) for key in _keys(holdings)}
    if not all(calendar and _fresh(calendar.scanned_at, UPCOMING_TTL) for calendar in calendars.values()):
        return None
    return _assemble(holdings, calendars, today or date.today())


def scan_upcoming(holdings: list[Holding], *, today: date | None = None, cache: ScanCache | None = None) -> UpcomingScan:
    """Research only the calendars that aren't fresh; fall back to saved ones for any part that fails."""
    start = today or date.today()
    end = start + timedelta(days=HORIZON_DAYS)
    keys = _keys(holdings)
    saved = {key: cache.read(CACHE_KIND, key, HORIZON_DAYS, Calendar) if cache else None for key in keys}
    calendars = {key: calendar for key, calendar in saved.items() if calendar and _fresh(calendar.scanned_at, UPCOMING_TTL)}
    missing = [key for key in keys if key not in calendars]
    if not missing:
        return _assemble(holdings, calendars, start)
    api_key = exa_api_key()
    if not api_key:
        raise MissingExaKey("Set EXA_API_KEY on the server before looking for upcoming events.")
    # Companies and the market are researched in separate runs at the same time: a shared run kept missing Fed dates.
    jobs = [job for job in ([key for key in missing if key != MARKET], [MARKET] if MARKET in missing else []) if job]
    spent: list[float] = []
    stale = False
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = [(job, pool.submit(_research, holdings, job, api_key, start, end)) for job in jobs]
        for job, future in futures:
            try:
                events, cost = future.result()
            except Exception:
                # SDK errors can include response bodies; log them and show a safe message.
                logging.getLogger(__name__).exception("Exa Agent run for upcoming events failed: %s", ", ".join(job))
                older = {key: saved[key] for key in job if saved[key]}
                calendars.update(older)
                stale = stale or bool(older)
                continue
            if cost is not None:
                spent.append(cost)
            scanned = _now()
            names = {holding.ticker: holding.name for holding in holdings}
            for key in job:
                calendar = Calendar(ticker=key, name=names.get(key), scanned_at=scanned,
                                    events=[event for event in events if event.ticker == key])
                calendars[key] = calendar
                if cache:
                    cache.write(CACHE_KIND, key, HORIZON_DAYS, calendar)
    if not calendars:
        raise UpcomingError("Exa couldn't research upcoming events right now; try again shortly.")
    # A part that failed with nothing saved is left out, and the page says the calendar is incomplete.
    return _assemble(holdings, calendars, start, cost=round(sum(spent), 4) if spent else None,
                     stale=stale or len(calendars) < len(keys))
