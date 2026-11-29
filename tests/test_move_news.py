"""Price-move briefs are independent of feed caches; all provider calls here are fake."""

import json
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

exa_py = pytest.importorskip("exa_py")

from financial_research import move_news, radar

FIRST, MOVED = date(2026, 11, 20), date(2026, 11, 23)


def target(ticker="NVDA", name="NVIDIA Corporation", first=FIRST, moved=MOVED):
    return move_news.MoveTarget(ticker=ticker, name=name, from_date=first, move_date=moved)


def cite(field, url="https://company.example/news"):
    return SimpleNamespace(field=field, confidence="high", citations=[SimpleNamespace(title="Announcement", url=url)])


@pytest.fixture
def provider(monkeypatch):
    monkeypatch.setenv("EXA_API_KEY", "test-only-key")
    clock = {"now": datetime(2026, 11, 28, 10, tzinfo=timezone.utc)}
    monkeypatch.setattr(move_news, "_now", lambda: clock["now"])
    monkeypatch.setattr(radar, "_now", lambda: clock["now"])
    state = {"calls": [], "fail": set(), "empty": False, "malformed": False, "clock": clock}

    class Client:
        def __init__(self, *, api_key, timeout):
            assert api_key == "test-only-key"

        def search(self, query, **options):
            state["calls"].append((query, options))
            if "*" in state["fail"] or any(ticker in query for ticker in state["fail"]):
                raise TimeoutError("Private upstream response")
            rows = [
                {"reported_date": "2026-11-23", "headline": "A company announcement", "relevance": "Contemporaneous news."},
                {"reported_date": "2026-11-23", "headline": "Unsupported claim", "relevance": "No citation."},
                {"reported_date": "2026-11-01", "headline": "Older story", "relevance": "Outside this interval."},
            ] + [{"reported_date": "2026-11-21", "headline": f"Follow-up {n}", "relevance": "More."} for n in range(5)]
            grounding = [cite("summary"), *(cite(f"events[{index}].headline") for index in (0, 2, 3, 4, 5, 6, 7))]
            content = {"summary": "The company announced something.", "events": rows}
            if state["empty"]:
                content = {"summary": "Nothing relevant.", "events": []}
            if state["malformed"]:
                content = {"summary": "", "events": "invalid"}
            return SimpleNamespace(output=SimpleNamespace(content=content, grounding=grounding))

    monkeypatch.setattr(exa_py, "Exa", Client)
    return state


def test_brief_schema_stays_within_exa_structured_output_limits():
    def count(schema, depth=0):
        properties = schema.get("properties", {})
        nested = [count(child.get("items", child), depth + 1) for child in properties.values()]
        return len(properties) + sum(total for total, _ in nested), max([depth, *(level for _, level in nested)])

    total, depth = count(move_news.NEWS_SCHEMA)
    assert total <= 10 and depth <= 2


def test_a_brief_searches_the_move_window_by_name_and_keeps_a_few_dated_cited_items(provider):
    settings = radar.SearchSettings(num_results=25, include_domains=["reuters.com"], focus="earnings")
    news = move_news.find_move_news(target(), settings=settings)
    query, options = provider["calls"][0]
    assert "NVIDIA Corporation (NVDA)" in query and "November 23, 2026" in query and "earnings" in query
    assert options["output_schema"] == move_news.NEWS_SCHEMA and options["category"] == "news"
    assert options["objective"] and options["num_results"] == 25 and options["include_domains"] == ["reuters.com"]
    # From the previous close to the day after the move, inclusive.
    assert options["start_published_date"].startswith("2026-11-20")
    assert options["end_published_date"].startswith("2026-11-25")
    assert [item.headline for item in news.events] == ["A company announcement", "Follow-up 0", "Follow-up 1", "Follow-up 2"]
    assert news.summary.text == "The company announced something." and news.summary.sources[0].url == "https://company.example/news"


def test_a_brief_is_cached_apart_from_the_feed_and_per_settings(provider, tmp_path):
    cache = radar.ScanCache(tmp_path)
    cache.write("events", "NVDA", 30, radar.CompanyScan(ticker="NVDA"))
    settings = radar.SearchSettings()
    first = move_news.find_move_news(target(), settings=settings, cache=cache)
    assert move_news.find_move_news(target(), settings=settings, cache=cache) == first
    assert len(provider["calls"]) == 1
    move_news.find_move_news(target(), settings=radar.SearchSettings(focus="legal"), cache=cache)
    assert len(provider["calls"]) == 2


