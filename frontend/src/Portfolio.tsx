import type { ReactNode } from "react";
import type { MarketScan, SearchSettings, WatchlistPrices } from "./api";
import { PortfolioChart } from "./PortfolioChart";
import { PriceChart } from "./PriceChart";
import { flaggedMoves, MAX_MOVES, moveId, portfolioValues, searchCost, type PriceMove } from "./priceMoves";
import { formatDate, money, SAMPLE_SHARES, signed, type MoveFinding, type Row } from "./watchlist";

// What a diamond says on hover: the brief's summary, or why there isn't one.
function moveStatus(brief: MoveFinding | undefined): string {
  if (!brief) return "Click Explain with Exa to find out what happened.";
  if (brief.status === "failed") return "The news search for this move failed. Click Explain with Exa to try again.";
  const news = brief.news;
  if (brief.status === "none" || !news) return "Exa found no relevant news around this move. Click for details.";
  const text = news.summary?.text ?? news.events[0].headline;
  return `${text}${news.stale ? " (earlier result)" : ""} Click for sources.`;
}

function Summary({ prices, market, moveThreshold, onSelectMove, moveStatus }: {
  prices: WatchlistPrices; market: MarketScan | null; moveThreshold?: number;
  onSelectMove: (move: PriceMove) => void; moveStatus: (move: PriceMove) => string;
}) {
  const held = prices.series.filter((series) => SAMPLE_SHARES[series.ticker] && series.prices.length > 1);
  if (!held.length) return null;
  const holdings = held
    .map((series) => {
      const shares = SAMPLE_SHARES[series.ticker];
      return { ticker: series.ticker, value: shares * series.prices[series.prices.length - 1].close,
        start: shares * series.prices[0].close };
    })
    .sort((left, right) => right.value - left.value);
  const total = holdings.reduce((sum, holding) => sum + holding.value, 0);
  const start = holdings.reduce((sum, holding) => sum + holding.start, 0);
  const change = total - start;
  const values = portfolioValues(prices.series, SAMPLE_SHARES);
  return (
    <section className="portfolio-summary" aria-label="Sample portfolio">
      <div className="portfolio-summary__head">
        <div>
          <span className="portfolio-summary__tag">Sample portfolio · live prices</span>
          <p className="portfolio-summary__value">{money(total, "USD")}</p>
          <p className={`portfolio-summary__change move move--${Math.abs(change / start) < 0.01 ? "flat" : change > 0 ? "up" : "down"}`}>
            {money(change, "USD", { sign: true })} ({signed((change / start) * 100)}) since {formatDate(prices.start_date)}
          </p>
        </div>
        <p className="portfolio-summary__weights">
          {holdings.map((holding) => `${holding.ticker} ${((holding.value / total) * 100).toFixed(0)}%`).join(" · ")}
        </p>
      </div>
      <PortfolioChart values={values} benchmark={market?.benchmark ?? []} events={market?.events ?? []} moveThreshold={moveThreshold}
        onSelectMove={onSelectMove} moveStatus={moveStatus} />
    </section>
  );
}

interface Props {
  form: ReactNode;
  notice: ReactNode;
  prices: WatchlistPrices | null;
  market: MarketScan | null;
  rows: Row[];
  explained: boolean;
  settings: SearchSettings;
  thresholdText: string;
  onThreshold: (text: string) => void;
  briefs: Record<string, MoveFinding>;
  onOpenMove: (id: string) => void;
  onAsk: (ticker: string, fromDate: string, day: string) => void;
  onSelect: (row: Row) => void;
}

export function Portfolio({ form, notice, prices, market, rows, explained, settings, thresholdText, onThreshold, briefs,
  onOpenMove, onAsk, onSelect }: Props) {
  const threshold = Number(thresholdText);
  const validThreshold = Number.isFinite(threshold) && threshold > 0;
  const moveThreshold = validThreshold ? threshold : undefined;
  const flagged = validThreshold && prices ? flaggedMoves(prices.series, SAMPLE_SHARES, threshold, Infinity) : [];
  const onPortfolio = flagged.filter((move) => move.ticker === null).length;
  const searches = Math.min(flagged.length, MAX_MOVES);
  const cost = searches * searchCost(settings.num_results);

  // A diamond opens its brief in Event radar; before Explain with Exa there is nothing to open.
  const handlers = (ticker: string | null) => ({
    moveStatus: (move: PriceMove) => moveStatus(briefs[moveId(ticker, move.from_date, move.date)]),
    onSelectMove: (move: PriceMove) => {
      const id = moveId(ticker, move.from_date, move.date);
      if (briefs[id]) onOpenMove(id);
    },
  });

  return (
    <>
      <section className="page-intro radar-intro">
        <h1 className="page-intro__title">Your portfolio<span className="page-intro__accent">.</span></h1>
        <p className="page-intro__description">
          How your holdings moved, and what moved them.
        </p>
      </section>
      {form}
      {notice}
      <section className="move-controls" aria-label="Significant price movements">
        <label className="move-controls__field" htmlFor="move-threshold">
          Daily move threshold (%)
          <input id="move-threshold" className="form-field__input move-controls__input" type="number" min="0.1" step="0.1"
            value={thresholdText} onChange={(event) => onThreshold(event.target.value)} aria-invalid={!validThreshold}
            aria-describedby="move-threshold-hint" />
        </label>
        <p id="move-threshold-hint" className="move-controls__hint">
          {validThreshold ? <>
            <strong>{flagged.length} {flagged.length === 1 ? "move" : "moves"}</strong> at or above {threshold}% in either direction
            {onPortfolio > 0 && ` (${onPortfolio} on the whole portfolio)`}.
            {" "}<span className="move-controls__symbol" aria-hidden="true" /> Diamonds mark price moves; colored dots mark news.
            {searches > 0 && <> Explain with Exa also looks up what happened on {flagged.length > MAX_MOVES ? `the ${MAX_MOVES} largest`
              : searches === 1 ? "it" : "each"}: up to {searches} {searches === 1 ? "search" : "searches"}, about
              ${cost.toFixed(cost < 0.1 ? 3 : 2)}; repeats within 12 hours are free.</>}
            {" "}Changing this threshold makes no Exa requests.
          </> : "Enter a positive percentage to flag significant moves."}
        </p>
      </section>
      {prices && <Summary prices={prices} market={market} moveThreshold={moveThreshold} {...handlers(null)} />}
      {explained && (
        <p className="radar-summary">
          {rows.length} events found by Exa · each dot marks when the news came out · Prices by Yahoo Finance
        </p>
      )}
      {prices && (
        <div className="portfolio-grid">
          {prices.series.map((series) => (
            <PriceChart key={series.ticker} series={series} onSelect={onSelect} shares={SAMPLE_SHARES[series.ticker]}
              events={rows.filter((row) => row.ticker === series.ticker)} moveThreshold={moveThreshold} {...handlers(series.ticker)}
              onAsk={(fromDate, day) => onAsk(series.ticker, fromDate, day)} />
          ))}
        </div>
      )}
    </>
  );
}
