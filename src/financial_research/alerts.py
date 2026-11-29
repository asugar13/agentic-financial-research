"""Proactive news alerts: Exa rates each new story's materiality, and only material, cited, unsent stories are emailed."""

import html
import json
import logging
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Literal
from urllib.parse import urlencode, urlsplit

from pydantic import Field, field_validator

from financial_research.models import Model
from financial_research.news import exa_api_key
from financial_research.radar import MAX_WORKERS, Citation, Confidence, ExaText, MissingExaKey, _get, _now, _optional_date, group_grounding

# Two days of news per check: published dates are often date-only, and repeats are filtered by what was sent.
LOOKBACK = timedelta(days=2)
MAX_HOLDINGS = 15
MAX_RECIPIENTS = 5
EMAIL_ADDRESS = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
# An alert is a nudge, not a digest: at most two stories per holding in one email.
MAX_PER_HOLDING = 2
KEEP_RUNS = 20
SEARCH_COST = 0.007
Materiality = Literal["high", "medium", "low"]
ALERT_SCHEMA = {
    "type": "object", "properties": {"stories": {
        "type": "array",
        "description": "Distinct, cited news about the company from the search window, most material first; empty if none.",
        "items": {"type": "object", "properties": {
            "reported_date": {"type": "string", "description": "Date the development was reported, YYYY-MM-DD."},
            "headline": {"type": "string", "description": "One factual headline supported by a cited page."},
            "why_it_matters": {"type": "string", "description": (
                "One sentence on why a shareholder should know, stated as facts. No advice to buy or sell and no price predictions.")},
            "materiality": {"type": "string", "enum": ["high", "medium", "low"], "description": (
                "high: likely to move this company's shares by several percent on its own, such as an earnings or "
                "guidance surprise, a major merger or acquisition, regulatory or legal action with a material financial "
                "impact, a CEO or CFO change, or a major recall, outage or safety issue. Rate high sparingly: most days a "
                "company has no high-materiality news. medium: notable but unlikely to move the shares much, such as "
                "contracts, partnerships, licensing, product launches, routine approvals or analyst actions. low: "
                "commentary, recaps, price-move reports or minor items.")},
        }, "required": ["reported_date", "headline", "why_it_matters", "materiality"]},
    }}, "required": ["stories"],
}


class AlertError(RuntimeError):
    """The check could not start, e.g. nothing is watched or another check is running."""


class Holding(Model):
    ticker: str
    name: str | None = Field(default=None, max_length=120)

    @field_validator("ticker")
    @classmethod
    def valid_ticker(cls, ticker: str) -> str:
        ticker = ticker.strip().upper()
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9.-]{0,11}", ticker):
            raise ValueError("Enter a valid stock ticker.")
        return ticker


class AlertSettings(Model):
    enabled: bool = False
    holdings: list[Holding] = Field(default=[], max_length=MAX_HOLDINGS)
    recipients: list[str] = Field(default=[], max_length=MAX_RECIPIENTS)

    @field_validator("recipients")
    @classmethod
    def valid_recipients(cls, recipients: list[str]) -> list[str]:
        unique: dict[str, str] = {}
        for address in recipients:
            address = address.strip()
            if len(address) > 254 or not EMAIL_ADDRESS.fullmatch(address):
                raise ValueError("Enter valid email addresses.")
            unique.setdefault(address.casefold(), address)
        return list(unique.values())


class AlertStory(Model):
    ticker: str
    reported_date: date
    headline: ExaText
    why_it_matters: ExaText
    materiality: Materiality
    confidence: Confidence | None = None
    sources: list[Citation]
    decision: Literal["emailed", "skipped"] = "skipped"
    reason: str = ""


class AlertEmail(Model):
    id: str
    subject: str
    recipients: list[str] = []
    failed: list[str] = []
    delivery: Literal["ses", "preview"]
    error: str | None = None

    @property
    def delivered(self) -> bool:
        # A preview counts as delivered; with SES, at least one recipient has to get it.
        return self.delivery == "preview" or len(self.failed) < len(self.recipients)


class AlertRun(Model):
    id: str
    checked_at: datetime
    trigger: Literal["schedule", "manual"]
    holdings: list[str]
    searches: int
    stories: list[AlertStory]
    email: AlertEmail | None = None
    errors: list[str] = []


class AlertStatus(Model):
    settings: AlertSettings
    interval_minutes: int | None
    next_check_at: datetime | None
    sender: str | None
    delivery: Literal["ses", "preview"]
    runs: list[AlertRun]


