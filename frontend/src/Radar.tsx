import { useEffect, type ReactNode } from "react";
import type { Citation, WatchlistScan } from "./api";
import { moveId } from "./priceMoves";
import { describeSettings } from "./SearchSettings";
import { formatDate, formatTime, host, moveLabel, signed, type MoveFinding, type Row } from "./watchlist";

function briefSources(brief: MoveFinding): Citation[] {
  const all = [...(brief.news?.summary?.sources ?? []), ...(brief.news?.events.flatMap((item) => item.sources) ?? [])];
  return all.filter((source, index) => all.findIndex((other) => other.url === source.url) === index);
}

function briefLabel(brief: MoveFinding): string {
  if (brief.status === "failed") return "The news search failed";
  const news = brief.news;
  if (brief.status === "none" || !news) return "Exa found no relevant news around this move";
  return news.summary?.text ?? news.events[0].headline;
}

function MoveDetail({ brief, onResearchStory }: { brief: MoveFinding; onResearchStory: (ticker: string, day: string, headline: string) => void }) {
  const news = brief.news;
  const top = news?.events[0];
  return (
    <div className="radar-detail">
      {brief.status === "failed" || !news ? (
        <p className="radar-detail__why">{brief.error ?? "The news search failed."} Click Explain with Exa to try again.</p>
      ) : news.events.length === 0 ? (
        <p className="radar-detail__why">Exa searched the news in this window and found nothing it could cite about this move.</p>
      ) : (
        <ul className="move-brief__items">
          {news.events.map((item) => (
            <li key={`${item.reported_date}-${item.headline}`}>
              <strong>{formatDate(item.reported_date)} · {item.headline}</strong>
              {item.relevance && <p>{item.relevance}</p>}
              <p className="radar-sources">
                {item.sources.map((source) => (
                  <a key={source.url} href={source.url} target="_blank" rel="noreferrer" title={source.title}>{host(source.url)}</a>
                ))}
                {item.confidence && <span>{item.confidence} confidence</span>}
              </p>
            </li>
          ))}
        </ul>
      )}
      {news && (
        <p className="radar-hint">
          {brief.ticker ?? "The portfolio"} moved {signed(brief.change_pct)} from the {formatDate(brief.from_date)} close to
          the {formatDate(brief.move_date)} close. News from {formatDate(news.searched_from)} – {formatDate(news.searched_to)},
          searched {formatTime(news.searched_at)}{news.stale && "; the live search failed, so this is the earlier result"}.
          {" "}News near a move doesn't prove it caused it.
        </p>
      )}
      {brief.ticker && top && (
        <div className="radar-detail__footer">
          <span />
          <button className="button button--primary" type="button"
            onClick={() => onResearchStory(brief.ticker!, top.reported_date, top.headline)}>Research the top story</button>
        </div>
      )}
    </div>
  );
}

function Detail({ row, onResearch }: { row: Row; onResearch: () => void }) {
  const reaction = row.reaction;
  return (
    <div className="radar-detail">
      <p className="radar-detail__why">{row.why_it_matters}</p>
      {reaction && (
        <p className="radar-detail__reaction">
          {row.ticker} moved {signed(reaction.stock_pct)} from the {formatDate(reaction.from_date)} close to
          the {formatDate(reaction.to_date)} close
          {reaction.benchmark_pct !== null && `; the S&P 500 (SPY) moved ${signed(reaction.benchmark_pct)}`}.
          {" "}Events close together share this window.
        </p>
      )}
      <ul className="radar-detail__sources">
        {row.sources.map((source) => (
          <li key={source.url}>
            <a href={source.url} target="_blank" rel="noreferrer">{source.title}</a>
            <span className="radar-detail__host">{host(source.url)}</span>
          </li>
        ))}
      </ul>
      <div className="radar-detail__footer">
        {row.confidence && <span className="radar-detail__confidence">Exa grounding confidence: {row.confidence}</span>}
        <button className="button button--primary" type="button" onClick={onResearch}>Research this event</button>
      </div>
    </div>
  );
}

type Item =
  | { kind: "move"; key: string; date: string; ticker: string; brief: MoveFinding }
  | { kind: "event"; key: string; date: string; ticker: string; row: Row };

function Sources({ sources }: { sources: Citation[] }) {
  return (
    <td className="radar-sources">
      {sources.slice(0, 2).map((source) => (
        <a key={source.url} href={source.url} target="_blank" rel="noreferrer">{host(source.url)}</a>
      ))}
      {sources.length > 2 && <span>+{sources.length - 2}</span>}
    </td>
  );
}

function EventRow({ row, open, onOpen, onResearch }: {
  row: Row; open: boolean; onOpen: (key: string | null) => void; onResearch: (row: Row) => void;
}) {
  const move = moveLabel(row);
  return (
    <>
      <tr id={`event-${row.key}`} className={open ? "radar-row radar-row--open" : "radar-row"}>
        <td className="radar-date">{formatDate(row.reported_date)}</td>
        <td className="radar-company"><strong>{row.ticker}</strong><span>{row.name}</span></td>
        <td>
          <button className="radar-toggle" type="button" aria-expanded={open} onClick={() => onOpen(open ? null : row.key)}>
            <span className={`category category--${row.category}`}>{row.category}</span>
            <span className="radar-headline">{row.headline}</span>
            {row.scheduled_date && (
              <span className={row.upcoming ? "scheduled scheduled--upcoming" : "scheduled"}>
                {row.upcoming ? "Upcoming" : "Scheduled"} · {formatDate(row.scheduled_date)}
              </span>
            )}
          </button>
        </td>
        <td><span className={`move move--${move.tone}`}>{move.text}</span></td>
        <Sources sources={row.sources} />
      </tr>
      {open && (
        <tr className="radar-detail-row">
          <td colSpan={5}><Detail row={row} onResearch={() => onResearch(row)} /></td>
        </tr>
      )}
    </>
  );
}

