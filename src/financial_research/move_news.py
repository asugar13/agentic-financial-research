"""One cited brief per significant price move: what the news said happened in that window."""

import hashlib
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal

from pydantic import Field, ValidationError, field_validator, model_validator

from financial_research.explain import Finding
from financial_research.models import Model
from financial_research.news import exa_api_key
from financial_research.radar import (
    ExaText, MAX_WORKERS, Citation, Confidence, MissingExaKey, ScanCache, SearchSettings, _fresh, _get, _now, _optional_date,
    group_grounding,
)

NEWS_TTL = timedelta(hours=12)
# A request investigates at most this many moves; the page sends the largest ones first.
MAX_MOVES = 30
MAX_ITEMS = 4
CACHE_KIND = "move-briefs"
NEWS_SCHEMA = {
    "type": "object", "properties": {
        "summary": {"type": "string", "description": (
            "At most two sentences on what the cited news says happened in this window. Do not claim it caused "
            "the price move. An empty string if no relevant news is supported.")},
        "events": {
            "type": "array",
            "description": "Up to four distinct, cited news items behind the summary, most relevant first; empty if none.",
            "items": {"type": "object", "properties": {
                "reported_date": {"type": "string", "description": "Date the development was reported, YYYY-MM-DD."},
                "headline": {"type": "string", "description": "One factual headline supported by a cited page."},
                "relevance": {"type": "string", "description": "Why this news may matter for the move, without assuming causation."},
            }, "required": ["reported_date", "headline", "relevance"]},
        },
    }, "required": ["summary", "events"],
}


class MoveNewsError(RuntimeError):
    pass


class MoveTarget(Model):
    """One flagged move: a stock (or the portfolio, with no ticker) between two consecutive closes."""

    ticker: str | None = None
    name: str | None = Field(default=None, max_length=120)
    from_date: date
    move_date: date

    @field_validator("ticker")
    @classmethod
    def valid_ticker(cls, ticker: str | None) -> str | None:
        if ticker is None:
            return None
        ticker = ticker.strip().upper()
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9.-]{0,11}", ticker):
            raise ValueError("Enter a valid stock ticker.")
        return ticker

    @model_validator(mode="after")
    def valid_dates(self) -> "MoveTarget":
        if self.move_date > date.today() or self.from_date < date.today() - timedelta(days=400):
            raise ValueError("Choose a past price interval within the last year.")
        if not timedelta(0) < self.move_date - self.from_date <= timedelta(days=90):
            raise ValueError("The previous close must precede the move by at most 90 days.")
        return self


class MoveNewsItem(Model):
    reported_date: date
    headline: ExaText
    relevance: ExaText
    sources: list[Citation]
    confidence: Confidence | None = None


class MoveNews(Model):
    ticker: str | None
    from_date: date
    move_date: date
    searched_from: date
    searched_to: date
    summary: Finding | None = None
    events: list[MoveNewsItem]
    searched_at: datetime
    stale: bool = False


class MoveBrief(Model):
    ticker: str | None
    from_date: date
    move_date: date
    # found: cited news came back; none: the search worked but found nothing relevant; failed: no answer at all.
    status: Literal["found", "none", "failed"]
    news: MoveNews | None = None
    error: str | None = None


class MoveBriefs(Model):
    briefs: list[MoveBrief]


def _long_date(day: date) -> str:
    return f"{day:%B} {day.day}, {day.year}"


