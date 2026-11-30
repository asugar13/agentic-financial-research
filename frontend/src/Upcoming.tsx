import { useEffect, useState } from "react";
import { api, type UpcomingEvent, type UpcomingScan } from "./api";
import { formatDate, formatTime, host } from "./watchlist";

const MARKET = "MARKET";

interface Props {
  holdings: { ticker: string; name: string | null }[];
}

function until(day: string) {
  const today = new Date();
  const start = Date.UTC(today.getFullYear(), today.getMonth(), today.getDate());
  const days = Math.round((Date.parse(day + "T00:00:00Z") - start) / 86_400_000);
  return days <= 0 ? "today" : days === 1 ? "tomorrow" : `in ${days} days`;
}

function EventRow({ event, name }: { event: UpcomingEvent; name: string | null }) {
  // One link per site: two pages from bls.gov read as a repeat.
  const sources = [...new Map(event.sources.map((source) => [host(source.url), source])).values()];
  return (
    <tr>
      <td className="radar-date upcoming-date">
        <strong>{formatDate(event.event_date)}</strong>
        <span>{until(event.event_date)}</span>
        <span className={`upcoming-status upcoming-status--${event.date_status}`}>{event.date_status}</span>
      </td>
      <td className="radar-company">
        {event.ticker === MARKET ? <><strong>Market</strong><span>US economy</span></> : <><strong>{event.ticker}</strong><span>{name}</span></>}
      </td>
      <td>
        <span className={`category category--${event.category}`}>{event.category}</span>
        <span className="radar-headline">{event.event}</span>
        {event.why_it_matters && <p className="upcoming-why">{event.why_it_matters}</p>}
      </td>
      <td className="radar-sources">
        {sources.slice(0, 2).map((source) => (
          <a key={source.url} href={source.url} target="_blank" rel="noreferrer" title={source.title}>{host(source.url)}</a>
        ))}
        {sources.length > 2 && <span>+{sources.length - 2}</span>}
        {event.confidence && <span className={`event-confidence event-confidence--${event.confidence}`}>{event.confidence}</span>}
      </td>
    </tr>
  );
}

export function Upcoming({ holdings }: Props) {
  const [scan, setScan] = useState<UpcomingScan | null>(null);
  const [loading, setLoading] = useState<"saved" | "live" | null>("saved");
  const [error, setError] = useState("");
  const [show, setShow] = useState("all");
  const tickers = holdings.map((holding) => holding.ticker);
  const names = Object.fromEntries(holdings.map((holding) => [holding.ticker, holding.name]));

  async function load(cachedOnly: boolean) {
    setLoading(cachedOnly ? "saved" : "live");
    setError("");
    try {
      const result = await api<UpcomingScan | null>("upcoming", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ holdings, cached_only: cachedOnly }),
      });
      if (result || !cachedOnly) setScan(result);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Upcoming events could not be loaded.");
    } finally {
      setLoading(null);
    }
  }

  // Opening the tab shows a saved calendar for these holdings; only the button starts a paid Agent run.
  useEffect(() => {
    setScan(null);
    setShow("all");
    if (holdings.length) void load(true);
    else setLoading(null);
  }, [tickers.join(",")]);

  const events = (scan?.events ?? []).filter((event) => show === "all" || event.ticker === show);
  const counts = scan ? Object.fromEntries([MARKET, ...scan.tickers].map((ticker) =>
    [ticker, scan.events.filter((event) => event.ticker === ticker).length])) : {};

  return (
    <>
      <section className="page-intro radar-intro">
        <h1 className="page-intro__title">Upcoming<span className="page-intro__accent">.</span></h1>
        <p className="page-intro__description">
          What's coming for your holdings and the market: earnings, meetings, launches, regulatory decisions and economic
          releases. Exa's Agent API researches your holdings and the economic calendar, and checks dates against official sources.
        </p>
      </section>

      <div className="radar-form">
        <p className="upcoming-holdings">{holdings.length ? <>For {tickers.join(", ")} and the market</> : "Add holdings on the Portfolio tab first."}</p>
        <button className="button button--primary" type="button" disabled={loading !== null || !holdings.length}
          onClick={() => void load(false)}>
          {loading === "live" ? "Researching…" : scan ? "Refresh with Exa" : "Find upcoming events with Exa"}
        </button>
      </div>

      {loading === "live" && (
        <p className="radar-status event-loading" role="status">
          <span className="spinner" aria-hidden="true" /> Exa's agent is researching {tickers.length} companies and the economic
          calendar. This usually takes under a minute…
        </p>
      )}
      {error && <p className="feedback feedback--error" role="alert">{error}</p>}

      {scan && loading !== "live" && (
        <section aria-label="Upcoming events">
          <p className="radar-summary">
            {scan.events.length} events from {formatDate(scan.start_date)} to {formatDate(scan.end_date)} · researched{" "}
            {formatTime(scan.scanned_at)} · Exa Agent API{scan.cost_dollars !== null && ` · $${scan.cost_dollars.toFixed(3)}`}
          </p>
          {scan.stale && <p className="feedback feedback--notice">Exa couldn't research all of this just now, so part of the calendar is missing or from an earlier run.</p>}
          <p className="discover-examples" role="group" aria-label="Show events for">
            {["all", MARKET, ...scan.tickers].map((ticker) => (
              <button key={ticker} type="button" aria-pressed={show === ticker}
                className={show === ticker ? "discover-example upcoming-filter--on" : "discover-example"}
                onClick={() => setShow(ticker)}>
                {ticker === "all" ? `All (${scan.events.length})` : `${ticker === MARKET ? "Market" : ticker} (${counts[ticker] ?? 0})`}
              </button>
            ))}
          </p>
          {events.length === 0 ? <p className="feedback feedback--notice">No upcoming events found for this selection.</p> : (
            <div className="radar-table-wrap">
              <table className="radar-table">
                <thead><tr><th>Date</th><th>Company</th><th>Event</th><th>Sources</th></tr></thead>
                <tbody>
                  {events.map((event, index) => <EventRow key={`${event.ticker}-${event.event_date}-${index}`} event={event} name={names[event.ticker] ?? scan.names[event.ticker] ?? null} />)}
                </tbody>
              </table>
            </div>
          )}
          <p className="radar-hint">
            Confirmed: an official source states the date. Expected: estimated from past timing or reports, so check before acting.
          </p>
        </section>
      )}
    </>
  );
}
