"""News alerts: only material, cited, unsent stories are emailed. Exa and SES are always fake here."""

import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

exa_py = pytest.importorskip("exa_py")

from fastapi.testclient import TestClient

from financial_research import alerts, web

NOW = datetime(2026, 11, 28, 10, tzinfo=timezone.utc)


def cite(index, url, confidence="high"):
    return SimpleNamespace(field=f"stories[{index}].headline", confidence=confidence,
                           citations=[SimpleNamespace(title=f"Source {url}", url=url)])


@pytest.fixture
def provider(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)  # never read the developer's .env
    monkeypatch.setenv("EXA_API_KEY", "test-only-key")
    for name in ("ALERT_EMAIL", "ALERT_FROM", "ALERT_DELIVERY", "ALERTS_INTERVAL_MINUTES", "APP_URL"):
        monkeypatch.delenv(name, raising=False)
    state = {"calls": [], "fail": set(), "quiet": False}

    class Client:
        def __init__(self, *, api_key, timeout):
            assert api_key == "test-only-key"

        def search(self, query, **options):
            state["calls"].append((query, options))
            ticker = query.split("(")[1].split(")")[0] if "(" in query else query.split()[0]
            if ticker in state["fail"]:
                raise TimeoutError("Private upstream response")
            rows = [] if state["quiet"] else [
                {"reported_date": "2026-11-27", "headline": f"{ticker} <b>regulator</b> opens probe",
                 "why_it_matters": "A formal investigation.", "materiality": "high"},
                {"reported_date": "2026-11-27", "headline": f"{ticker} hosts a webinar", "why_it_matters": "Routine.",
                 "materiality": "low"},
                {"reported_date": "2026-11-27", "headline": f"{ticker} rumoured deal", "why_it_matters": "Unconfirmed.",
                 "materiality": "high"},
                {"reported_date": "2026-11-27", "headline": "No citation", "why_it_matters": "x", "materiality": "high"},
                {"reported_date": "2026-11-01", "headline": "Too old", "why_it_matters": "x", "materiality": "high"},
            ]
            grounding = [cite(0, f"https://news.example/{ticker}/probe"), cite(1, f"https://news.example/{ticker}/webinar"),
                         cite(2, f"https://blog.example/{ticker}/rumour", "low"), cite(4, "https://news.example/old")]
            return SimpleNamespace(output=SimpleNamespace(content={"stories": rows}, grounding=grounding))

    monkeypatch.setattr(exa_py, "Exa", Client)
    store = alerts.AlertStore(tmp_path / "alerts")
    store.save_settings(alerts.AlertSettings(enabled=True, holdings=[
        alerts.Holding(ticker="NVDA", name="NVIDIA Corporation"), alerts.Holding(ticker="TSLA", name="Tesla, Inc.")]))
    state["store"] = store
    return state


def test_alert_schema_stays_within_exa_structured_output_limits():
    def count(schema, depth=0):
        properties = schema.get("properties", {})
        nested = [count(child.get("items", child), depth + 1) for child in properties.values()]
        return len(properties) + sum(total for total, _ in nested), max([depth, *(level for _, level in nested)])

    total, depth = count(alerts.ALERT_SCHEMA)
    assert total <= 10 and depth <= 2


def test_a_check_emails_only_material_cited_stories_and_says_why_others_were_skipped(provider):
    run = alerts.check_alerts(provider["store"], trigger="manual", now=NOW)
    query, options = provider["calls"][0]
    assert "NVIDIA Corporation (NVDA)" in query and options["category"] == "news"
    assert options["output_schema"] == alerts.ALERT_SCHEMA and options["start_published_date"].startswith("2026-11-26")
    decisions = [(story.ticker, story.headline.split()[1], story.decision, story.reason) for story in run.stories]
    assert decisions[:2] == [("NVDA", "<b>regulator</b>", "emailed", "High materiality, cited"),
                             ("TSLA", "<b>regulator</b>", "emailed", "High materiality, cited")]
    assert ("NVDA", "hosts", "skipped", "Exa rated it low materiality") in decisions
    assert ("NVDA", "rumoured", "skipped", "Its sources only weakly support it") in decisions
    assert len(run.stories) == 6 and run.searches == 2 and not run.errors
    assert run.email.subject == "2 material stories for your holdings: NVDA, TSLA" and run.email.delivery == "preview"
    preview = provider["store"].email(run.email.id)
    assert "&lt;b&gt;regulator&lt;/b&gt;" in preview and "<b>regulator" not in preview
    assert "view=ask&amp;ticker=NVDA" in preview and "not investment advice" in preview


