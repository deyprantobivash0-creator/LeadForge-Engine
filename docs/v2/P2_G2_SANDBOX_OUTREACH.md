# P2-G2 controlled outreach sandbox

Local implementation only. No live email provider, credentials, SMTP, external delivery, campaigns, schedules or retries are implemented. Every submission uses `SandboxDeliveryAdapter` with mode `SANDBOX_ONLY`. Synthetic evidence cannot become live consent or delivery evidence. D5/D6 and all live policies remain deferred.

## Human workflow

Active members prepare one immutable manual plain-text snapshot from a scoped recorded QUALIFY, PREPARE_OUTREACH or NURTURE decision. The recipient must be that lead's synthetic `.invalid` mailbox. A same-tenant internal action may be referenced only as provenance; P2-F approval never grants outreach permission.

A replacement explicitly references the latest rejected/cancelled message through `replaces_message_id`; it cannot inherit prior approval. Submit for review, then a different active owner/admin approves the exact digest/revision. Review and final authorization are separate. Owners/admins authorize one immediate simulation; approval expires at 24 hours. Fresh live user, organization and membership checks run on every request and before dispatch. Changes require a rejected/cancelled never-attempted replacement and fresh approval. Attempted or uncertain messages cannot be replaced or retried.

## Safety and accounting

One active synthetic sender per organization. Durable UTC quota buckets enforce 20 per organization/day and 20 per sender/day, including prior disabled senders' usage. One in-flight attempt per organization and one recipient contact per 30 days also apply. Organization controls serialize quota reservations; conditional updates and database constraints bound consumption. Duplicate keys return the same attempt and consume no extra capacity. Claim/audit/quota transaction failure rolls back all reservations. Committed attempts remain charged conservatively, including rejected or uncertain results; there is no automatic refund or retry mechanism.

Suppression is evaluated on reads and again under the guarded claim and immediately before invocation. Opt-out, complaint, hard bounce, invalid/admin/organization and trusted global-deny fixture facts block. No G2 suppression-release/delete API exists. The owner/admin emergency-disable endpoint stops future claims; already committed claims recheck the control epoch. The immediate authorization is valid for at most 60 seconds before invocation. A future external provider could already be in flight after the dispatch cutoff; the sandbox does not claim atomic external cancellation or exactly-once external delivery.

## Storage and evidence

Additive Alembic revision `94d8c0f1a236` follows `83c7b9e0f125`. Only disposable test databases are migrated by this phase; the working database remains unmigrated. New tenant-constrained message, sender, eligibility, suppression, recipient guard, control, quota, attempt and event tables preserve snapshots and evidence. Existing typed AuditEvent receipts provide human authorization and lifecycle history; no parallel audit framework is added.

A committed SUBMITTING claim precedes the pure adapter call. Result settlement uses another service transaction. Accepted means SUBMITTED, not DELIVERED. Timeout, lost receipt or store failure remains unknown or stale-submitting until explicit read-only reconciliation. Restart never redispatches. Verified local fixture events may resolve an unknown attempt and append delivery/bounce/complaint facts. Conflicting event identities are retained as EVIDENCE_CONFLICT and cause administrative suppression. Old acceptance does not erase adverse history. These bounded signed fixtures are a trusted test seam only; there is no webhook endpoint, live signature integration or unrestricted scenario API.

Message payload, approval evidence, attempt identity and event/suppression/eligibility facts have database immutability guards. Destructive downgrade is refused when outreach rows/audit evidence exist. An empty disposable schema may downgrade without losing pre-existing audit rows/triggers.

## Proposed contract now implemented

Under `/api/leads/{lead_id}/outreach-messages`: POST create, GET bounded summaries, GET `/{message_id}`, GET `/{message_id}/{eligibility|attempt|history}` (history has bounded limit/offset pagination), and POST `/{message_id}/{submit-review|approve|reject|cancel|authorize-send|reconcile}`. Commands require expected_version and snapshot_sha256; final authorization also requires idempotency_key. Body organization/role/provider/mode/scenario fields are forbidden. Reads use live selected-organization membership and writes require CSRF. Unknown/foreign resources return non-disclosing errors.

GET `/api/outreach/sender-identities` returns only active synthetic identities for the current tenant. POST `/api/leads/{lead_id}/outreach-controls` accepts a strict disabled boolean for active owner/admin control. POST `/api/leads/{lead_id}/outreach-suppressions` adds a bounded synthetic recipient/reason suppression. No sender credential or real-domain setup is offered.

Lead Details embeds a collapsed Outreach sandbox panel in recorded decisions. It shows exact synthetic preview, expiry, eligibility reasons, remaining quota, separate review and final confirmation, disable control, history and uncertainty without Retry. Controls are role hints only; the server remains authoritative. Payloads are not stored in browser persistent storage or query strings.

## Retention and operation boundary

No automatic purge, suppression expiry/release, history rewriting or persistent cleanup job is enabled. The original synthetic 30-day target is not an automatic deletion mandate; persistent cleanup requires an evidence-aware reviewed procedure. Isolated fixture databases are disposed after testing. Logs and normal audit details exclude message contents, raw addresses and credentials. Never migrate the working customer database merely to tour this candidate; use a separately authorized disposable sandbox with explicitly synthetic fixtures.

See the external P2-G2 remediation report for exact tests, source inventory and remaining validation limitations. Publication and P2-G3 require separate authorization.
