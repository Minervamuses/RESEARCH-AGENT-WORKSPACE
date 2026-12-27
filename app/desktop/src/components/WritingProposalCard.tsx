import type { WritingAnalysisDto } from "../protocol.ts";
import { fileName, newDocumentIssue, proposalScopeText, proposalTextIssue, withProposedLine, type NewDocument, type WritingProposal } from "../lib/writingProposal.ts";

type Finding = WritingAnalysisDto["observations"][number];

/** The new document as it would be stored, or what is left to do once the file exists. */
function NewDocumentFields({ value, disabled, onChange }: { value: NewDocument; disabled: boolean; onChange: (value: NewDocument) => void }) {
  if (value.createdPath !== null) return <p role="status">{fileName(value.createdPath)} was created.</p>;
  return <>
    <h4>New document</h4>
    <label className="writing-draft">File name in this project
      <input type="text" value={value.fileName} placeholder="lecture.md" disabled={disabled} spellCheck={false}
        onChange={(event) => onChange({ ...value, fileName: event.target.value })} /></label>
    <label className="writing-draft">Text to store
      <textarea rows={10} value={value.text} disabled={disabled} onChange={(event) => onChange({ ...value, text: event.target.value })} /></label>
  </>;
}

/** What the author said or the text shows, what is only a guess, and the text the author makes of it. Saves nothing itself. */
export function WritingProposalCard({ proposal, unusable, disabled, canAdd, onChange, onAdd, onCreate, onOpenCreated, onDiscard }: {
  proposal: WritingProposal;
  /** Why the proposal does not fit what is open now, or null. */
  unusable: string | null;
  disabled: boolean;
  /** The open document's requirements were read and can take new lines. */
  canAdd: boolean;
  onChange: (proposal: WritingProposal) => void;
  onAdd: () => void;
  /** Create the new document, or save the requirements of that attempt when only they are missing. */
  onCreate: () => void;
  onOpenCreated: () => void;
  onDiscard: () => void;
}) {
  const issue = proposalTextIssue(proposal);
  const present = new Set(proposal.text.split("\n").map((line) => line.trim()));
  const use = (item: string, what: string) => <button type="button" className="link-button" disabled={disabled || present.has(item)}
    aria-label={`Use ${what}: ${item}`} onClick={() => onChange(withProposedLine(proposal, item))}>{present.has(item) ? "In use" : "Use"}</button>;
  const findings = (items: readonly Finding[], none: string, usable = false) => items.length === 0 ? <p>{none}</p>
    : <ul>{items.map((item, index) => <li key={index}>
      <span>{item.text}</span>{usable && use(item.text, "observation")}
      <blockquote>Line {item.line}: {item.evidence}</blockquote>
    </li>)}</ul>;
  const { analysis, document } = proposal;
  const uncreated = document !== null && document.createdPath === null;
  const blocked = uncreated ? newDocumentIssue(proposal) : null;
  return <details className="writing-proposal" open={proposal.open}
    onToggle={(event) => { if (event.currentTarget.open !== proposal.open) onChange({ ...proposal, open: event.currentTarget.open }); }}>
    <summary>{document !== null ? "New document" : analysis === null ? "Proposed requirements" : "Document analysis"}</summary>
    {unusable === null || uncreated ? <p className="writing-note">{proposalScopeText(proposal)}</p> : <p className="document-error" role="status">{unusable}</p>}
    {!proposal.received ? <p>The answer did not contain a result the app can use, so nothing is filled in. You can write the requirements yourself.</p> : <>
      {analysis === null ? <>
        <h4>You said</h4>
        {proposal.stated.length === 0 ? <p>Nothing that applies to the whole document.</p>
          : <ul>{proposal.stated.map((item) => <li key={item}>{item}</li>)}</ul>}
      </> : <>
        <h4>Seen in the text</h4>
        {findings(analysis.findings.observations, "Nothing listed.", true)}
      </>}
      {proposal.inferred.length > 0 && <>
        <h4>Guesses, not filled in below</h4>
        <ul>{proposal.inferred.map((item) => <li key={item}><span>{item}</span>{use(item, "guess")}</li>)}</ul>
      </>}
      {analysis !== null && analysis.basis.compared && <>
        <h4>Compared with your saved requirements</h4>
        <h5>Clearly contradicts one</h5>{findings(analysis.findings.contradictions, "Nothing listed.")}
        <h5>Worth checking</h5>{findings(analysis.findings.worthChecking, "Nothing listed.")}
        <h5>Cannot tell from the text</h5>{findings(analysis.findings.cannotTell, "Nothing listed.")}
      </>}
      {analysis !== null && <p className="writing-note">These lists can miss things. Your saved requirements and the document did not change.</p>}
    </>}
    <label className="writing-draft">Requirements to use, one per line
      <textarea rows={4} value={proposal.text} disabled={disabled} onChange={(event) => onChange({ ...proposal, text: event.target.value })} /></label>
    {issue !== null && <p className="document-error">{issue}</p>}
    {document !== null && <NewDocumentFields value={document} disabled={disabled} onChange={(value) => onChange({ ...proposal, document: value })} />}
    {document !== null && document.issue !== null && <p className="document-error" role="alert">{document.issue}</p>}
    {blocked !== null && blocked !== issue && <p className="writing-note">{blocked}</p>}
    <div className="action-row">
      {uncreated && <button type="button" className="primary-button" disabled={disabled || blocked !== null} onClick={onCreate}>
        {proposal.text.trim() === "" ? "Create document without requirements" : "Create document and use the requirements above"}</button>}
      {document !== null && !uncreated && unusable !== null && <button type="button" disabled={disabled} onClick={onOpenCreated}>Open document</button>}
      {document !== null && !uncreated && document.issue !== null && <button type="button" disabled={disabled} onClick={onCreate}
        title="Saves the version you confirmed when you created the document, not later edits here.">Save confirmed requirements again</button>}
      {proposal.path !== null && <button type="button" disabled={disabled || unusable !== null || !canAdd || proposal.text.trim() === ""} onClick={onAdd}>Add to Writing</button>}
      <button type="button" disabled={disabled} onClick={onDiscard}>Discard</button>
    </div>
  </details>;
}
