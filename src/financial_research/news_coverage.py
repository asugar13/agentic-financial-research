"""Date windows and saved counts for the company and market news scans."""

import json
from datetime import date, timedelta
from math import ceil
from typing import Any

from financial_research.models import Model


class SearchWindow(Model):
    """Counts from one live Exa request, retained when its scan is cached."""

    start_date: date
    end_date: date
    retrieved_pages: int
    generated_events: int
    retained_events: int
    discarded_events: int
    cost_usd: float | None = None


def search_windows(start: date, end: date) -> list[tuple[date, date]]:
    """Cover the inclusive period without gaps or overlap, using at most four requests.

    A week stays one request; a month is split into roughly weekly windows.
    Longer lookbacks use wider windows to keep the request cost bounded.
    """
    if start > end:
        raise ValueError("The news period must start on or before its end.")
    count = min(4, max(1, ceil((end - start).days / 7)))
    width = ceil(((end - start).days + 1) / count)
    windows = []
    while start <= end:
        window_end = min(start + timedelta(days=width - 1), end)
        windows.append((start, window_end))
        start = window_end + timedelta(days=1)
    return windows


def extraction_instructions(start: date, end: date, *, market: bool = False) -> str:
    instructions = (
        f"Extract distinct material developments first made public from {start} through {end}, inclusive. "
        "Cover the whole window rather than selecting a fixed number of highlights. "
        "Use the date the development first became public, not a later article's publication date. "
        "Omit older developments merely recapped in this window and items whose date cannot be established. "
        "Keep separate developments as separate events and combine repeated coverage of the same development. "
        "Ground each headline and date in the cited page content; do not invent facts or fill gaps with guesses. "
        "Describe potential relevance without asserting that the news caused a price move."
    )
    if market:
        instructions += " Include market-wide developments only; exclude single-company news."
    return instructions


def window_counts(response: Any, start: date, end: date, retained: int) -> SearchWindow:
    """Separate pages retrieved by Exa from event rows retained after Python validation."""
    content = response.output.content
    if isinstance(content, str):
        content = json.loads(content)
    rows = content.get("events", []) if isinstance(content, dict) else []
    cost = getattr(response, "cost_dollars", None)
    total = cost.get("total") if isinstance(cost, dict) else getattr(cost, "total", None)
    return SearchWindow(
        start_date=start, end_date=end, retrieved_pages=len(response.results), generated_events=len(rows),
        retained_events=retained, discarded_events=len(rows) - retained, cost_usd=total,
    )
