"""Check date coverage and provider counts without making paid search requests."""

import json
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from financial_research.news_coverage import search_windows, window_counts


@pytest.mark.parametrize("days,requests", [(0, 1), (1, 1), (7, 1), (8, 2), (30, 4), (90, 4)])
def test_windows_cover_every_day_once_and_bound_the_cost(days, requests):
    start = date(2026, 10, 1)
    end = start + timedelta(days=days)
    windows = search_windows(start, end)
    covered = [first + timedelta(days=offset) for first, last in windows
               for offset in range((last - first).days + 1)]
    assert len(windows) == requests
    assert covered == [start + timedelta(days=offset) for offset in range(days + 1)]


def test_reversed_dates_fail_before_any_search():
    with pytest.raises(ValueError):
        search_windows(date(2026, 11, 2), date(2026, 11, 1))


def test_counts_distinguish_pages_and_generated_rows_from_retained_events():
    response = SimpleNamespace(
        results=[SimpleNamespace(url="https://news.example/item")] * 10,
        output=SimpleNamespace(content=json.dumps({"events": [{}, {}, {}]})),
        cost_dollars={"total": 0.007},
    )
    counts = window_counts(response, date(2026, 11, 1), date(2026, 11, 7), retained=2)
    assert (counts.retrieved_pages, counts.generated_events, counts.retained_events, counts.discarded_events) == (10, 3, 2, 1)
    assert counts.cost_usd == 0.007
    response.cost_dollars = None
    assert window_counts(response, counts.start_date, counts.end_date, retained=2).cost_usd is None
