import { Component, useEffect, useState, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import "@fontsource/dm-sans/latin-400.css";
import "@fontsource/dm-sans/latin-600.css";
import "@fontsource/instrument-serif/latin-400.css";
import { api, type Config, type Discovery, type EventCategory, type MarketScan, type MoveBriefs, type WatchlistPrices, type WatchlistScan } from "./api";
import { Discover } from "./Discover";
import { Portfolio } from "./Portfolio";
import { Radar } from "./Radar";
import { Upcoming } from "./Upcoming";
import { DEFAULT_FILTERS, DEFAULT_SETTINGS, SearchSettingsPanel, settingsPayload, type Filters, type SettingsForm } from "./SearchSettings";
import { EventPage } from "./EventPage";
import { AskPage } from "./AskPage";
import { AlertsPage } from "./AlertsPage";
import { ResearchRun } from "./ResearchRun";
import { WatchlistForm } from "./WatchlistForm";
import { flaggedMoves, moveId } from "./priceMoves";
import { DEFAULT_WATCHLIST, eventRows, formatDate, formatTime, isoDay, parseTickers, readStored, SAMPLE_SHARES, writeStored,
  type MoveFinding, type Row } from "./watchlist";
import "./style.css";

type View = "portfolio" | "radar" | "upcoming" | "discover" | "ask" | "alerts" | "event";
type Navigate = (view: View, query?: Record<string, string>) => void;
const VIEWS: { id: View; label: string }[] = [
  // Left to right is the demo's story: what happened, what's happening, what's next.
  { id: "portfolio", label: "Portfolio" }, { id: "radar", label: "Event radar" }, { id: "ask", label: "Ask" },
  { id: "alerts", label: "Alerts" }, { id: "upcoming", label: "Upcoming" }, { id: "discover", label: "Discover" },
];
// Results are kept for the browser tab, so returning from a research run keeps the table.
interface Stored<T> { key: string; data: T }

const local = () => localStorage;
const session = () => sessionStorage;

function readView(): View {
  const view = new URLSearchParams(window.location.search).get("view");
  return view === "radar" || view === "upcoming" || view === "discover" || view === "ask" || view === "alerts" || view === "event" ? view : "portfolio";
}

// A rendering error shows a message instead of a blank page.
class ErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch(error: unknown) {
    console.error(error);
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return <p className="feedback feedback--error" role="alert">
      Something went wrong on this page. <a href={window.location.href}>Reload</a> to try again.
    </p>;
  }
}

