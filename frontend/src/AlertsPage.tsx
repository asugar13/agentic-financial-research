import { useEffect, useState } from "react";
import { api, type AlertRun, type AlertStatus } from "./api";
import { formatDate, formatTime, host } from "./watchlist";

const SEARCH_COST = 0.007;
const json = { "Content-Type": "application/json" };

function RunCard({ run, open, onToggle }: { run: AlertRun; open: boolean; onToggle: () => void }) {
  const emailed = run.stories.filter((story) => story.decision === "emailed").length;
  return (
    <article className="alert-run">
      <button className="alert-run__head" type="button" aria-expanded={open} onClick={onToggle}>
        <span><strong>{formatTime(run.checked_at)}</strong> · {run.trigger === "schedule" ? "scheduled" : "manual"} check of
          {" "}{run.holdings.join(", ")} · {run.stories.length} {run.stories.length === 1 ? "story" : "stories"} read ·
          {" "}<strong>{emailed} emailed</strong></span>
        {run.email && <span className="alert-run__subject">{run.email.subject}</span>}
      </button>
      {open && (
        <div className="alert-run__body">
          {run.errors.map((error) => <p className="feedback feedback--error" key={error}>{error}</p>)}
          {run.email && (
            <>
              <p className="radar-hint">
                {run.email.delivery === "ses"
                  ? run.email.error ?? `Sent to ${run.email.recipient} through Amazon SES.`
                  : "Preview: email sending isn't set up on this server, so the email was saved here instead."}
              </p>
              <iframe className="alert-run__preview" title={`Email: ${run.email.subject}`} src={`/api/alerts/emails/${run.email.id}`}
                sandbox="allow-popups allow-popups-to-escape-sandbox" />
            </>
          )}
          {run.stories.length === 0 ? <p className="radar-hint">Exa found no new cited news for these holdings.</p> : (
            <div className="radar-table-wrap">
              <table className="radar-table">
                <thead><tr><th>Decision</th><th>Company</th><th>Story</th><th>Materiality</th><th>Why</th></tr></thead>
                <tbody>
                  {run.stories.map((story) => (
                    <tr key={`${story.ticker}-${story.headline}`} className="radar-row">
                      <td><span className={`category category--move${story.decision === "emailed" ? "" : " category--quiet"}`}>
                        {story.decision}</span></td>
                      <td className="radar-company"><strong>{story.ticker}</strong><span>{formatDate(story.reported_date)}</span></td>
                      <td>
                        <span className="radar-headline">{story.headline}</span>
                        <p className="alert-run__why">{story.why_it_matters}</p>
                        <p className="radar-sources">
                          {story.sources.slice(0, 2).map((source) => (
                            <a key={source.url} href={source.url} target="_blank" rel="noreferrer">{host(source.url)}</a>
                          ))}
                        </p>
                      </td>
                      <td>{story.materiality}</td>
                      <td className="alert-run__reason">{story.reason}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </article>
  );
}

export function AlertsPage({ holdings }: { holdings: { ticker: string; name: string | null }[] }) {
  const [state, setState] = useState<AlertStatus | null>(null);
  const [busy, setBusy] = useState<"save" | "check" | null>(null);
  const [error, setError] = useState("");
  const [open, setOpen] = useState<string | null>(null);

  useEffect(() => {
    api<AlertStatus>("alerts").then((loaded) => { setState(loaded); setOpen(loaded.runs[0]?.id ?? null); })
      .catch((reason) => setError(reason instanceof Error ? reason.message : "Alerts could not be loaded."));
  }, []);

  const settings = state?.settings;
  const watched = settings?.holdings.map((holding) => holding.ticker) ?? [];
  const current = holdings.map((holding) => holding.ticker);
  const changed = watched.join(",") !== current.join(",");

  async function save(enabled: boolean) {
    const saved = await api<AlertStatus>("alerts/settings", { method: "PUT", headers: json, body: JSON.stringify({ enabled, holdings }) });
    setState(saved);
    return saved;
  }

  async function act(kind: "save" | "check", work: () => Promise<void>) {
    setBusy(kind);
    setError("");
    try {
      await work();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "That didn't work. Try again.");
    } finally {
      setBusy(null);
    }
  }

  // Check now always covers the current holdings; it costs one Exa search per holding.
  const checkNow = () => act("check", async () => {
    if (changed) await save(settings?.enabled ?? false);
    const run = await api<AlertRun>("alerts/check", { method: "POST" });
    setState(await api<AlertStatus>("alerts"));
    setOpen(run.id);
  });

  const cost = current.length * SEARCH_COST;
  let schedule = "Automatic checks are off on this server, so use Check now.";
  if (state?.interval_minutes) {
    schedule = settings?.enabled
      ? `Checks every ${state.interval_minutes} minutes${state.next_check_at ? `; next at ${formatTime(state.next_check_at)}` : ""}.`
      : `Turn alerts on to check every ${state.interval_minutes} minutes.`;
  }
  const delivery = state?.delivery === "ses"
    ? `Emails go to ${state.recipient} through Amazon SES.`
    : "Email sending isn't set up on this server, so each email is saved as a preview below.";

  return (
    <>
      <section className="page-intro radar-intro">
        <h1 className="page-intro__title">Alerts<span className="page-intro__accent">.</span></h1>
        <p className="page-intro__description">
          An email when Exa finds material news about a stock you hold, so you hear it from your broker first.
        </p>
      </section>
      {error && <p className="feedback feedback--error" role="alert">{error}</p>}
      {!state && !error && <p className="radar-status" role="status">Loading alerts…</p>}
      {state && settings && (
        <section className="alerts-card" aria-label="Alert settings">
          <div className="alerts-card__row">
            <div>
              <p className="alerts-card__state">{settings.enabled ? "Alerts are on" : "Alerts are off"}</p>
              <p className="alerts-card__holdings">
                {watched.length ? `Watching ${watched.join(", ")}` : `Will watch ${current.join(", ") || "your holdings"}`}
                {changed && watched.length > 0 && current.length > 0 && ` · your holdings are now ${current.join(", ")}`}
              </p>
            </div>
            <div className="alerts-card__actions">
              <button className="button button--secondary" type="button" disabled={busy !== null || !current.length}
                onClick={() => act("save", async () => { await save(!settings.enabled || changed); })}>
                {settings.enabled ? (changed ? "Watch current holdings" : "Turn off") : "Turn on alerts"}
              </button>
              <button className="button button--primary" type="button" disabled={busy !== null || !current.length} onClick={checkNow}>
                {busy === "check" ? "Checking…" : "Check now"}
              </button>
            </div>
          </div>
          <ul className="alerts-card__facts">
            <li>{schedule}</li>
            <li>{delivery}</li>
            <li>Check now: {current.length} Exa {current.length === 1 ? "search" : "searches"}, about ${cost.toFixed(3)}.</li>
          </ul>
          <p className="radar-hint">
            How it decides: for each holding, Exa reads the last two days of news and rates every story's materiality.
            Only high-materiality stories with solid sources that haven't been emailed before go into the email. Facts only, never advice.
          </p>
        </section>
      )}
      {state && state.runs.length > 0 && (
        <section aria-label="Recent checks">
          <p className="radar-summary">Recent checks</p>
          {state.runs.map((run) => (
            <RunCard key={run.id} run={run} open={open === run.id} onToggle={() => setOpen(open === run.id ? null : run.id)} />
          ))}
        </section>
      )}
    </>
  );
}