function MoveRow({ brief, id, open, onOpen, onResearchStory }: {
  brief: MoveFinding; id: string; open: boolean; onOpen: (key: string | null) => void;
  onResearchStory: (ticker: string, day: string, headline: string) => void;
}) {
  return (
    <>
      <tr id={`event-${id}`} className={open ? "radar-row radar-row--open" : "radar-row"}>
        <td className="radar-date">{formatDate(brief.move_date)}</td>
        <td className="radar-company">
          <strong>{brief.ticker ?? "Portfolio"}</strong><span>{brief.ticker ? brief.name : "Market-wide news"}</span>
        </td>
        <td>
          <button className="radar-toggle" type="button" aria-expanded={open} onClick={() => onOpen(open ? null : id)}>
            <span className={`category category--move${brief.status === "found" ? "" : " category--quiet"}`}>
              {brief.status === "found" ? "price move" : brief.status === "none" ? "no news" : "failed"}
            </span>
            <span className="radar-headline">{briefLabel(brief)}</span>
          </button>
        </td>
        <td><span className={`move move--${brief.change_pct > 0 ? "up" : "down"}`}>{signed(brief.change_pct)}</span></td>
        <Sources sources={briefSources(brief)} />
      </tr>
      {open && (
        <tr className="radar-detail-row">
          <td colSpan={5}><MoveDetail brief={brief} onResearchStory={onResearchStory} /></td>
        </tr>
      )}
    </>
  );
}

interface Props {
  form: ReactNode;
  notice: ReactNode;
  scan: WatchlistScan | null;
  rows: Row[];
  filtered: boolean;
  open: string | null;
  onOpen: (key: string | null) => void;
  onResearch: (row: Row) => void;
  moves: MoveFinding[];
  onResearchStory: (ticker: string, day: string, headline: string) => void;
}

export function Radar({ form, notice, scan, rows, filtered, open, onOpen, onResearch, moves, onResearchStory }: Props) {
  // Arriving from a chart dot opens that row; bring it into view.
  useEffect(() => {
    if (open) document.getElementById(`event-${open}`)?.scrollIntoView({ block: "center" });
  }, [open]);

  // News and price moves share one table, newest first; on the same day, a move sits above its company's news.
  const items: Item[] = [
    ...moves.map((brief) => ({ kind: "move" as const, key: `move-${moveId(brief.ticker, brief.from_date, brief.move_date)}`,
      date: brief.move_date, ticker: brief.ticker ?? "", brief })),
    ...rows.map((row) => ({ kind: "event" as const, key: row.key, date: row.reported_date, ticker: row.ticker, row })),
  ].sort((left, right) => right.date.localeCompare(left.date) || left.ticker.localeCompare(right.ticker)
    || (left.kind === right.kind ? 0 : left.kind === "move" ? -1 : 1));
  const failures = scan?.companies.filter((company) => company.error) ?? [];
  // Cached scans show when they ran: one scan per company per day, shared by every visitor.
  const scannedAt = (scan?.companies ?? []).map((company) => company.scanned_at).filter(Boolean).sort()[0];

  return (
    <>
      <section className="page-intro radar-intro">
        <h1 className="page-intro__title">Event radar<span className="page-intro__accent">.</span></h1>
        <p className="page-intro__description">
          Material news across your holdings, a source for every event, and how the stock reacted.
        </p>
      </section>
      {form}
      {notice}

      {(scan || moves.length > 0) && (
        <section aria-label="Scan results">
          <p className="radar-summary">
            {rows.length} events{filtered ? " shown (filters on)" : ""}
            {moves.length > 0 && ` and ${moves.length} significant price ${moves.length === 1 ? "move" : "moves"}`}
            {scan && <>
              {" "}across {scan.companies.length - failures.length} companies · {formatDate(scan.start_date)} – {formatDate(scan.end_date)}
              {scannedAt && ` · scanned ${formatTime(scannedAt)}`}
            </>}
            {" "}· Search by Exa · Prices by Yahoo Finance
          </p>
          {scan && describeSettings(scan.settings) && <p className="radar-hint">Searched with {describeSettings(scan.settings)}.</p>}
          {failures.map((company) => (
            <p className="feedback feedback--error" key={company.ticker}>{company.ticker}: {company.error}</p>
          ))}
          {items.length === 0 ? <p className="feedback feedback--notice">No material events found in this window.</p> : (
            <div className="radar-table-wrap">
              <table className="radar-table">
                <thead>
                  <tr><th>Date</th><th>Company</th><th>Event</th><th>Move</th><th>Sources</th></tr>
                </thead>
                <tbody>
                  {items.map((item) => item.kind === "move"
                    ? <MoveRow key={item.key} brief={item.brief} id={item.key} open={open === item.key} onOpen={onOpen}
                        onResearchStory={onResearchStory} />
                    : <EventRow key={item.key} row={item.row} open={open === item.key} onOpen={onOpen} onResearch={onResearch} />)}
                </tbody>
              </table>
            </div>
          )}
          <p className="radar-hint">
            Move: for news, the close before it came out to the first close after it, minus the S&P 500 (SPY) over the same days.
            {moves.length > 0 && " For a price move, the change between two consecutive closes."}
          </p>
        </section>
      )}
    </>
  );
}
