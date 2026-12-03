import { useEffect, useRef, useState } from "react";
import { useAuth } from "../../context/AuthContext";
import * as outreach from "../../services/outreachService";

/** @type {import('react').CSSProperties} */
const buttonStyle={whiteSpace:'normal',maxWidth:'100%',overflowWrap:'anywhere'};

/** @param {{leadId:number|string,decision:import('../../types/revenueDecision').LedgerRecord,disabled:boolean}} props */
export default function OutreachSandbox({leadId,decision,disabled}) {
  const {organization,user} = useAuth();
  const privileged = organization?.role === "owner" || organization?.role === "admin";
  const [items,setItems] = useState(/** @type {outreach.Summary[]} */ ([]));
  const [senders,setSenders] = useState(/** @type {outreach.Sender[]} */ ([]));
  const [detail,setDetail] = useState(/** @type {outreach.Detail|null} */ (null));
  const [subject,setSubject] = useState(""); const [body,setBody] = useState("");
  const [busy,setBusy] = useState(false); const [error,setError] = useState("");
  const [ready,setReady] = useState(false); const [uncertain,setUncertain] = useState(false);
  const [confirm,setConfirm] = useState(false); const alive = useRef(true); const lock = useRef(false);
  useEffect(() => {alive.current=true; return () => {alive.current=false;};},[]);
  /** @param {string} operation @param {outreach.Summary} [message] */
  async function run(operation,message) {
    if(lock.current || (disabled && operation!=="refresh")) return;
    lock.current=true;setBusy(true);setError("");setConfirm(false);
    try {
      if(operation==="refresh") {
        const [rows,identities]=await Promise.all([outreach.list(leadId),outreach.senders()]);
        const current=detail?await outreach.detail(leadId,detail.message.id):null;
        if(alive.current){setItems(rows.filter(r=>r.decision_id===decision.id));setSenders(identities);setDetail(current);setReady(true);setUncertain(false);}
      } else {
        const value=operation==="prepare" ? await outreach.prepare(leadId,{decision_id:decision.id,sender_identity_id:senders[0].id,subject,plain_text_body:body,preparation_key:crypto.randomUUID(),...(detail&&["REJECTED","CANCELLED"].includes(detail.message.status)?{replaces_message_id:detail.message.id}:{})})
          : operation==="inspect" && message ? await outreach.detail(leadId,message.id)
          : message ? await outreach.command(leadId,message,operation):null;
        if(alive.current && value){setDetail(value);setItems(rows=>[value.message,...rows.filter(r=>r.id!==value.message.id)]);}
      }
    } catch(failure) {
      if(alive.current){setUncertain(true);setError(failure instanceof Error ? `${failure.message} Refresh authoritative state before another action.` : "Request not confirmed. Refresh authoritative state.");}
    } finally {lock.current=false;if(alive.current)setBusy(false);}
  }
  async function disableDispatch() {
    if(lock.current)return;lock.current=true;setBusy(true);
    try {await outreach.control(leadId,true);if(alive.current)setError("Sandbox dispatch disabled. Refresh to inspect status.");}
    catch {if(alive.current)setError("Disable not confirmed; refresh authoritative state.");}
    finally {lock.current=false;if(alive.current)setBusy(false);}
  }
  const m=detail?.message;
  const eligible=["QUALIFY","PREPARE_OUTREACH","NURTURE"].includes(decision.recommended_action);
  const blocked=busy||disabled||uncertain;
  return <section aria-label="Outreach sandbox" className="decision-detail" aria-busy={busy} style={{overflowWrap:"anywhere",maxWidth:"100%"}}>
    <details onToggle={event=>{if(event.currentTarget.open&&!ready)void run("refresh");}}><summary>Outreach sandbox</summary>
      <p>Sandbox simulation only. No real email is sent. Source: {decision.recommended_action}; decision {decision.id}.</p>
      <p>Only synthetic identities and recorded sandbox evidence can authorize a simulation. Internal task approval grants no outreach permission.</p>
      <button style={buttonStyle} className="lf-button lf-button-secondary" type="button" disabled={busy} onClick={()=>void run("refresh")}>Refresh sandbox</button>
      {busy&&<p role="status">Loading sandbox state...</p>}{error&&<p role="alert">{error}</p>}
      {ready&&!senders.length&&<p>No synthetic sender configured. Use a disposable sandbox database; real prospects cannot be dispatched.</p>}
      <label>Sandbox subject<input value={subject} maxLength={200} onChange={e=>setSubject(e.target.value)} /></label>
      <label>Sandbox plain-text body<textarea value={body} onChange={e=>setBody(e.target.value)} /></label>
      <button style={buttonStyle} className="lf-button lf-button-secondary" type="button" disabled={blocked||!ready||!eligible||!senders.length||!subject||!body||items.some(r=>!["REJECTED","CANCELLED"].includes(r.status))} onClick={()=>void run("prepare")}>Prepare sandbox draft</button>
      {privileged&&<button style={buttonStyle} className="lf-button lf-button-secondary" type="button" disabled={busy} onClick={()=>void disableDispatch()}>Disable sandbox dispatch</button>}
      <ul>{items.map(item=><li key={item.id}>{item.status} <button style={buttonStyle} className="lf-button lf-button-secondary" type="button" disabled={busy} onClick={()=>void run("inspect",item)}>Inspect sandbox {item.id}</button></li>)}</ul>
      {m&&detail&&<div>
        <h5>Immutable sandbox snapshot</h5><p>Form edits do not modify this stored snapshot. Rejected or cancelled never-attempted drafts require a linked replacement and fresh approval.</p><p>{m.status}; version {m.version}; digest {m.snapshot_sha256}</p>
        <p>Synthetic sender: {m.snapshot.sender}</p><p>Synthetic recipient: {m.snapshot.recipient}</p>
        <h6>{m.snapshot.subject}</h6><p style={{whiteSpace:"pre-wrap"}}>{m.snapshot.body}</p>
        <p>Eligibility: {detail.eligibility.result}. {detail.eligibility.reasons.join(", ")}</p>
        <p>Daily remaining: organization {detail.eligibility.organization_remaining}; sender {detail.eligibility.sender_remaining}.</p>
        {m.approved_at&&<p>Approval expires: {new Date(Date.parse(m.approved_at)+24*60*60*1000).toISOString()} (24-hour validity).</p>}
        {privileged&&["DRAFT","READY_FOR_REVIEW","APPROVED"].includes(m.status)&&<button type="button" style={buttonStyle} className="lf-button lf-button-secondary" disabled={blocked} onClick={()=>void run("cancel",m)}>Cancel never-attempted sandbox draft</button>}
        {m.status==="DRAFT"&&<button style={buttonStyle} className="lf-button lf-button-secondary" type="button" disabled={blocked} onClick={()=>void run("submit-review",m)}>Submit sandbox for review</button>}
        {m.status==="READY_FOR_REVIEW"&&privileged&&<>
          {m.prepared_by===user?.id?<p>You prepared this draft. Another active owner/admin must approve it.</p>:<button style={buttonStyle} className="lf-button lf-button-secondary" type="button" disabled={blocked} onClick={()=>void run("approve",m)}>Approve sandbox revision</button>}
          <button style={buttonStyle} className="lf-button lf-button-secondary" type="button" disabled={blocked} onClick={()=>void run("reject",m)}>Reject sandbox revision</button>
        </>}
        {m.status==="APPROVED"&&privileged&&<button style={buttonStyle} className="lf-button lf-button-secondary" type="button" disabled={blocked||detail.eligibility.result!=="ALLOW_SANDBOX"} onClick={()=>setConfirm(true)}>Authorize sandbox simulation</button>}
        {confirm&&<div role="group" aria-label="Confirm sandbox authorization"><p>Confirm one simulated submission of this exact recipient and snapshot. No real email will be sent.</p><button type="button" style={buttonStyle} className="lf-button lf-button-secondary" disabled={blocked} onClick={()=>void run("authorize-send",m)}>Confirm simulated dispatch</button><button type="button" style={buttonStyle} className="lf-button lf-button-secondary" onClick={()=>setConfirm(false)}>Cancel confirmation</button></div>}
        {detail.attempt&&<p>Simulated attempt {detail.attempt.id}: {detail.attempt.result}. Acceptance is not delivery or a business outcome.</p>}
        {["SUBMITTING","SUBMISSION_UNKNOWN"].includes(m.status)&&<><p>Outcome uncertain. Do not retry or prepare a replacement.</p>{privileged&&<button type="button" style={buttonStyle} className="lf-button lf-button-secondary" disabled={blocked} onClick={()=>void run("reconcile",m)}>Reconcile sandbox evidence</button>}</>}
        <h5>Immutable sandbox history</h5><ol>{detail.history.map(event=><li key={event.event_id}>{event.details.transition}; user {event.actor_id}; {event.occurred_at}</li>)}</ol>
        <ul>{detail.events.map(event=><li key={event.id}>Simulated {event.kind}</li>)}</ul>
      </div>}
    </details>
  </section>;
}