def test_a_story_is_emailed_once_and_quiet_checks_send_nothing(provider):
    alerts.check_alerts(provider["store"], trigger="manual", now=NOW)
    again = alerts.check_alerts(provider["store"], trigger="schedule", now=NOW)
    assert again.email is None and {story.reason for story in again.stories if story.materiality == "high"} >= {"Already emailed"}
    provider["quiet"] = True
    quiet = alerts.check_alerts(provider["store"], trigger="schedule", now=NOW)
    assert quiet.stories == [] and quiet.email is None
    assert [run.trigger for run in provider["store"].runs()] == ["schedule", "schedule", "manual"]


def test_each_holding_gets_at_most_two_stories_and_shared_sources_are_not_repeated(provider):
    def story(headline, url):
        return alerts.AlertStory(ticker="NVDA", reported_date="2026-11-27", headline=headline, why_it_matters="x",
                                 materiality="high", confidence="high", sources=[{"title": "t", "url": url}])

    decided = alerts._decide([story("A", "https://a.example"), story("B", "https://a.example"),
                              story("C", "https://c.example"), story("D", "https://d.example")], provider["store"])
    assert [(item.headline, item.reason) for item in decided] == [
        ("A", "High materiality, cited"), ("C", "High materiality, cited"),
        ("B", "Same source as another story in this email"), ("D", "This email already has 2 stories about NVDA")]


def test_one_failed_search_is_reported_without_stopping_the_others(provider):
    provider["fail"] = {"TSLA"}
    run = alerts.check_alerts(provider["store"], trigger="manual", now=NOW)
    assert run.errors == ["TSLA: the news search failed."]
    assert run.email.subject == "NVDA: NVDA <b>regulator</b> opens probe"


def test_ses_sends_each_recipient_their_own_copy_and_retries_only_when_nobody_got_it(provider, monkeypatch):
    monkeypatch.setenv("ALERT_DELIVERY", "ses")
    monkeypatch.setenv("ALERT_FROM", "alerts@example.com")
    store = provider["store"]
    settings = store.settings()
    sent, down = [], set()

    class Ses:
        def send_email(self, **request):
            address = request["Destination"]["ToAddresses"][0]
            if address in down or "*" in down:
                raise RuntimeError("Private SES error")
            sent.append(request)

    monkeypatch.setattr(alerts, "_ses_client", Ses)
    # No recipients yet: nothing is sent and nothing counts as sent.
    nobody = alerts.check_alerts(store, trigger="manual", now=NOW)
    assert nobody.email.error.startswith("No one to send it to") and not sent

    store.save_settings(settings.model_copy(update={"recipients": ["a@example.com", "b@example.com"]}))
    down.add("*")
    failed = alerts.check_alerts(store, trigger="manual", now=NOW)
    assert failed.email.failed == ["a@example.com", "b@example.com"] and "sandbox" in failed.email.error

    down.clear()
    down.add("b@example.com")
    partly = alerts.check_alerts(store, trigger="schedule", now=NOW)
    assert partly.email.recipients == ["a@example.com", "b@example.com"] and partly.email.failed == ["b@example.com"]
    assert [request["Destination"] for request in sent] == [{"ToAddresses": ["a@example.com"]}]
    assert sent[0]["FromEmailAddress"] == "alerts@example.com" and "Html" in sent[0]["Content"]["Simple"]["Body"]
    # Someone received it, so the stories aren't emailed again.
    again = alerts.check_alerts(store, trigger="schedule", now=NOW)
    assert again.email is None


def test_checks_refuse_to_start_without_holdings_a_key_or_while_another_runs(provider, monkeypatch):
    store = provider["store"]
    store.checking.acquire()
    with pytest.raises(alerts.AlertError, match="already running"):
        alerts.check_alerts(store, trigger="manual", now=NOW)
    store.checking.release()
    monkeypatch.delenv("EXA_API_KEY")
    with pytest.raises(alerts.MissingExaKey):
        alerts.check_alerts(store, trigger="manual", now=NOW)
    store.save_settings(alerts.AlertSettings())
    with pytest.raises(alerts.AlertError, match="holdings"):
        alerts.check_alerts(store, trigger="manual", now=NOW)
    assert not provider["calls"]


