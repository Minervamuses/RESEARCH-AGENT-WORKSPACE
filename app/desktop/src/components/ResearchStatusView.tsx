interface StatusEntry {
  status: "進行中" | "受阻" | "未開始" | "已完成" | "已定案" | "已放棄";
  nextStep: string;
  note: string;
  quote: string;
  superseded: boolean;
  source: { conversationId: string; turnId: string; title: string; date: string; turnNumber: number };
}

interface StatusItem {
  name: string;
  history: StatusEntry[];
}

export interface ResearchReport {
  projectId: string;
  overview: string;
  updatedAt: string | null;
  skipped: string[];
  items: StatusItem[];
}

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

export function ResearchStatusView({ report, projectId, controls }: {
  report: ResearchReport | null;
  projectId: string | null;
  controls?: React.ReactNode;
}) {
  const current = report?.projectId === projectId ? report : null;
  const items = current?.items ?? [];
  const dropped = items.filter((item) => item.history.at(-1)?.status === "已放棄");
  return <section className="sidebar-section research-panel" aria-labelledby="research-label">
    <h2 id="research-label">Research Status</h2>
    {controls}
    <div className="research-list">
      {projectId === null && <p>Open a project to see its research status.</p>}
      {current?.overview && <p>{current.overview}</p>}
      {current?.skipped.map((note) => <p key={note}>{note}</p>)}
      {current && !items.length && <p>尚無研究事項。</p>}
      {items.filter((item) => item.history.at(-1)?.status !== "已放棄").map((item) => (
        <Item key={item.name} item={item} />
      ))}
      {dropped.length > 0 && <details className="research-history">
        <summary>已放棄的事項</summary>
        {dropped.map((item) => <Item key={item.name} item={item} />)}
      </details>}
    </div>
  </section>;
}
