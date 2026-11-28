"""Check the shared market news scan without paid Exa or live Yahoo requests."""

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

exa_py = pytest.importorskip("exa_py")

from financial_research import market, radar
from financial_research.prices import _DailyResponse

TODAY = date(2026, 11, 27)
ROWS = [
    {"reported_date": "2026-11-10", "category": "economic_data", "headline": "CPI rose 0.4%.", "why_it_matters": "Rates."},
    {"reported_date": "2026-11-25", "category": "tariff", "headline": "New tariffs proposed.", "why_it_matters": "Trade."},
    {"reported_date": "2026-09-01", "category": "markets", "headline": "Too old.", "why_it_matters": ""},
    {"reported_date": "2026-11-12", "category": "geopolitics", "headline": "", "why_it_matters": "No headline."},
]


@pytest.fixture
def services(monkeypatch):
    monkeypatch.setenv("EXA_API_KEY", "test-only-exa-key")
    now = {"value": datetime(2026, 11, 27, 9, 0, tzinfo=timezone.utc)}
    monkeypatch.setattr(radar, "_now", lambda: now["value"])
    monkeypatch.setattr(market, "_now", lambda: now["value"])
    state = {"searches": [], "fail": False, "clock": now}

    class Client:
        def __init__(self, *, api_key, timeout):
            assert api_key == "test-only-exa-key"

        def search(self, query, **options):
            state["searches"].append((query, options))
            if state["fail"]:
                raise ValueError("HTTP 500 with a private response body")
            grounding = [SimpleNamespace(field="events[0].headline", confidence="high",
                                         citations=[SimpleNamespace(title="CPI", url="https://news.example.com/cpi")])]
            return SimpleNamespace(output=SimpleNamespace(content={"events": ROWS}, grounding=grounding),
                                   results=[SimpleNamespace(url="https://news.example.com/cpi")],
                                   cost_dollars=SimpleNamespace(total=0.022))

    def fetch(request, symbol):
        assert symbol == "SPY"
        days = [request.start_date + timedelta(days=offset) for offset in range((request.end_date - request.start_date).days + 1)]
        return _DailyResponse(prices={day: 500.0 + index for index, day in enumerate(days)})

    monkeypatch.setattr(exa_py, "Exa", Client)
    monkeypatch.setattr(radar, "_fetch", fetch)
    return state


def test_market_schema_stays_within_exa_structured_output_limits():
    def count(schema, depth=0):
        properties = schema.get("properties", {})
        nested = [count(child.get("items", child), depth + 1) for child in properties.values()]
        return len(properties) + sum(total for total, _ in nested), max([depth, *(level for _, level in nested)])

    total, depth = count(market.MARKET_SCHEMA)
    assert total <= 10 and depth <= 2


def test_repeated_market_headlines_keep_all_sources_and_remain_one_event():
    rows = [ROWS[0], {**ROWS[0], "headline": "CPI rose 0.4%!"}]
    grounding = [
        SimpleNamespace(field=f"events[{index}].headline", confidence=level,
                        citations=[SimpleNamespace(title="CPI", url=url)])
        for index, level, url in [(0, "high", "https://news.example/cpi"), (1, "low", "https://official.example/cpi")]
    ]
    events = market.parse_market_events(SimpleNamespace(content={"events": rows}, grounding=grounding),
                                       start=TODAY - timedelta(days=30), end=TODAY)
    assert len(events) == 1 and len(events[0].sources) == 2 and events[0].confidence == "low"


def test_deduplication_preserves_punctuation_that_changes_a_number():
    rows = [ROWS[0], {**ROWS[0], "headline": "CPI rose 0-4%."}, {**ROWS[0], "headline": "   "}]
    events = market.parse_market_events(SimpleNamespace(content={"events": rows}, grounding=[]),
                                       start=TODAY - timedelta(days=30), end=TODAY)
    assert [event.headline for event in events] == ["CPI rose 0.4%.", "CPI rose 0-4%."]


def test_one_market_scan_keeps_valid_events_with_the_sp500_move(services):
    scan = market.scan_market(days=30, today=TODAY)
    query, options = services["searches"][0]
    assert query == market.QUERY and options["category"] == "news" and options["num_results"] == 25
    assert options["start_published_date"].startswith("2026-10-28")
    assert len(services["searches"]) == 4 and options["end_published_date"].startswith("2026-11-05")
    assert options["contents"] == {"highlights": True} and "exclude single-company news" in options["system_prompt"]
    assert "broad equity-market developments" in options["objective"]
    assert len(scan.coverage) == 4 and sum(window.generated_events for window in scan.coverage) == 16
    assert sum(window.retained_events for window in scan.coverage) == 2
    assert sum(window.discarded_events for window in scan.coverage) == 14
    assert sum(window.cost_usd for window in scan.coverage) == pytest.approx(0.088)
    assert [event.headline for event in scan.events] == ["New tariffs proposed.", "CPI rose 0.4%."]
    tariffs, cpi = scan.events
    assert tariffs.category == "other" and cpi.sources[0].url == "https://news.example.com/cpi"
    assert cpi.market_move.from_date == date(2026, 11, 9) and cpi.market_move.to_date == date(2026, 11, 11)
    # The benchmark line only covers the chart's window, though older closes feed the first event's move.
    assert scan.benchmark[0].date == date(2026, 10, 28) and scan.benchmark[-1].date == TODAY


def test_the_market_scan_is_shared_and_falls_back_when_exa_fails(services, tmp_path):
    cache = radar.ScanCache(tmp_path)
    first = market.scan_market(days=30, today=TODAY, cache=cache)
    services["clock"]["value"] += timedelta(hours=11)
    assert market.scan_market(days=30, today=TODAY, cache=cache) == first
    assert len(services["searches"]) == 4
    services["clock"]["value"] += timedelta(hours=2)
    services["fail"] = True
    fallback = market.scan_market(days=30, today=TODAY, cache=cache)
    assert fallback.stale and fallback.events == first.events
    with pytest.raises(market.MarketError) as error:
        market.scan_market(days=7, today=TODAY, cache=cache)
    assert "500" not in str(error.value)


def test_a_failed_window_falls_back_to_the_complete_previous_market_scan(services, tmp_path, monkeypatch):
    cache = radar.ScanCache(tmp_path)
    first = market.scan_market(days=30, today=TODAY, cache=cache)
    services["clock"]["value"] += timedelta(hours=13)
    search = exa_py.Exa.search
    calls = []

    def fail_second_window(self, query, **options):
        calls.append(options)
        if len(calls) == 2:
            raise TimeoutError("Private provider response")
        return search(self, query, **options)

    monkeypatch.setattr(exa_py.Exa, "search", fail_second_window)
    fallback = market.scan_market(days=30, today=TODAY, cache=cache)
    assert fallback.stale and fallback.events == first.events and fallback.coverage == first.coverage
    assert cache.read("market", market.CACHE_NAME, 30, market.MarketScan) == first
