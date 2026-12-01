# Internal follow-up actions

P2-F references immutable Decision Ledger UUIDs within organization/Lead scope.
Only QUALIFY, PREPARE_OUTREACH and NURTURE can prepare the fixed
CREATE_INTERNAL_FOLLOW_UP_TASK operation. This never contacts a prospect.

Active members may prepare. Only active owners/admins may approve, reject or
execute. The service resolves live user, organization and membership authority
on every request, including execution after approval. Browser writes require
session-bound CSRF. Machine identities cannot use this human workflow.

Prepared payloads are immutable; revisions track state transitions, not edits.
PREPARED may become APPROVED or REJECTED. APPROVED may become EXECUTING, then
SUCCEEDED or FAILED. Execution stages and its terminal state commit together;
EXECUTING is normally visible only in committed audit history, not as a durable
intermediate claim. There is no worker or retry mechanism.

All commands serialize through the canonical Lead acquisition and an E02
operation-level transaction. A partial unique index permits one non-rejected
action per organization/decision/type. Rejection alone releases that slot for
a new immutable action and fresh review. Failed and succeeded actions reserve
the slot permanently. Replays and stale revisions return 409 rather than
repeating effects. A unique action reference on the internal task is a second
database-level duplicate-effect guard.

The deterministic executor inserts a real internal task. A governed savepoint
allows a recoverable local executor exception to roll back its effect and
record terminal FAILED evidence. Connection, database or audit settlement
failures propagate and roll back the whole operation; clients must refresh
authoritative state after uncertain responses. A rolled-back operation is not
reported as a durable failure or success.

The existing audit stream records preparation, review, execution start and
result, including the evaluated authorization receipt, actor, role, revision,
action ID and result ID. No second audit framework is introduced. Reads expose
bounded lifecycle history and a scoped durable result. Existing business audit
semantics, decision history and outcome records are preserved.

API under `/api/leads/{lead_id}/follow-up-actions`:

- POST prepares with a recorded `decision_id`; arbitrary payloads are rejected.
- GET lists a bounded page (`limit` 1–100, `offset` 0–100000000), optionally
  filtered by `decision_id`.
- GET `/{action_id}` returns action, result and lifecycle history.
- POST `/{action_id}/approve`, `/reject`, `/execute` requires
  `expected_revision`; the backend decides the transition and authority.

The Lead Details recorded-decision panel lazily loads internal actions. Approval
and execution are separate explicit interactions. Local role-based controls
are hints; server checks remain authoritative. Uncertain responses disable
commands until state refresh succeeds. Historical decision evidence remains
available in the enclosing immutable decision panel.

Migration 83c7b9e0f125 adds action/result storage and expands the existing audit
constraints. SQLite rebuilds only the audit table while copying every row and
restoring its existing triggers; PostgreSQL alters named constraints. Downgrade
refuses to erase action or audit evidence. The working database is not migrated.

Internal execution success creates no P2-D outcome and changes no P2-E
evaluation, recommendation, score, model or external system.
