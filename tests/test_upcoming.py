"""Check the upcoming-events calendar without paid Exa Agent runs or live Yahoo requests."""

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

exa_py = pytest.importorskip("exa_py")
from fastapi.testclient import TestClient

from financial_research import radar, upcoming, web
from financial_research.radar import ScanCache
from financial_research.upcoming import Holding

TODAY = date(2026, 11, 30)
HOLDINGS = [Holding(ticker="NVDA", name="NVIDIA Corporation"), Holding(ticker="PFE", name="Pfizer Inc.")]
ROWS = [
    {"ticker": "PFE", "event_date": "2027-02-02", "date_status": "expected", "category": "earnings",
     "event": "Pfizer reports Q4 results.", "why_it_matters": "First 2027 guidance."},
    {"ticker": "MARKET", "event_date": "2026-12-09", "date_status": "confirmed", "category": "macro",
     "event": "The FOMC announces its rate decision.", "why_it_matters": "Rates."},
    {"ticker": "NVDA", "event_date": "2026-11-20", "date_status": "confirmed", "category": "earnings",
     "event": "Already happened.", "why_it_matters": ""},
    {"ticker": "AAPL", "event_date": "2027-01-28", "date_status": "expected", "category": "earnings",
     "event": "Not a holding.", "why_it_matters": ""},
    {"ticker": "nvda", "event_date": "2026-12-23", "date_status": "maybe", "category": "dividend",
     "event": "NVIDIA pays its dividend.", "why_it_matters": "Income."},
    {"ticker": "NVDA", "event_date": "not a date", "date_status": "expected", "category": "other",
     "event": "No date.", "why_it_matters": ""},
]
GROUNDING = [
    SimpleNamespace(field="structured.events[1]", confidence="high",
                    citations=[SimpleNamespace(title="FOMC calendar", url="https://www.federalreserve.gov/fomc")]),
    SimpleNamespace(field="structured.events[0].event_date", confidence="medium",
                    citations=[SimpleNamespace(title="Earnings", url="https://calendar.example/pfe")]),
    SimpleNamespace(field="structured.events[0].event", confidence="high",
                    citations=[SimpleNamespace(title="Pfizer IR", url="https://investors.pfizer.com/q4")]),
]


@pytest.fixture
def services(monkeypatch):
    monkeypatch.setenv("EXA_API_KEY", "test-only-exa-key")
    now = {"value": datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc)}
    monkeypatch.setattr(radar, "_now", lambda: now["value"])
    monkeypatch.setattr(upcoming, "_now", lambda: now["value"])
    state = {"runs": [], "status": "completed", "timeout": False, "cancelled": [], "clock": now}

    class Runs:
        def create(self, **request):
            state["runs"].append(request)
            return SimpleNamespace(id=f"agent_run_{len(state['runs'])}")

        def poll_until_finished(self, run_id, **options):
            if state["timeout"]:
                raise TimeoutError("still running")
            return SimpleNamespace(
                status=state["status"], cost_dollars=SimpleNamespace(total=0.025),
                output=SimpleNamespace(structured={"events": ROWS}, grounding=GROUNDING),
            )

        def cancel(self, run_id):
            state["cancelled"].append(run_id)

    class Client:
        def __init__(self, *, api_key, timeout):
            assert api_key == "test-only-exa-key"
            self.agent = SimpleNamespace(runs=Runs())

    monkeypatch.setattr(exa_py, "Exa", Client)
    return state


def test_parse_keeps_future_rows_for_holdings_and_the_market_with_their_sources():
    events = upcoming.parse_upcoming(SimpleNamespace(structured={"events": ROWS}, grounding=GROUNDING),
                                     tickers=["NVDA", "PFE", "MARKET"], start=TODAY, end=TODAY + timedelta(days=120))
    assert [(event.ticker, event.event_date.isoformat()) for event in events] == [
        ("MARKET", "2026-12-09"), ("NVDA", "2026-12-23"), ("PFE", "2027-02-02")]
    market, dividend, earnings = events
    assert market.confidence == "high" and market.sources[0].url == "https://www.federalreserve.gov/fomc"
    # Unknown values fall back safely rather than dropping the row.
    assert dividend.date_status == "expected" and dividend.category == "other" and dividend.sources == []
    # A row's confidence is its weakest field's, with every cited source kept.
    assert earnings.confidence == "medium" and len(earnings.sources) == 2


