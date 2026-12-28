import type { ResearchReport, StatusItem } from "../protocol.ts";

function Item({ item }: { item: StatusItem }) {
  const last = item.history.at(-1);
  if (!last) return null;
  return <details className="research-item">
    <summary>
      <strong>{item.name}</strong>
      <span className="research-meta">
        <b data-status={last.status}>{last.status}</b>
        <time dateTime={last.source.date}>{last.source.date.slice(0, 10)}</time>
      </span>
      <span>{last.nextStep}</span>
    </summary>
    <ol>
      {item.history.map(({ source, note, status, quote, superseded, nextStep }, index) => (
        <li key={index}>
          <small>{source.date.slice(0, 10)}〈{source.title}〉第 {source.turnNumber} 回合</small>
          {superseded && <b>已被取代 · </b>}{status} · {note}
          {nextStep !== "未討論" && nextStep !== note && <div>{nextStep}</div>}
          {quote && <div>「{quote}」</div>}
        </li>
      ))}
    </ol>
  </details>;
}

export function ResearchStatusView({ report, projectId, updating, progress, issue, disabled, onRefresh, onCancel }: {
  report: ResearchReport | null;
  projectId: string | null;
  updating: boolean;
  progress: { completed: number; total: number } | null;
  issue: string | null;
  disabled: boolean;
  onRefresh: () => void;
  onCancel: () => void;
}) {
  const current = report?.projectId === projectId ? report : null;
  const items = current?.items ?? [];
  const dropped = items.filter((item) => item.history.at(-1)?.status === "已放棄");
  return <section className="sidebar-section research-panel" aria-labelledby="research-label">
    <h2 id="research-label">Research Status</h2>
    <div className="research-controls">
      <div role="status">
        {updating ? <>
          <progress aria-label="Research status update" value={progress?.total === 1 ? undefined : progress?.completed} max={progress?.total} />
          <small>{progress ? `Batch ${progress.completed + 1} of ${progress.total}` : "Reading…"}</small>
        </> : current?.updatedAt ? <small>Last updated<br />
          <time dateTime={current.updatedAt}>{new Date(current.updatedAt).toLocaleString(undefined, {
            month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit",
          })}</time>
        </small> : <small>Never updated</small>}
      </div>
      {updating
        ? <button type="button" onClick={onCancel}>Cancel</button>
        : <button type="button" disabled={disabled || !projectId} onClick={onRefresh}>Refresh</button>}
    </div>
    <div className="research-list">
      {issue && <p role="alert">{issue} Press Refresh to try again.</p>}
      {!updating && current !== null && current.pendingTurns > 0 &&
        <p className="research-pending">{current.pendingTurns} saved {current.pendingTurns === 1 ? "turn is" : "turns are"} not included yet.</p>}
      {current?.edited && <p>RESEARCH-STATUS.md was edited by hand. Refresh saves a copy of it, then rewrites the file.</p>}
      {projectId === null && <p>Open a project to see its research status.</p>}
      {current?.overview && <p>{current.overview}</p>}
      {current?.skipped.map((note) => <p key={note}>{note}</p>)}
      {projectId && !items.length && !issue && <p>{updating ? "Reading your conversations…" : "No research items yet."}</p>}
      {items.filter((item) => item.history.at(-1)?.status !== "已放棄").map((item) => (
        <Item key={item.name} item={item} />
      ))}
      {dropped.length > 0 && <details className="research-history">
        <summary>Dropped items</summary>
        {dropped.map((item) => <Item key={item.name} item={item} />)}
      </details>}
    </div>
  </section>;
}
