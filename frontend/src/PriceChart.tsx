import { useState, type MouseEvent, type PointerEvent } from "react";
import type { PriceSeries } from "./api";
import { detectPriceMoves, type PriceMove } from "./priceMoves";
import { count, formatDate, host, money, moveLabel, positionImpact, signed, type Row } from "./watchlist";

const WIDTH = 320;
const HEIGHT = 130;
const PAD = { top: 14, right: 10, bottom: 20, left: 10 };

interface Props {
  series: PriceSeries;
  events: Row[];
  shares?: number;
  moveThreshold?: number;
  onSelectMove?: (move: PriceMove) => void;
  moveStatus?: (move: PriceMove) => string;
  // Clicking a day pins it and offers to ask about it; the caller opens Ask with the question filled in.
  onAsk?: (fromDate: string, day: string) => void;
  onSelect: (row: Row) => void;
  // Replaces the default caption, e.g. on a page where dots don't link anywhere.
  hint?: string;
  // Says what the header's change measures, e.g. "since 5 Nov", where it isn't obvious.
  changeLabel?: string;
}

export function PriceChart({ series, events, shares, moveThreshold, onSelectMove, moveStatus, onAsk, onSelect, hint, changeLabel }: Props) {
  const [active, setActive] = useState<Row | null>(null);
  const [hovered, setHovered] = useState<number | null>(null);
  const [pinned, setPinned] = useState<number | null>(null);
  const [moveDate, setMoveDate] = useState<string | null>(null);
  const points = series.prices;

  if (series.error || points.length < 2) {
    return (
      <article className="chart-card">
        <header className="chart-card__header"><strong>{series.ticker}</strong></header>
        <p className="chart-card__error">{series.error ?? "Not enough prices to draw a chart."}</p>
      </article>
    );
  }

  const closes = points.map((point) => point.close);
  const low = Math.min(...closes);
  const high = Math.max(...closes);
  // Trading days are evenly spaced, so weekends and holidays leave no flat gaps.
  const x = (index: number) => PAD.left + (index * (WIDTH - PAD.left - PAD.right)) / (points.length - 1);
  const y = (close: number) => PAD.top + ((high - close) / (high - low || 1)) * (HEIGHT - PAD.top - PAD.bottom);
  const line = points.map((point, index) => `${index ? "L" : "M"}${x(index).toFixed(1)},${y(point.close).toFixed(1)}`).join("");
  const area = `${line}L${x(points.length - 1).toFixed(1)},${HEIGHT - PAD.bottom}L${x(0).toFixed(1)},${HEIGHT - PAD.bottom}Z`;

  const moves = moveThreshold === undefined ? [] : detectPriceMoves(points, moveThreshold);
  const activeMove = moves.find((move) => move.date === moveDate);
  // Reserve the line itself for a movement diamond; news dots stack above it.
  const stacked = new Map<number, number>(moves.map((move) => [move.index, 1]));
  // News on a weekend or after the last close sits on the next available session.
  const dots = events.flatMap((row) => {
    let index = points.findIndex((point) => point.date >= row.reported_date);
    if (index === -1) index = points.length - 1;
    const level = stacked.get(index) ?? 0;
    stacked.set(index, level + 1);
    return [{ row, cx: x(index), cy: Math.max(PAD.top - 6, y(points[index].close) - level * 11) }];
  });

  // Map the pointer to the nearest trading day; dots sit above this layer, so they win.
  function dayAt(event: PointerEvent<SVGRectElement> | MouseEvent<SVGRectElement>) {
    const box = event.currentTarget.ownerSVGElement!.getBoundingClientRect();
    const position = ((event.clientX - box.left) / box.width) * WIDTH;
    const index = Math.round(((position - PAD.left) / (WIDTH - PAD.left - PAD.right)) * (points.length - 1));
    return Math.max(0, Math.min(points.length - 1, index));
  }

  function trace(event: PointerEvent<SVGRectElement>) {
    setHovered(dayAt(event));
    setActive(null);
    setMoveDate(null);
  }

  const change = series.change_pct ?? 0;
  const last = points[points.length - 1];
  const point = hovered === null ? null : points[hovered];
  const marked = hovered ?? (onAsk ? pinned : null);
  const pinnedPoint = onAsk && pinned !== null ? points[pinned] : null;
  const dayChange = (index: number) => index > 0 ? signed((points[index].close / points[index - 1].close - 1) * 100) : null;
  const impact = active && shares ? positionImpact(active, points, shares) : null;
  return (
    <article className="chart-card">
      <header className="chart-card__header">
        <div><strong>{series.ticker}</strong><span>{series.name}</span></div>
        <div className="chart-card__stats">
          <span className={`move move--${Math.abs(change) < 1 ? "flat" : change > 0 ? "up" : "down"}`}>
            {signed(change)}{changeLabel && ` ${changeLabel}`}
          </span>
          <span>{last.close.toFixed(2)} {series.currency ?? ""}</span>
          {shares && <span>{shares} shares · {money(shares * last.close, series.currency)}</span>}
        </div>
      </header>
      <svg className="chart-svg" viewBox={`0 0 ${WIDTH} ${HEIGHT}`} role="img" onPointerLeave={() => setHovered(null)}
        aria-label={`${series.ticker} closing prices from ${formatDate(points[0].date)} to ${formatDate(last.date)}`}>
        <path className="chart-area" d={area} />
        <path className="chart-line" d={line} />
        <text className="chart-axis" x={PAD.left} y={HEIGHT - 5}>{formatDate(points[0].date)}</text>
        <text className="chart-axis" x={WIDTH - PAD.right} y={HEIGHT - 5} textAnchor="end">{formatDate(last.date)}</text>
        {marked !== null && (
          <g className="chart-hover" aria-hidden="true">
            <line x1={x(marked)} x2={x(marked)} y1={PAD.top - 6} y2={HEIGHT - PAD.bottom} />
            <circle cx={x(marked)} cy={y(points[marked].close)} r={3.5} />
          </g>
        )}
        <rect className="chart-trace" x={0} y={0} width={WIDTH} height={HEIGHT - PAD.bottom}
          onPointerMove={trace} onPointerDown={trace} onClick={(event) => setPinned(dayAt(event))} />
        {moves.map((move) => (
          <rect key={move.date} x={x(move.index) - 4} y={y(move.to_close) - 4} width={8} height={8}
            transform={`rotate(45 ${x(move.index)} ${y(move.to_close)})`}
            className={`price-move${moveDate === move.date ? " price-move--active" : ""}`} tabIndex={0} role="button"
            aria-label={`${formatDate(move.date)}: ${signed(move.change_pct)} price move. ${moveStatus?.(move) ?? "Select to investigate."}`}
            onClick={() => onSelectMove?.(move)}
            onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); onSelectMove?.(move); } }}
            onPointerEnter={() => { setMoveDate(move.date); setActive(null); setHovered(null); }}
            onPointerDown={() => { setMoveDate(move.date); setActive(null); setHovered(null); }}
            onFocus={() => { setMoveDate(move.date); setActive(null); setHovered(null); }}>
            <title>{`${signed(move.change_pct)} on ${formatDate(move.date)}. ${moveStatus?.(move) ?? ""}`}</title>
          </rect>
        ))}
        {dots.map(({ row, cx, cy }) => (
          <circle key={row.key} className={`dot dot--${row.category}${active?.key === row.key ? " dot--active" : ""}`}
            cx={cx} cy={cy} r={5} tabIndex={0} role="button" aria-label={`${formatDate(row.reported_date)}: ${row.headline}`}
            onPointerEnter={() => { setActive(row); setHovered(null); setMoveDate(null); }}
            onFocus={() => { setActive(row); setHovered(null); setMoveDate(null); }}
            onClick={() => onSelect(row)}
            onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); onSelect(row); } }}>
            {/* The caption has three lines; the full headline is always one hover away. */}
            <title>{`${formatDate(row.reported_date)}: ${row.headline}`}</title>
          </circle>
        ))}
      </svg>
      <p className="chart-caption" aria-live="polite">
        {activeMove ? (
          <><strong>{signed(activeMove.change_pct)}</strong> on {formatDate(activeMove.date)} ·{" "}
            {moveStatus?.(activeMove) ?? `Close-to-close from ${formatDate(activeMove.from_date)}.`}</>
        ) : active ? (
          <>
            {/* Numbers first, headline last: a long headline is what gets cut, not the move. */}
            <span className={`category category--${active.category}`}>{active.category}</span>
            {formatDate(active.reported_date)}
            {active.reaction && <> · <span className={`move move--${moveLabel(active).tone}`}>{moveLabel(active).text}</span></>}
            {impact !== null && (
              <span className={`move move--${Math.abs(impact) < 1 ? "flat" : impact > 0 ? "up" : "down"}`}>
                {" "}· {money(impact, series.currency, { sign: true, digits: 0 })} on your position
              </span>
            )}
            {active.sources[0] && <span className="chart-caption__source"> · {host(active.sources[0].url)}</span>}
            {" "}· {active.headline}
          </>
        ) : point ? (
          <>
            <strong>{formatDate(point.date)}</strong> · {point.close.toFixed(2)} {series.currency ?? ""} ·{" "}
            {signed((point.close / points[0].close - 1) * 100)} since {formatDate(points[0].date)}
            {onAsk && " · click to ask about this day"}
          </>
        ) : pinnedPoint && pinned !== null ? (
          <>
            <strong>{formatDate(pinnedPoint.date)}</strong> · {pinnedPoint.close.toFixed(2)} {series.currency ?? ""}
            {dayChange(pinned) && ` · ${dayChange(pinned)} on the day`} ·{" "}
            <button className="chart-caption__ask" type="button"
              onClick={() => onAsk!(points[Math.max(0, pinned - 1)].date, pinnedPoint.date)}>Ask about this day →</button>
          </>
        ) : hint ?? (moves.length ? `${count(moves.length, "significant move")} (diamonds) · ${count(events.length, "news event")} (dots). Hover a diamond for what happened.`
          : events.length ? `${count(events.length, "event")}. Hover a dot to read it, click to open it in Event radar.`
          : "Hover the chart to see each day's close.")}
      </p>
    </article>
  );
}