def rows(request):
    return [row["ticker"] for row in request["input"]["data"]]


def test_companies_and_the_market_are_researched_in_two_runs_and_reused(services, tmp_path):
    cache = ScanCache(tmp_path)
    scan = upcoming.scan_upcoming(HOLDINGS, today=TODAY, cache=cache)
    assert len(scan.events) == 3 and scan.cost_dollars == 0.05 and not scan.stale
    assert scan.names == {"NVDA": "NVIDIA Corporation", "PFE": "Pfizer Inc."}
    requests = sorted(services["runs"], key=lambda request: len(rows(request)))
    assert [rows(request) for request in requests] == [["MARKET"], ["NVDA", "PFE"]]
    assert all(request["effort"] == "medium" and "Today is 2026-11-30" in request["query"] for request in requests)
    assert [request["output_schema"]["properties"]["events"]["maxItems"] for request in requests] == [4, 8]
    # The same holdings in another order reuse the saved calendars, without another paid run.
    again = upcoming.scan_upcoming(list(reversed(HOLDINGS)), today=TODAY, cache=cache)
    assert again.events == scan.events and again.cost_dollars is None and len(services["runs"]) == 2
    assert upcoming.read_cached(HOLDINGS, cache=cache, today=TODAY).events == scan.events


def test_calendars_are_shared_per_company_so_cost_grows_with_tickers_not_users(services, tmp_path):
    cache = ScanCache(tmp_path)
    upcoming.scan_upcoming(HOLDINGS, today=TODAY, cache=cache)
    # Another portfolio with one new company researches only that company.
    other = [HOLDINGS[1], Holding(ticker="BA", name="The Boeing Company")]
    assert upcoming.read_cached(other, cache=cache, today=TODAY) is None
    scan = upcoming.scan_upcoming(other, today=TODAY, cache=cache)
    assert rows(services["runs"][2]) == ["BA"] and len(services["runs"]) == 3
    assert scan.tickers == ["PFE", "BA"] and {event.ticker for event in scan.events} == {"PFE", "MARKET"}
    # Saved calendars drop events that have since passed.
    later = upcoming.read_cached(other, cache=cache, today=date(2026, 12, 10))
    assert [event.ticker for event in later.events] == ["PFE"]


def test_a_failed_run_serves_the_last_calendar_or_a_safe_error(services, tmp_path):
    cache = ScanCache(tmp_path)
    services["status"] = "failed"
    with pytest.raises(upcoming.UpcomingError, match="try again shortly"):
        upcoming.scan_upcoming(HOLDINGS, today=TODAY, cache=cache)

    services["status"] = "completed"
    saved = upcoming.scan_upcoming(HOLDINGS, today=TODAY, cache=cache)
    services["clock"]["value"] += timedelta(hours=25)
    services["timeout"] = True
    stale = upcoming.scan_upcoming(HOLDINGS, today=TODAY, cache=cache)
    assert stale.stale and stale.events == saved.events
    # Runs nobody waits for any more are cancelled, so they stop costing money.
    assert sorted(services["cancelled"]) == ["agent_run_5", "agent_run_6"]


def test_upcoming_endpoint_shows_saved_calendars_without_starting_a_run(services, tmp_path):
    with TestClient(web.create_app(tmp_path)) as client:
        body = {"holdings": [{"ticker": " nvda ", "name": "NVIDIA Corporation"}, {"ticker": "PFE", "name": "Pfizer Inc."}]}
        assert client.post("/api/upcoming", json={**body, "cached_only": True}).json() is None
        assert services["runs"] == []

        live = client.post("/api/upcoming", json=body)
        assert live.status_code == 200 and live.json()["tickers"] == ["NVDA", "PFE"]
        saved = client.post("/api/upcoming", json={**body, "cached_only": True}).json()
        assert saved["events"] == live.json()["events"] and len(services["runs"]) == 2

        assert client.post("/api/upcoming", json={"holdings": [{"ticker": "../etc"}]}).status_code == 422


def test_upcoming_endpoint_needs_an_exa_key(services, tmp_path, monkeypatch):
    monkeypatch.delenv("EXA_API_KEY")
    monkeypatch.setattr(upcoming, "exa_api_key", lambda: None)
    with TestClient(web.create_app(tmp_path)) as client:
        response = client.post("/api/upcoming", json={"holdings": [{"ticker": "NVDA", "name": "NVIDIA"}]})
    assert response.status_code == 503
