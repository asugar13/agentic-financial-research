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