def _setting(name: str) -> str | None:
    """A configuration value; the environment takes precedence over the local .env file."""
    value = os.environ.get(name)
    if not value:
        try:
            from dotenv import dotenv_values
        except ImportError:
            return None
        value = dotenv_values(Path.cwd() / ".env", interpolate=False).get(name)
    return value.strip() if value and value.strip() else None


def mask(address: str | None) -> str | None:
    if not address or "@" not in address:
        return None
    local, domain = address.split("@", 1)
    return f"{local[:1]}•••@{domain}"


def delivery_mode() -> Literal["ses", "preview"]:
    return "ses" if _setting("ALERT_DELIVERY") == "ses" and _setting("ALERT_FROM") else "preview"


def interval_minutes() -> int | None:
    try:
        minutes = int(_setting("ALERTS_INTERVAL_MINUTES") or 0)
    except ValueError:
        return None
    return minutes if minutes >= 5 else None


class AlertStore:
    """Settings, what was already sent, recent checks, and every email as an HTML preview."""

    def __init__(self, root: Path):
        self.root = root
        self.lock = threading.Lock()
        self.checking = threading.Lock()

    def _read(self) -> dict:
        try:
            return json.loads((self.root / "state.json").read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def _write(self, state: dict) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.root / "state.json.tmp"
        tmp.write_text(json.dumps(state, default=str), encoding="utf-8")
        tmp.replace(self.root / "state.json")

    def settings(self) -> AlertSettings:
        return AlertSettings.model_validate(self._read().get("settings", {}))

    def save_settings(self, settings: AlertSettings) -> None:
        with self.lock:
            state = self._read()
            state["settings"] = settings.model_dump(mode="json")
            self._write(state)

    def runs(self) -> list[AlertRun]:
        runs = self._read().get("runs", [])
        for run in runs:
            # Checks saved before recipients moved into the settings had a single masked "recipient".
            if run.get("email"):
                run["email"].pop("recipient", None)
        return [AlertRun.model_validate(run) for run in runs]

    def sent_urls(self, ticker: str) -> set[str]:
        return set(self._read().get("sent", {}).get(ticker, []))

    def record(self, run: AlertRun, delivered: list[AlertStory]) -> None:
        with self.lock:
            state = self._read()
            sent = state.setdefault("sent", {})
            for story in delivered:
                urls = sent.setdefault(story.ticker, [])
                urls.extend(source.url for source in story.sources if source.url not in urls)
            state["runs"] = [run.model_dump(mode="json"), *state.get("runs", [])][:KEEP_RUNS]
            self._write(state)

    def save_email(self, email_id: str, body: str) -> None:
        outbox = self.root / "outbox"
        outbox.mkdir(parents=True, exist_ok=True)
        (outbox / f"{email_id}.html").write_text(body, encoding="utf-8")

    def email(self, email_id: str) -> str | None:
        if not re.fullmatch(r"\d{8}T\d{6}Z", email_id):
            return None
        path = self.root / "outbox" / f"{email_id}.html"
        return path.read_text(encoding="utf-8") if path.exists() else None


def _search(holding: Holding, since: date, today: date, api_key: str) -> list[AlertStory]:
    from exa_py import Exa

    subject = f"{holding.name} ({holding.ticker})" if holding.name else f"{holding.ticker} stock"
    response = Exa(api_key=api_key, timeout=60).search(
        f"{subject} latest company news and announcements", type="auto", category="news",
        contents={"highlights": True}, output_schema=ALERT_SCHEMA,
        objective=f"Alert a shareholder of {subject} to new developments, ranked by how likely they are to move the shares.",
        system_prompt="Only include developments supported by cited page content. Judge materiality for a shareholder of "
                      "this company. Report facts only: never recommend buying or selling and never predict the share "
                      "price. Keep distinct developments separate and merge coverage of the same development.",
        start_published_date=datetime.combine(since, time.min, timezone.utc).isoformat(),
    )
    content = _get(response.output, "content")
    content = json.loads(content) if isinstance(content, str) else content
    if not isinstance(content, dict) or not isinstance(content.get("stories"), list):
        raise ValueError("No structured alert result.")
    grounding = group_grounding(response.output, r"stories\[(\d+)\]\.\w+")
    stories = []
    for index, row in enumerate(content["stories"]):
        if not isinstance(row, dict):
            continue
        reported = _optional_date(row.get("reported_date"))
        sources, confidence = grounding.get(str(index), ([], None))
        headline, why = str(row.get("headline") or "").strip(), str(row.get("why_it_matters") or "").strip()
        materiality = row.get("materiality")
        if reported is None or not since <= reported <= today or not sources or not headline or materiality not in ("high", "medium", "low"):
            continue
        stories.append(AlertStory(ticker=holding.ticker, reported_date=reported, headline=headline, why_it_matters=why,
                                  materiality=materiality, confidence=confidence, sources=sources))
    return stories


def _decide(stories: list[AlertStory], store: AlertStore) -> list[AlertStory]:
    """The rule is fixed: high materiality, not low confidence, and no source already emailed."""
    tickers = {story.ticker for story in stories}
    sent = {ticker: store.sent_urls(ticker) for ticker in tickers}
    chosen: dict[str, set[str]] = {ticker: set() for ticker in tickers}
    count = dict.fromkeys(tickers, 0)
    decided = []
    # Exa lists each holding's stories most material first, so the cap keeps the strongest ones.
    for story in stories:
        urls = {source.url for source in story.sources}
        if story.materiality != "high":
            decision, reason = "skipped", f"Exa rated it {story.materiality} materiality"
        elif story.confidence == "low":
            decision, reason = "skipped", "Its sources only weakly support it"
        elif urls & sent[story.ticker]:
            decision, reason = "skipped", "Already emailed"
        elif urls & chosen[story.ticker]:
            decision, reason = "skipped", "Same source as another story in this email"
        elif count[story.ticker] == MAX_PER_HOLDING:
            decision, reason = "skipped", f"This email already has {MAX_PER_HOLDING} stories about {story.ticker}"
        else:
            decision, reason = "emailed", "High materiality, cited"
            chosen[story.ticker] |= urls
            count[story.ticker] += 1
        decided.append(story.model_copy(update={"decision": decision, "reason": reason}))
    return sorted(decided, key=lambda story: (story.decision != "emailed", story.ticker, story.reported_date))


def _ask_link(app_url: str, story: AlertStory) -> str:
    day = story.reported_date
    query = {"view": "ask", "ticker": story.ticker, "from": (day - timedelta(days=1)).isoformat(),
             "to": min(day + timedelta(days=1), date.today()).isoformat(),
             "q": f"What happened to {story.ticker} on {day:%d %b}, and why does it matter?"}
    return f"{app_url.rstrip('/')}/?{urlencode(query)}"


def compose(stories: list[AlertStory], holdings: list[str], app_url: str) -> tuple[str, str, str]:
    """Subject, HTML and plain text for one email covering every story worth sending in this check."""
    tickers = sorted({story.ticker for story in stories})
    subject = (f"{stories[0].ticker}: {stories[0].headline}" if len(stories) == 1
               else f"{len(stories)} material stories for your holdings: {', '.join(tickers)}")[:150]
    esc = html.escape
    cards, lines = [], []
    for story in stories:
        links = " · ".join(f'<a href="{esc(source.url)}" target="_blank" title="{esc(source.title)}" style="color:#1840ed">'
                           f'{esc((urlsplit(source.url).hostname or source.url).removeprefix("www."))}</a>' for source in story.sources[:3])
        cards.append(
            '<div style="border:1px solid #d9dee8;border-radius:10px;padding:16px 18px;margin:0 0 14px">'
            f'<p style="margin:0 0 6px;font:600 12px monospace;color:#1840ed">{esc(story.ticker)} · {story.reported_date:%d %b %Y}</p>'
            f'<p style="margin:0 0 8px;font-size:17px;font-weight:600;color:#14213d">{esc(story.headline)}</p>'
            f'<p style="margin:0 0 10px;color:#33415c">{esc(story.why_it_matters)}</p>'
            f'<p style="margin:0 0 10px;font-size:13px;color:#5b6474">Sources: {links}</p>'
            f'<a href="{esc(_ask_link(app_url, story))}" target="_blank" style="display:inline-block;padding:8px 14px;border-radius:6px;'
            'background:#1840ed;color:#fff;text-decoration:none;font-weight:600">Ask about this</a></div>')
        lines.append(f"{story.ticker} · {story.reported_date:%d %b %Y}\n{story.headline}\n{story.why_it_matters}\n"
                     + "\n".join(source.url for source in story.sources[:3]))
    footer = (f"You get these because alerts are on for {', '.join(holdings)}. Facts from cited news, found and rated by "
              "Exa; not investment advice.")
    body = ('<!doctype html><html><body style="margin:0;padding:24px;background:#f6f7f9;font-family:Arial,sans-serif">'
            '<div style="max-width:600px;margin:0 auto">'
            '<p style="margin:0 0 4px;font:600 12px monospace;letter-spacing:2px;color:#5b6474">FINANCIAL RESEARCH · ALERT</p>'
            f'<h1 style="margin:0 0 18px;font-size:22px;color:#14213d">{esc(subject)}</h1>{"".join(cards)}'
            f'<p style="font-size:12px;color:#5b6474">{esc(footer)}</p></div></body></html>')
    return subject, body, "\n\n".join(lines) + "\n\n" + footer


def _ses_client():
    import boto3

    # Locally the profile can come from .env; on the server no profile is set, so the instance role is used.
    session = boto3.Session(profile_name=_setting("AWS_PROFILE"))
    return session.client("sesv2", region_name=_setting("AWS_REGION") or "eu-north-1")


def _deliver(store: AlertStore, email_id: str, subject: str, body: str, text: str, recipients: list[str]) -> AlertEmail:
    # Every email is kept as a preview, so the app can show exactly what was sent.
    store.save_email(email_id, body)
    email = AlertEmail(id=email_id, subject=subject, recipients=recipients, delivery=delivery_mode())
    if email.delivery != "ses":
        return email
    if not recipients:
        return email.model_copy(update={"error": "No one to send it to yet: add a recipient. The preview shows what it said."})
    client, failed = _ses_client(), []
    # One message per recipient, so addresses aren't shared with each other.
    for address in recipients:
        try:
            client.send_email(
                FromEmailAddress=_setting("ALERT_FROM"), Destination={"ToAddresses": [address]},
                Content={"Simple": {"Subject": {"Data": subject}, "Body": {"Html": {"Data": body}, "Text": {"Data": text}}}})
        except Exception:
            logging.getLogger(__name__).exception("Sending alert email %s failed for one recipient", email_id)
            failed.append(address)
    if failed:
        email = email.model_copy(update={"failed": failed, "error": (
            f"Couldn't send to {', '.join(failed)}. While Amazon SES is in its sandbox, every address must be verified first.")})
    return email


def check_alerts(store: AlertStore, *, trigger: Literal["schedule", "manual"], now: datetime | None = None) -> AlertRun:
    settings = store.settings()
    if not settings.holdings:
        raise AlertError("Choose the holdings to watch first.")
    key = exa_api_key()
    if not key:
        raise MissingExaKey("Set EXA_API_KEY before checking for news alerts.")
    if not store.checking.acquire(blocking=False):
        raise AlertError("A check is already running.")
    try:
        now = now or _now()
        today, since = now.date(), (now - LOOKBACK).date()

        def search(holding: Holding) -> tuple[list[AlertStory], str | None]:
            try:
                return _search(holding, since, today, key), None
            except Exception:
                logging.getLogger(__name__).exception("Alert search failed for %s", holding.ticker)
                return [], f"{holding.ticker}: the news search failed."

        with ThreadPoolExecutor(max_workers=min(MAX_WORKERS, len(settings.holdings))) as pool:
            results = list(pool.map(search, settings.holdings))
        stories = _decide([story for found, _ in results for story in found], store)
        tickers = [holding.ticker for holding in settings.holdings]
        chosen = [story for story in stories if story.decision == "emailed"]
        email = None
        run_id = now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        if chosen:
            subject, body, text = compose(chosen, tickers, _setting("APP_URL") or "http://127.0.0.1:18001")
            email = _deliver(store, run_id, subject, body, text, settings.recipients)
        run = AlertRun(id=run_id, checked_at=now, trigger=trigger, holdings=tickers, searches=len(tickers), stories=stories,
                       email=email, errors=[error for _, error in results if error])
        # A story counts as sent once its email went out (or was saved as a preview); a failed send retries next time.
        store.record(run, chosen if email and email.delivered else [])
        return run
    finally:
        store.checking.release()


class AlertScheduler:
    """Checks the watched holdings on a fixed interval while alerts are on."""

    def __init__(self, store: AlertStore, minutes: int):
        self.store, self.minutes = store, minutes
        self.next_check_at: datetime | None = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="alert-scheduler", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while True:
            self.next_check_at = _now() + timedelta(minutes=self.minutes)
            if self._stop.wait(self.minutes * 60):
                return
            settings = self.store.settings()
            if not settings.enabled or not settings.holdings:
                continue
            try:
                check_alerts(self.store, trigger="schedule")
            except Exception:
                logging.getLogger(__name__).exception("Scheduled alert check failed")


def status(store: AlertStore, scheduler: AlertScheduler | None) -> AlertStatus:
    settings = store.settings()
    return AlertStatus(settings=settings, interval_minutes=scheduler.minutes if scheduler else None,
                       next_check_at=scheduler.next_check_at if scheduler and settings.enabled else None,
                       sender=mask(_setting("ALERT_FROM")), delivery=delivery_mode(), runs=store.runs())