def find_move_news(target: MoveTarget, *, settings: SearchSettings, cache: ScanCache | None = None,
                   api_key: str | None = None) -> MoveNews:
    ticker, first, moved = target.ticker, target.from_date, target.move_date
    # News after the close can explain the session, so the window runs to the following day.
    end = min(date.today(), moved + timedelta(days=1))
    fingerprint = json.dumps([ticker, target.name, first.isoformat(), moved.isoformat(), settings.model_dump(mode="json")],
                             sort_keys=True)
    variant = hashlib.sha256(fingerprint.encode()).hexdigest()[:12]
    label = ticker or "MARKET"
    cached = cache.read(CACHE_KIND, label, 0, MoveNews, variant) if cache else None
    if cached and _fresh(cached.searched_at, NEWS_TTL):
        return cached
    key = api_key or exa_api_key()
    if not key:
        raise MissingExaKey("Set EXA_API_KEY before researching price moves.")
    if ticker:
        subject = f"{target.name} ({ticker})" if target.name else ticker
        query = f"What happened to {subject} stock on {_long_date(moved)}: company news and announcements"
    else:
        subject = "the US stock market"
        query = f"What moved the US stock market on {_long_date(moved)}: market news and economic data"
    if settings.focus:
        query += f". Focus on: {settings.focus}"
    domains = {name: value for name, value in (("include_domains", settings.include_domains),
                                              ("exclude_domains", settings.exclude_domains)) if value}
    try:
        from exa_py import Exa

        response = Exa(api_key=key, timeout=60).search(
            query, type="auto", category="news", num_results=settings.num_results,
            objective=f"Explain an observed price move in {subject} between the {_long_date(first)} and "
                      f"{_long_date(moved)} closes. Find contemporaneous news and original announcements with "
                      "verifiable facts and dates. Prefer specific sources over generic commentary.",
            contents={"highlights": True}, output_schema=NEWS_SCHEMA,
            system_prompt="Only include developments supported by cited page content. Return an empty summary and "
                          "events array when there is no relevant supported news. Do not invent an explanation for a "
                          "price move; temporal proximity does not establish causation. Keep distinct developments separate.",
            start_published_date=datetime.combine(first, time.min, timezone.utc).isoformat(),
            end_published_date=datetime.combine(end + timedelta(days=1), time.min, timezone.utc).isoformat(), **domains,
        )
        content = _get(response.output, "content")
        content = json.loads(content) if isinstance(content, str) else content
        if not isinstance(content, dict) or not isinstance(content.get("events"), list):
            raise ValueError("No structured news result.")
        grounding = group_grounding(response.output, r"(summary|events\[\d+\])(?:\.\w+)?")
        events, seen = [], set()
        for index, row in enumerate(content["events"]):
            if not isinstance(row, dict):
                continue
            reported = _optional_date(row.get("reported_date"))
            sources, confidence = grounding.get(f"events[{index}]", ([], None))
            headline = row.get("headline")
            if reported is None or not first <= reported <= end or not sources or not isinstance(headline, str) or not headline.strip():
                continue
            identity = (reported, headline.strip().casefold())
            if identity in seen:
                continue
            try:
                events.append(MoveNewsItem(reported_date=reported, headline=headline.strip(),
                                           relevance=str(row.get("relevance") or "").strip(),
                                           sources=sources, confidence=confidence))
                seen.add(identity)
            except ValidationError:
                continue
            if len(events) == MAX_ITEMS:
                break
        # A summary only stands when cited news backs it.
        text = str(content.get("summary") or "").strip()
        summary_sources, summary_confidence = grounding.get("summary", ([], None))
        summary = Finding(text=text, sources=summary_sources, confidence=summary_confidence) if text and events else None
        if summary is not None and not summary.text:
            summary = None  # it was nothing but leaked markup
    except Exception as exc:
        logging.getLogger(__name__).exception("Move news search failed for %s on %s", label, moved)
        if cached:
            return cached.model_copy(update={"stale": True})
        raise MoveNewsError("The news search failed. You can try again.") from exc
    result = MoveNews(ticker=ticker, from_date=first, move_date=moved, searched_from=first, searched_to=end,
                      summary=summary, events=events, searched_at=_now())
    if cache:
        cache.write(CACHE_KIND, label, 0, result, variant)
    return result


def find_move_briefs(targets: list[MoveTarget], *, settings: SearchSettings,
                     cache: ScanCache | None = None) -> MoveBriefs:
    """Investigate each move once; one failed search never hides the others."""
    key = exa_api_key()
    if not key:
        raise MissingExaKey("Set EXA_API_KEY before researching price moves.")
    unique = list({(t.ticker, t.from_date, t.move_date): t for t in targets[:MAX_MOVES]}.values())

    def investigate(target: MoveTarget) -> MoveBrief:
        identity = {"ticker": target.ticker, "from_date": target.from_date, "move_date": target.move_date}
        try:
            news = find_move_news(target, settings=settings, cache=cache, api_key=key)
        except MoveNewsError as exc:
            return MoveBrief(**identity, status="failed", error=str(exc))
        return MoveBrief(**identity, status="found" if news.events else "none", news=news)

    if not unique:
        return MoveBriefs(briefs=[])
    with ThreadPoolExecutor(max_workers=min(MAX_WORKERS, len(unique))) as pool:
        return MoveBriefs(briefs=list(pool.map(investigate, unique)))