def test_portfolio_moves_search_the_market_without_colliding_with_a_ticker_named_market(provider, tmp_path):
    cache = radar.ScanCache(tmp_path)
    settings = radar.SearchSettings()
    first = move_news.find_move_news(target(None, None), settings=settings, cache=cache)
    assert move_news.find_move_news(target(None, None), settings=settings, cache=cache) == first
    move_news.find_move_news(target("MARKET", None), settings=settings, cache=cache)
    assert len(provider["calls"]) == 2 and "US stock market" in provider["calls"][0][0]


def test_nothing_relevant_is_a_cached_answer_without_an_unsupported_summary(provider, tmp_path):
    provider["empty"] = True
    cache = radar.ScanCache(tmp_path)
    briefs = move_news.find_move_briefs([target()], settings=radar.SearchSettings(), cache=cache)
    assert briefs.briefs[0].status == "none" and briefs.briefs[0].news.summary is None
    move_news.find_move_briefs([target()], settings=radar.SearchSettings(), cache=cache)
    assert len(provider["calls"]) == 1


def test_one_failed_search_is_marked_without_hiding_the_others(provider, tmp_path):
    provider["fail"] = {"AAPL"}
    briefs = move_news.find_move_briefs([target(), target("AAPL", "Apple Inc."), target()],
                                        settings=radar.SearchSettings(), cache=radar.ScanCache(tmp_path))
    assert [(brief.ticker, brief.status) for brief in briefs.briefs] == [("NVDA", "found"), ("AAPL", "failed")]
    assert briefs.briefs[1].error == "The news search failed. You can try again." and len(provider["calls"]) == 2


def test_a_failed_refresh_serves_the_last_brief_and_malformed_output_fails(provider, tmp_path):
    cache = radar.ScanCache(tmp_path)
    settings = radar.SearchSettings()
    first = move_news.find_move_news(target(), settings=settings, cache=cache)
    provider["clock"]["now"] += timedelta(hours=13)
    provider["fail"] = {"*"}
    fallback = move_news.find_move_news(target(), settings=settings, cache=cache)
    assert fallback.stale and fallback.events == first.events
    provider["fail"], provider["malformed"] = set(), True
    with pytest.raises(move_news.MoveNewsError):
        move_news.find_move_news(target("AAPL"), settings=settings)


def test_missing_key_fails_before_a_provider_request(provider, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("EXA_API_KEY")
    with pytest.raises(radar.MissingExaKey):
        move_news.find_move_briefs([target()], settings=radar.SearchSettings())
    assert not provider["calls"]


def test_markup_leaked_by_exa_is_cut_including_from_copies_saved_before_the_fix(tmp_path):
    leaked = "Tesla fell 11% after the midterms.`}},top_results:[1,2,3]} finished{content:undefined}"
    raw = {"ticker": "TSLA", "from_date": "2026-11-04", "move_date": "2026-11-05", "searched_from": "2026-11-04",
           "searched_to": "2026-11-06", "searched_at": "2026-11-29T10:00:00Z",
           "summary": {"text": leaked, "sources": [], "confidence": "high"},
           "events": [{"reported_date": "2026-11-05", "headline": "Tesla fell.`}}", "relevance": "Midterms.", "sources": []}]}
    news = move_news.MoveNews.model_validate(raw)
    assert news.summary.text == "Tesla fell 11% after the midterms." and news.events[0].headline == "Tesla fell."

    cache = radar.ScanCache(tmp_path)
    path = cache._path(move_news.CACHE_KIND, "TSLA", 0, "abc")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(raw))
    assert cache.read(move_news.CACHE_KIND, "TSLA", 0, move_news.MoveNews, "abc").summary.text.endswith("midterms.")


def test_a_summary_that_is_only_leaked_markup_is_dropped(provider):
    original = exa_py.Exa
    class Leaky(original):
        def search(self, query, **options):
            response = super().search(query, **options)
            response.output.content["summary"] = "`}},top_results:[1]}"
            return response
    exa_py.Exa = Leaky
    try:
        assert move_news.find_move_news(target(), settings=radar.SearchSettings()).summary is None
    finally:
        exa_py.Exa = original
