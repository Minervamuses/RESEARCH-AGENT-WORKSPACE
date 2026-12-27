import { proposalApplies, proposalScopeText, proposalTextIssue, withProposedLine, type WritingProposal } from "../lib/writingProposal.ts";

/** What the author said, what is only a guess, and the text the author makes of it. Saves nothing itself. */
export function WritingProposalCard({ proposal, path, disabled, canAdd, onChange, onAdd, onDiscard }: {
  proposal: WritingProposal;
  /** The document open now. */
  path: string | null;
  disabled: boolean;
  /** The open document's requirements were read and can take new lines. */
  canAdd: boolean;
  onChange: (proposal: WritingProposal) => void;
  onAdd: () => void;
  onDiscard: () => void;
}) {
  const applies = proposalApplies(proposal, path);
  const issue = proposalTextIssue(proposal);
  const present = new Set(proposal.text.split("\n").map((line) => line.trim()));
  return <details className="writing-proposal" open={proposal.open}
    onToggle={(event) => { if (event.currentTarget.open !== proposal.open) onChange({ ...proposal, open: event.currentTarget.open }); }}>
    <summary>Proposed requirements</summary>
    <p className="writing-note">{proposalScopeText(proposal, path)}</p>
    {!proposal.received ? <p>The answer did not contain a proposal the app can use, so nothing is filled in. You can write the requirements yourself.</p> : <>
      <h4>You said</h4>
      {proposal.stated.length === 0 ? <p>Nothing that applies to the whole document.</p>
        : <ul>{proposal.stated.map((item) => <li key={item}>{item}</li>)}</ul>}
      {proposal.inferred.length > 0 && <>
        <h4>Guesses, not filled in below</h4>
        <ul>{proposal.inferred.map((item) => <li key={item}>
          <span>{item}</span>
          <button type="button" className="link-button" disabled={disabled || present.has(item)} aria-label={`Use guess: ${item}`}
            onClick={() => onChange(withProposedLine(proposal, item))}>{present.has(item) ? "In use" : "Use"}</button>
        </li>)}</ul>
      </>}
    </>}
    <label className="writing-draft">Requirements to use, one per line
      <textarea rows={4} value={proposal.text} disabled={disabled} onChange={(event) => onChange({ ...proposal, text: event.target.value })} /></label>
    {issue !== null && <p className="document-error">{issue}</p>}
    <div className="action-row">
      {proposal.path !== null && <button type="button" disabled={disabled || !applies || !canAdd || proposal.text.trim() === ""} onClick={onAdd}>Add to Writing</button>}
      <button type="button" disabled={disabled} onClick={onDiscard}>Discard</button>
    </div>
  </details>;
}