def test_interval_needs_at_least_five_minutes(provider, monkeypatch):
    assert alerts.interval_minutes() is None
    monkeypatch.setenv("ALERTS_INTERVAL_MINUTES", "60")
    assert alerts.interval_minutes() == 60
    monkeypatch.setenv("ALERTS_INTERVAL_MINUTES", "2")
    assert alerts.interval_minutes() is None


def test_alert_endpoints_validate_input_mask_the_sender_and_lock_down_previews(provider, monkeypatch, tmp_path):
    monkeypatch.setenv("ALERT_FROM", "owner@example.com")
    monkeypatch.setattr(alerts, "_now", lambda: NOW)  # the fake news is dated; don't depend on today's date
    with TestClient(web.create_app(tmp_path / "app")) as client:
        status = client.get("/api/alerts").json()
        assert status["sender"] == "o•••@example.com" and status["delivery"] == "preview"
        recipients = client.put("/api/alerts/settings", json={"recipients": [" a@example.com ", "A@example.com", "b@x.org"]})
        assert recipients.json()["settings"]["recipients"] == ["a@example.com", "b@x.org"]
        assert client.put("/api/alerts/settings", json={"recipients": ["not-an-email"]}).status_code == 422
        assert client.put("/api/alerts/settings", json={"recipients": [f"u{i}@x.org" for i in range(6)]}).status_code == 422
        assert status["interval_minutes"] is None and status["settings"]["enabled"] is False
        assert client.post("/api/alerts/check").status_code == 409
        saved = client.put("/api/alerts/settings", json={"enabled": True, "holdings": [{"ticker": " nvda ", "name": "NVIDIA"}]})
        assert saved.json()["settings"]["holdings"] == [{"ticker": "NVDA", "name": "NVIDIA"}]
        assert client.put("/api/alerts/settings", json={"enabled": True, "holdings": [{"ticker": "../x"}]}).status_code == 422
        assert client.put("/api/alerts/settings", json={"enabled": True,
                                                         "holdings": [{"ticker": f"T{i}"} for i in range(16)]}).status_code == 422
        run = client.post("/api/alerts/check").json()
        assert run["email"]["subject"].startswith("NVDA:")
        preview = client.get(f"/api/alerts/emails/{run['email']['id']}")
        assert preview.status_code == 200 and "default-src 'none'" in preview.headers["content-security-policy"]
        assert client.get("/api/alerts/emails/..%2Fstate").status_code == 404
        assert client.get("/api/alerts").json()["runs"][0]["id"] == run["id"]


def test_citation_titles_are_unescaped_once_and_emails_link_by_site():
    output = SimpleNamespace(grounding=[SimpleNamespace(field="stories[0].headline", confidence="high", citations=[
        SimpleNamespace(title="Nvidia &#39;told&#39; markets", url="https://www.news.example/a")])])
    citation = alerts.group_grounding(output, r"stories\[(\d+)\]\.\w+")["0"][0][0]
    assert citation.title == "Nvidia 'told' markets"
    story = alerts.AlertStory(ticker="NVDA", reported_date="2026-11-27", headline="H", why_it_matters="W",
                              materiality="high", sources=[citation], decision="emailed")
    _, body, _ = alerts.compose([story], ["NVDA"], "https://app.example")
    assert '>news.example</a>' in body and 'title="Nvidia &#x27;told&#x27; markets"' in body


def test_checks_saved_before_recipients_moved_into_settings_still_load(tmp_path):
    (tmp_path / "state.json").write_text(json.dumps({"runs": [{
        "id": "20261128T175053Z", "checked_at": "2026-11-28T17:50:53Z", "trigger": "manual", "holdings": ["NVDA"],
        "searches": 1, "stories": [], "email": {"id": "20261128T175053Z", "subject": "S", "recipient": None,
                                                "delivery": "preview", "error": None}}]}))
    run = alerts.AlertStore(tmp_path).runs()[0]
    assert run.email.subject == "S" and run.email.recipients == []
