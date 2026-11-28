import { useEffect, useState, type ReactNode } from "react";
import type { MarketScan, WatchlistPrices } from "./api";
import { PortfolioChart } from "./PortfolioChart";
import { PriceChart } from "./PriceChart";
import { detectPriceMoves } from "./priceMoves";
import { formatDate, money, readStored, SAMPLE_SHARES, signed, writeStored, type Row } from "./watchlist";

const local = () => localStorage;

function Summary({ prices, market, moveThreshold }: { prices: WatchlistPrices; market: MarketScan | null; moveThreshold?: number }) {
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
  // The portfolio's value on each day every holding traded.
  const books = held.map((series) => ({
    shares: SAMPLE_SHARES[series.ticker], closes: new Map(series.prices.map((point) => [point.date, point.close])),
  }));
  const values = held[0].prices.map((point) => point.date)
    .filter((day) => books.every((book) => book.closes.has(day)))
    .map((day) => ({ date: day, value: books.reduce((sum, book) => sum + book.shares * book.closes.get(day)!, 0) }));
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
      <PortfolioChart values={values} benchmark={market?.benchmark ?? []} events={market?.events ?? []} moveThreshold={moveThreshold} />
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
  onSelect: (row: Row) => void;
}

export function Portfolio({ form, notice, prices, market, rows, explained, onSelect }: Props) {
  const [thresholdText, setThresholdText] = useState(() => String(readStored(local, "price-move-threshold", 5)));
  const threshold = Number(thresholdText);
  const validThreshold = Number.isFinite(threshold) && threshold > 0;
  const moveThreshold = validThreshold ? threshold : undefined;
  const moveCount = validThreshold ? (prices?.series ?? []).reduce((count, series) =>
    count + detectPriceMoves(series.prices, threshold).length, 0) : 0;

  // This preference only reselects markers from loaded prices; it never starts a search.
  useEffect(() => {
    if (validThreshold) writeStored(local, "price-move-threshold", threshold);
  }, [threshold, validThreshold]);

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
            value={thresholdText} onChange={(event) => setThresholdText(event.target.value)} aria-invalid={!validThreshold}
            aria-describedby="move-threshold-hint" />
        </label>
        <p id="move-threshold-hint" className="move-controls__hint">
          {validThreshold ? <>
            <strong>{moveCount} holding {moveCount === 1 ? "move" : "moves"}</strong> at or above {threshold}% in either direction.
            {" "}<span className="move-controls__symbol" aria-hidden="true" /> Diamonds mark price moves; colored dots mark news.
            Changing this threshold makes no Exa requests.
          </> : "Enter a positive percentage to flag significant moves."}
        </p>
      </section>
      {prices && <Summary prices={prices} market={market} moveThreshold={moveThreshold} />}
      {explained && (
        <p className="radar-summary">
          {rows.length} events found by Exa · each dot marks when the news came out · Prices by Yahoo Finance
        </p>
      )}
      {prices && (
        <div className="portfolio-grid">
          {prices.series.map((series) => (
            <PriceChart key={series.ticker} series={series} onSelect={onSelect} shares={SAMPLE_SHARES[series.ticker]}
              events={rows.filter((row) => row.ticker === series.ticker)} moveThreshold={moveThreshold} />
          ))}
        </div>
      )}
    </>
  );
}