function Workspace({ config, view, onNavigate }: { config: Config; view: View; onNavigate: Navigate }) {
  const [watchlist, setWatchlist] = useState(() => readStored(local, "radar-watchlist", DEFAULT_WATCHLIST));
  const [days, setDays] = useState(30);
  const [prices, setPrices] = useState(() => readStored<Stored<WatchlistPrices> | null>(session, "radar-prices", null));
  const [scan, setScan] = useState(() => readStored<Stored<WatchlistScan> | null>(session, "radar-scan", null));
  const [loading, setLoading] = useState<"prices" | "scan" | "discover" | null>(null);
  const [discovery, setDiscovery] = useState(() => readStored<Discovery | null>(session, "radar-discovery", null));
  const [market, setMarket] = useState(() => readStored<Stored<MarketScan> | null>(session, "radar-market", null));
  const [error, setError] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [settings, setSettings] = useState(() => readStored<SettingsForm>(local, "radar-settings", DEFAULT_SETTINGS));
  const [filters, setFilters] = useState(() => readStored<Filters>(local, "radar-filters", DEFAULT_FILTERS));
  const [thresholdText, setThresholdText] = useState(() => String(readStored(local, "price-move-threshold", 5)));
  // Briefs for significant moves, keyed by moveId; each Explain run refreshes the moves it flags.
  const [briefs, setBriefs] = useState(() => readStored<Record<string, MoveFinding>>(session, "radar-move-briefs", {}));
  const [investigating, setInvestigating] = useState(0);
  const [moveError, setMoveError] = useState("");
  const threshold = Number(thresholdText);
  const validThreshold = Number.isFinite(threshold) && threshold > 0;

  const tickers = parseTickers(watchlist);
  const key = JSON.stringify({ tickers, days });
  const valid = tickers.length > 0 && tickers.length <= 15;

  useEffect(() => writeStored(session, "radar-prices", prices), [prices]);
  useEffect(() => writeStored(session, "radar-scan", scan), [scan]);
  useEffect(() => writeStored(session, "radar-discovery", discovery), [discovery]);
  useEffect(() => writeStored(session, "radar-market", market), [market]);
  useEffect(() => writeStored(local, "radar-settings", settings), [settings]);
  useEffect(() => writeStored(local, "radar-filters", filters), [filters]);
  useEffect(() => writeStored(session, "radar-move-briefs", briefs), [briefs]);
  // The threshold only changes which moves are marked; it never starts a search.
  useEffect(() => {
    if (validThreshold) writeStored(local, "price-move-threshold", threshold);
  }, [threshold, validThreshold]);

  async function post<T>(path: string, body: unknown): Promise<T> {
    writeStored(local, "radar-watchlist", watchlist);
    return api<T>(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  }

  async function loadPrices() {
    setLoading("prices");
    setError("");
    try {
      setPrices({ key, data: await post<WatchlistPrices>("prices", { tickers, days }) });
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Prices could not be loaded.");
    } finally {
      setLoading(null);
    }
  }

  // One search per flagged move, over the days around it. A failure here never hides the news scans.
  async function investigateMoves(charted: WatchlistPrices) {
    const targets = validThreshold ? flaggedMoves(charted.series, SAMPLE_SHARES, threshold) : [];
    if (!targets.length) return;
    setInvestigating(targets.length);
    try {
      const result = await post<MoveBriefs>("move-briefs", {
        moves: targets.map(({ ticker, name, from_date, move_date }) => ({ ticker, name, from_date, move_date })),
        settings: settingsPayload(settings),
      });
      const found: Record<string, MoveFinding> = {};
      for (const brief of result.briefs) {
        const id = moveId(brief.ticker, brief.from_date, brief.move_date);
        const move = targets.find((item) => moveId(item.ticker, item.from_date, item.move_date) === id);
        if (move) found[id] = { ...brief, name: move.name, change_pct: move.change_pct };
      }
      setBriefs((previous) => ({ ...previous, ...found }));
    } catch (reason) {
      setMoveError(reason instanceof Error ? reason.message : "The price moves could not be investigated.");
    } finally {
      setInvestigating(0);
    }
  }

  async function runScan() {
    setLoading("scan");
    setError("");
    setMoveError("");
    try {
      // Refresh the charts too if the watchlist changed, so dots land on matching lines.
      // Market news is shared by everyone; if it fails, the company results still show.
      const marketScan = post<MarketScan>("market", { days }).catch(() => null);
      const charting = prices?.key === key ? Promise.resolve(prices.data) : post<WatchlistPrices>("prices", { tickers, days });
      const moveSearch = charting.then(investigateMoves, () => undefined);
      const [scanned, charted] = await Promise.all([
        post<WatchlistScan>("scan", { tickers, days, settings: settingsPayload(settings) }), charting,
      ]);
      setScan({ key, data: scanned });
      const scannedMarket = await marketScan;
      if (scannedMarket) setMarket({ key: String(days), data: scannedMarket });
      setPrices({ key, data: charted });
      setOpen(null);
      await moveSearch;
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The scan failed.");
    } finally {
      setLoading(null);
    }
  }

  async function discover(query: string) {
    setLoading("discover");
    setError("");
    try {
      setDiscovery(await post<Discovery>("discover", { query }));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The company search failed.");
    } finally {
      setLoading(null);
    }
  }

  function addHolding(ticker: string) {
    if (tickers.includes(ticker) || tickers.length >= 15) return;
    const next = [...tickers, ticker].join(", ");
    setWatchlist(next);
    writeStored(local, "radar-watchlist", next);
  }

  // Opening Portfolio draws its charts, and redraws them if the holdings changed elsewhere; prices are free.
  useEffect(() => {
    if (view === "portfolio" && valid && prices?.key !== key) void loadPrices();
  }, [view]);

  // Event-type and confidence filters only change what is shown, never the search.
  const filtered = filters.hidden.length > 0 || filters.highOnly;
  const rows = eventRows(scan?.data ?? null).filter((row) =>
    !filters.hidden.includes(row.category) && (!filters.highOnly || row.confidence === "high"));
  // When a live call fails, the API serves the last good copy; say so plainly.
  const staleScans = (scan?.data.companies ?? []).filter((company) => company.stale)
    .map((company) => `${company.ticker} (${company.scanned_at ? formatTime(company.scanned_at) : "earlier"})`);
  const stalePrices = (prices?.data.series ?? []).filter((series) => series.stale)
    .map((series) => `${series.ticker} (${series.fetched_at ? formatTime(series.fetched_at) : "earlier"})`);
  const notice = <>
    {loading === "prices" && <p className="radar-status" role="status">Loading prices…</p>}
    {loading === "scan" && <p className="radar-status" role="status">
      Searching recent news for {tickers.length} companies{investigating > 0 && ` and ${investigating} significant price moves`} with Exa…
    </p>}
    {error && <p className="feedback feedback--error" role="alert">{error}</p>}
    {moveError && <p className="feedback feedback--error" role="alert">Price moves weren't investigated: {moveError}</p>}
    {staleScans.length > 0 && <p className="feedback feedback--notice">Live news search failed, so these show the most recent earlier scan: {staleScans.join(", ")}.</p>}
    {stalePrices.length > 0 && <p className="feedback feedback--notice">Live prices were unavailable, so these show earlier prices: {stalePrices.join(", ")}.</p>}
  </>;
  const form = (onSubmit: () => void, actions: ReactNode) => (
    <WatchlistForm watchlist={watchlist} days={days} onWatchlist={setWatchlist} onDays={setDays} onSubmit={onSubmit}
      extra={<SearchSettingsPanel settings={settings} filters={filters} onSettings={setSettings} onFilters={setFilters} />}>
      {actions}
    </WatchlistForm>
  );
  const busy = loading !== null || !valid;
  // Clear only hides results in this tab; the server keeps its cache, so explaining again soon is instant and free.
  const hasResults = Boolean(scan || market || Object.keys(briefs).length);
  function clearResults() {
    setScan(null);
    setMarket(null);
    setBriefs({});
    setOpen(null);
    setMoveError("");
  }

  // Briefs shown in Event radar: current holdings and portfolio, inside the window, at or above the threshold.
  const windowStart = prices?.data.start_date ?? scan?.data.start_date ?? "";
  const moves = Object.values(briefs)
    .filter((brief) => (brief.ticker === null || tickers.includes(brief.ticker)) && brief.move_date >= windowStart
      && validThreshold && Math.abs(brief.change_pct) + 1e-10 >= threshold)
    .sort((left, right) => right.move_date.localeCompare(left.move_date) || Math.abs(right.change_pct) - Math.abs(left.change_pct));
  // A chart date opens Ask with the question filled in; nothing is searched until the user asks.
  function askAboutDay(ticker: string, fromDate: string, day: string) {
    const after = isoDay(new Date(Date.parse(day + "T00:00:00Z") + 86_400_000));
    const today = isoDay(new Date());
    onNavigate("ask", { ticker, from: fromDate, to: after > today ? today : after,
      q: `What happened to ${ticker} on ${formatDate(day)}, and why did the stock move?` });
  }

  let content: ReactNode;
  if (view === "ask") content = <AskPage key={window.location.search} settings={settingsPayload(settings)} />;
  else if (view === "alerts") {
    // Names make each alert search unambiguous; they come from the loaded prices when available.
    content = <AlertsPage holdings={tickers.map((ticker) => ({
      ticker, name: prices?.data.series.find((series) => series.ticker === ticker)?.name ?? null }))} />;
  }
  else if (view === "upcoming") {
    content = <Upcoming holdings={tickers.map((ticker) => ({
      ticker, name: prices?.data.series.find((series) => series.ticker === ticker)?.name ?? null }))} />;
  }
  else if (view === "discover") {
    content = <Discover discovery={discovery} loading={loading === "discover"} notice={error && notice} holdings={tickers}
      onSearch={discover} onAdd={addHolding} onPortfolio={() => onNavigate("portfolio")}
      onAsk={(ticker: string) => onNavigate("ask", { ticker })} />;
  }
  else if (view === "event") {
    // The event lives in the address, so the page survives a reload and can be shared.
    const params = new URLSearchParams(window.location.search);
    content = <EventPage key={window.location.search} ticker={params.get("ticker") ?? ""} date={params.get("date") ?? ""}
      headline={params.get("headline") ?? ""} category={(params.get("category") ?? "other") as EventCategory}
      settings={settingsPayload(settings)} onBack={() => onNavigate("radar")} />;
  }
  else if (view === "radar") {
    content = <Radar scan={scan?.data ?? null} rows={rows} filtered={filtered} open={open} onOpen={setOpen} notice={notice}
      onResearch={(row: Row) => onNavigate("event", { ticker: row.ticker, date: row.reported_date, headline: row.headline, category: row.category })}
      moves={moves} onResearchStory={(ticker: string, day: string, headline: string) =>
        onNavigate("event", { ticker, date: day, headline, category: "other" })}
      form={form(runScan, <button className="button button--primary" disabled={busy}>{loading === "scan" ? "Scanning…" : "Scan"}</button>)} />;
  } else {
    content = <Portfolio prices={prices?.data ?? null} rows={scan && scan.key === prices?.key ? rows : []}
      market={market && market.key === String(days) ? market.data : null}
      explained={Boolean(scan && scan.key === prices?.key)} notice={notice} settings={settingsPayload(settings)}
      thresholdText={thresholdText} onThreshold={setThresholdText} briefs={briefs}
      onOpenMove={(id: string) => { setOpen(`move-${id}`); onNavigate("radar"); }} onAsk={askAboutDay}
      onSelect={(row: Row) => { setOpen(row.key); onNavigate("radar"); }}
      form={form(loadPrices, <>
        <button className="button button--secondary" disabled={busy}>Show prices</button>
        <button className="button button--primary" type="button" disabled={busy} onClick={runScan}>
          {loading === "scan" ? "Searching…" : "Explain with Exa"}
        </button>
        {hasResults && (
          <button className="button button--secondary" type="button" disabled={loading !== null} onClick={clearResults}>Clear</button>
        )}
      </>)} />;
  }
  // Keyed by tab: a crash in one tab clears when you switch, while the shared results above survive.
  return <ErrorBoundary key={view}>{content}</ErrorBoundary>;
}

function App() {
  const params = new URLSearchParams(window.location.search);
  const id = params.get("run");
  const [view, setView] = useState<View>(readView);
  const [config, setConfig] = useState<Config | null>(null);
  const [failed, setFailed] = useState(false);

  // Tabs switch without reloading, so results stay in memory; the URL still reflects the tab.
  const navigate: Navigate = (next, query) => {
    const search = new URLSearchParams(next === "portfolio" ? {} : { view: next, ...query }).toString();
    window.history.pushState(null, "", search ? `/?${search}` : "/");
    setView(next);
  };
  useEffect(() => {
    const onBack = () => setView(readView());
    window.addEventListener("popstate", onBack);
    return () => window.removeEventListener("popstate", onBack);
  }, []);
  useEffect(() => {
    if (!id) api<Config>("config").then(setConfig).catch(() => setFailed(true));
  }, [id]);

  let content: ReactNode;
  if (id) content = <ResearchRun id={id} />;
  else if (failed) content = <p className="feedback feedback--error" role="alert">The research API is unavailable. Start the Python server and <a href="/">reload the page</a>.</p>;
  else if (!config) content = <p role="status">Loading…</p>;
  else content = <Workspace config={config} view={view} onNavigate={navigate} />;

  return <>
    <header className="site-header"><div className="workspace site-header__inner">
      <a className="brand" href="/">
        <span className="brand__mark" aria-hidden="true">
          <i className="brand__bar" />
          <i className="brand__bar brand__bar--middle" />
          <i className="brand__bar brand__bar--tall" />
        </span> Financial Research
      </a>
      <nav className="site-header__nav" aria-label="Sections">
        {VIEWS.map((item) => (
          <a key={item.id} href={item.id === "portfolio" ? "/" : `/?view=${item.id}`}
            aria-current={!id && (view === item.id || (view === "event" && item.id === "radar")) ? "page" : undefined}
            onClick={(event) => {
              if (id || event.metaKey || event.ctrlKey || event.shiftKey) return;
              event.preventDefault();
              navigate(item.id);
            }}>{item.label}</a>
        ))}
      </nav>
    </div></header>
    <main className="workspace workspace--content">
      <ErrorBoundary key={id ?? "workspace"}>{content}</ErrorBoundary>
    </main>
  </>;
}

createRoot(document.getElementById("root")!).render(<App />);
