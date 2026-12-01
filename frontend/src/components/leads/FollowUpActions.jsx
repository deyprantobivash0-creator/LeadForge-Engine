import { useEffect, useRef, useState } from "react";
import { useAuth } from "../../context/AuthContext";
import { listFollowUps, getFollowUp, prepareFollowUp, commandFollowUp } from "../../services/followUpActionService";

/** @param {{leadId:number|string,decision:import('../../types/revenueDecision').LedgerRecord,disabled:boolean}} props */
export default function FollowUpActions({ leadId, decision, disabled }) {
  const { organization } = useAuth();
  const privileged = organization?.role === "owner" || organization?.role === "admin";
  const eligible = ["QUALIFY", "PREPARE_OUTREACH", "NURTURE"].includes(decision.recommended_action);
  const [items, setItems] = useState(/** @type {import('../../services/followUpActionService').FollowUp[]} */ ([]));
  const [detail, setDetail] = useState(/** @type {import('../../services/followUpActionService').ActionDetail|null} */ (null));
  const [busy, setBusy] = useState(false);
  const [ready, setReady] = useState(false);
  const [uncertain, setUncertain] = useState(false);
  const [error, setError] = useState("");
  const [offset, setOffset] = useState(0);
  const mounted = useRef(false);
  const lock = useRef(false);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  /** @param {number} [page] */
  async function refresh(page = offset) {
    if (lock.current) return;
    lock.current = true; setBusy(true); setError("");
    try {
      const rows = await listFollowUps(leadId, decision.id, page);
      const current = detail ? await getFollowUp(leadId, detail.action.id) : null;
      if (mounted.current) { setItems(rows); setOffset(page); setDetail(current); setReady(true); setUncertain(false); }
    } catch { if (mounted.current) setError("Cannot load internal actions. Access may have changed. Refresh to check authoritative state."); }
    finally { lock.current = false; if (mounted.current) setBusy(false); }
  }
  /** @param {'prepare'|'approve'|'reject'|'execute'|'inspect'} command @param {import('../../services/followUpActionService').FollowUp} [action] */
  async function run(command, action) {
    if (lock.current || disabled || uncertain) return;
    lock.current = true; setBusy(true); setError("");
    try {
      const result = command === "prepare" ? await prepareFollowUp(leadId, decision.id)
        : action && command === "inspect" ? await getFollowUp(leadId, action.id)
        : action && command !== "inspect" ? await commandFollowUp(leadId, action, command) : null;
      if (mounted.current && result) { setDetail(result); setItems(rows => [result.action, ...rows.filter(r => r.id !== result.action.id)]); }
    } catch {
      if (mounted.current) {
        setUncertain(true); setError("Request not confirmed. It may have completed or your role/revision may have changed. Refresh authoritative state before any further action.");
      }
    } finally { lock.current = false; if (mounted.current) setBusy(false); }
  }
  return <section aria-label="Internal follow-up actions" className="decision-detail" aria-busy={busy}>
    <details onToggle={event => { if (event.currentTarget.open && !ready) void refresh(0); }}>
      <summary>Internal follow-up actions</summary>
      <p>Lead {leadId}; recorded decision {decision.id}. Creates an internal task only. No email, CRM or prospect contact. Execution is not a business outcome.</p>
      <p>Payloads are immutable. Only rejection permits replacement; failed or completed actions cannot be retried.</p>
      {!eligible && <p>No eligible decision: this recommendation does not support an internal follow-up.</p>}
      {!privileged && <p>Members may prepare. Only active owners/admins may approve, reject or execute. The server checks authority on every request.</p>}
      {busy && <p role="status">Loading internal action state...</p>}
      {error && <p role="alert">{error}</p>}
      <button type="button" className="lf-button lf-button-secondary" style={{ whiteSpace: "normal", maxWidth: "100%", overflowWrap: "anywhere" }} disabled={busy} onClick={() => void refresh()}>Refresh internal actions</button>
      {ready && items.length === 0 && <p>No prepared action on this page.</p>}
      <button type="button" className="lf-button lf-button-secondary" style={{ whiteSpace: "normal", maxWidth: "100%", overflowWrap: "anywhere" }} disabled={!ready || busy || disabled || uncertain || !eligible || items.some(a => a.status !== "REJECTED")} onClick={() => void run("prepare")}>Prepare internal follow-up</button>
      <ul>{items.map(action => <li key={action.id}><p>{action.title}: {action.status}, revision {action.revision}</p><button type="button" className="lf-button lf-button-secondary" style={{ whiteSpace: "normal", maxWidth: "100%", overflowWrap: "anywhere" }} disabled={busy || uncertain} onClick={() => void run("inspect", action)}>Inspect action {action.id}</button></li>)}</ul>
      {offset > 0 && <button type="button" className="lf-button lf-button-secondary" style={{ whiteSpace: "normal", maxWidth: "100%", overflowWrap: "anywhere" }} disabled={busy} onClick={() => void refresh(Math.max(0, offset - 20))}>Previous actions</button>}
      {items.length >= 20 && <button type="button" className="lf-button lf-button-secondary" style={{ whiteSpace: "normal", maxWidth: "100%", overflowWrap: "anywhere" }} disabled={busy} onClick={() => void refresh(offset + 20)}>Next actions</button>}
      {detail && <div>
        <h5>Action {detail.action.id}</h5><p>{detail.action.status}; revision {detail.action.revision}. {detail.action.title}</p>
        {detail.action.status === "PREPARED" && <>
          <button type="button" className="lf-button lf-button-secondary" style={{ whiteSpace: "normal", maxWidth: "100%", overflowWrap: "anywhere" }} disabled={!privileged || busy || disabled || uncertain} onClick={() => void run("approve", detail.action)}>Approve this revision</button>
          <button type="button" className="lf-button lf-button-secondary" style={{ whiteSpace: "normal", maxWidth: "100%", overflowWrap: "anywhere" }} disabled={!privileged || busy || disabled || uncertain} onClick={() => void run("reject", detail.action)}>Reject this action</button>
        </>}
        {detail.action.status === "APPROVED" && <button type="button" className="lf-button lf-button-secondary" style={{ whiteSpace: "normal", maxWidth: "100%", overflowWrap: "anywhere" }} disabled={!privileged || busy || disabled || uncertain} onClick={() => void run("execute", detail.action)}>Execute approved internal task</button>}
        {detail.action.status === "EXECUTING" && <p>Execution in progress. Refresh to inspect the result; do not retry.</p>}
        {detail.action.status === "FAILED" && <p>Execution failed. Retry is unsupported.</p>}
        {detail.action.status === "REJECTED" && <p>Rejected actions cannot execute. Prepare a new action for fresh review.</p>}
        {detail.result && <p>Durable internal task {detail.result.id}: {detail.result.title}; created {detail.result.created_at} by user {detail.result.created_by}.</p>}
        <h5>Immutable lifecycle history</h5><ol>{detail.history.map(event => <li key={event.event_id}>{event.transition}, revision {event.revision}; user {event.actor_id} ({event.authority_role}); {event.occurred_at}</li>)}</ol>
      </div>}
    </details>
  </section>;
}
