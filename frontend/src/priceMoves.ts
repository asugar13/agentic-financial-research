export interface PriceMove {
  index: number;
  date: string;
  from_date: string;
  from_close: number;
  to_close: number;
  change_pct: number;
}

// Use consecutive available closes; weekends and missing prices are never filled.
// This only detects movements. It doesn't make requests or infer a news cause.
export function detectPriceMoves(points: readonly { date: string; close: number }[], thresholdPct: number): PriceMove[] {
  if (!Number.isFinite(thresholdPct) || thresholdPct <= 0) return [];

  const moves: PriceMove[] = [];
  for (let index = 1; index < points.length; index++) {
    const previous = points[index - 1];
    const current = points[index];
    if (!Number.isFinite(previous.close) || !Number.isFinite(current.close) || previous.close <= 0 || current.close <= 0) continue;

    const change = ((current.close - previous.close) / previous.close) * 100;
    // An exact boundary can land a tiny fraction below it in floating-point arithmetic.
    if (Math.abs(change) + 1e-10 < thresholdPct) continue;
    moves.push({ index, date: current.date, from_date: previous.date,
      from_close: previous.close, to_close: current.close, change_pct: change });
  }
  return moves;
}

export interface MoveTarget {
  ticker: string | null; // null for the whole portfolio
  name: string | null;
  from_date: string;
  move_date: string;
  change_pct: number;
}

// The API investigates at most this many moves per click; the largest go first.
export const MAX_MOVES = 30;
export const searchCost = (numResults: number) => (numResults > 10 ? 0.022 : 0.007);
export const moveId = (ticker: string | null, fromDate: string, moveDate: string) =>
  `${ticker ?? "PORTFOLIO"}|${fromDate}|${moveDate}`;

interface Series { ticker: string; name: string | null; prices: readonly { date: string; close: number }[] }

// The portfolio's value on each day every holding traded.
export function portfolioValues(series: readonly Series[], shares: Record<string, number>): { date: string; value: number }[] {
  const held = series.filter((item) => shares[item.ticker] && item.prices.length > 1);
  if (!held.length) return [];
  const books = held.map((item) => ({
    shares: shares[item.ticker], closes: new Map(item.prices.map((point) => [point.date, point.close])),
  }));
  return held[0].prices.map((point) => point.date)
    .filter((day) => books.every((book) => book.closes.has(day)))
    .map((day) => ({ date: day, value: books.reduce((sum, book) => sum + book.shares * book.closes.get(day)!, 0) }));
}

// Every stock and portfolio move at or above the threshold, largest first, capped at what one click investigates.
export function flaggedMoves(series: readonly Series[], shares: Record<string, number>, thresholdPct: number,
  limit = MAX_MOVES): MoveTarget[] {
  const target = (ticker: string | null, name: string | null) => (move: PriceMove): MoveTarget =>
    ({ ticker, name, from_date: move.from_date, move_date: move.date, change_pct: move.change_pct });
  const portfolio = detectPriceMoves(portfolioValues(series, shares).map((point) => ({ date: point.date, close: point.value })),
    thresholdPct).map(target(null, null));
  const stocks = series.flatMap((item) => detectPriceMoves(item.prices, thresholdPct).map(target(item.ticker, item.name)));
  return [...portfolio, ...stocks].sort((left, right) => Math.abs(right.change_pct) - Math.abs(left.change_pct)).slice(0, limit);
}
