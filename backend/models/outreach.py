"""Frozen additive sandbox schema; customer references are composite tenant keys."""
import sqlalchemy as sa
from backend.models.audit_event import AuditUTCDateTime


def define_outreach(metadata):
    C, S, I, F = sa.Column, sa.String, sa.Integer, sa.ForeignKeyConstraint
    def table(name, *columns, constraints=()):
        return sa.Table(name, metadata, *columns, *constraints)
    sender = table('outreach_sender_identities',
        C('id', S(36), primary_key=True), C('organization_id', I, sa.ForeignKey('organizations.id', ondelete='RESTRICT'), nullable=False),
        C('address', S(200), nullable=False), C('version', I, nullable=False), C('ready', sa.Boolean, nullable=False), C('synthetic', sa.Boolean, nullable=False),
        constraints=(sa.UniqueConstraint('organization_id','id',name='ux_outreach_sender_scope'), sa.CheckConstraint('version >= 1 AND synthetic', name='synthetic'),))
    sa.Index('ux_outreach_one_sender',sender.c.organization_id,unique=True,sqlite_where=sender.c.ready == sa.true(),postgresql_where=sender.c.ready == sa.true())
    control = table('outreach_controls', C('organization_id', I, sa.ForeignKey('organizations.id', ondelete='RESTRICT'),primary_key=True),
        C('disabled',sa.Boolean,nullable=False),C('epoch',I,nullable=False),constraints=(sa.CheckConstraint('epoch >= 1',name='epoch'),))
    guard = table('outreach_recipient_guards',C('organization_id',I,sa.ForeignKey('organizations.id',ondelete='RESTRICT'),primary_key=True),
        C('address_key',S(64),primary_key=True),C('epoch',I,nullable=False),C('last_claim_at',AuditUTCDateTime(),nullable=True))
    evidence = table('outreach_eligibility_evidence',C('id',S(36),primary_key=True),C('organization_id',I,nullable=False),C('lead_id',I,nullable=False),
        C('address_key',S(64),nullable=False),C('synthetic',sa.Boolean,nullable=False),C('provenance',S(128),nullable=False),
        C('jurisdiction',S(8),nullable=False),C('consent',sa.Boolean,nullable=False),C('expires_at',AuditUTCDateTime(),nullable=False),C('occurred_at',AuditUTCDateTime(),nullable=False),
        constraints=(F(['organization_id','lead_id'],['leads.organization_id','leads.id'],ondelete='RESTRICT'),sa.CheckConstraint('synthetic',name='synthetic')))
    suppression = table('outreach_suppressions',C('id',S(36),primary_key=True),C('organization_id',I,sa.ForeignKey('organizations.id',ondelete='RESTRICT'),nullable=False),
        C('address_key',S(64),nullable=False),C('reason',S(32),nullable=False),C('occurred_at',AuditUTCDateTime(),nullable=False),C('actor_id',I,sa.ForeignKey('users.id',ondelete='RESTRICT'),nullable=False),
        constraints=(sa.CheckConstraint("reason IN ('OPT_OUT','COMPLAINT','HARD_BOUNCE','INVALID','ADMIN','ORGANIZATION','GLOBAL_FIXTURE')",name='reason'),))
    quota = table('outreach_quota_buckets',C('organization_id',I,sa.ForeignKey('organizations.id',ondelete='RESTRICT'),primary_key=True),
        C('sender_identity_id',S(36),primary_key=True),C('utc_day',S(10),primary_key=True),C('used',I,nullable=False),
        constraints=(F(['organization_id','sender_identity_id'],['outreach_sender_identities.organization_id','outreach_sender_identities.id'],ondelete='RESTRICT'),sa.CheckConstraint('used BETWEEN 0 AND 20',name='cap')))
    message = table('outbound_messages',C('id',S(36),primary_key=True),C('organization_id',I,nullable=False),C('lead_id',I,nullable=False),C('decision_id',S(36),nullable=False),C('source_action_id',S(36)),C('replaces_message_id',S(36)),
        C('sender_identity_id',S(36),nullable=False),C('snapshot',sa.Text,nullable=False),C('snapshot_sha256',S(64),nullable=False),C('preparation_key',S(36),nullable=False),
        C('prepared_by',I,sa.ForeignKey('users.id',ondelete='RESTRICT'),nullable=False),C('created_at',AuditUTCDateTime(),nullable=False),C('status',S(32),nullable=False),C('version',I,nullable=False),
        C('approved_at',AuditUTCDateTime()),C('approved_by',I,sa.ForeignKey('users.id',ondelete='RESTRICT')),
        constraints=(F(['organization_id','lead_id','decision_id'],['decision_ledger.organization_id','decision_ledger.lead_id','decision_ledger.id'],ondelete='RESTRICT'),
        F(['organization_id','sender_identity_id'],['outreach_sender_identities.organization_id','outreach_sender_identities.id'],ondelete='RESTRICT'),
        F(['organization_id','lead_id','source_action_id'],['follow_up_actions.organization_id','follow_up_actions.lead_id','follow_up_actions.id'],ondelete='RESTRICT'),
        F(['organization_id','lead_id','replaces_message_id'],['outbound_messages.organization_id','outbound_messages.lead_id','outbound_messages.id'],ondelete='RESTRICT'),
        sa.UniqueConstraint('organization_id','lead_id','id',name='ux_outreach_message_scope'),sa.UniqueConstraint('organization_id','preparation_key',name='ux_outreach_preparation'),
        sa.CheckConstraint('version >= 1 AND length(snapshot_sha256) = 64 AND length(snapshot) <= 65536',name='version'),
        sa.CheckConstraint("status IN ('DRAFT','READY_FOR_REVIEW','APPROVED','REJECTED','CANCELLED','SEND_AUTHORIZED','SUBMITTING','SUBMITTED','FAILED_NO_ACCEPTANCE','SUBMISSION_UNKNOWN')",name='state'),
        sa.CheckConstraint('((approved_at IS NULL AND approved_by IS NULL) OR (approved_at IS NOT NULL AND approved_by IS NOT NULL AND approved_by <> prepared_by))',name='no_self_review')))
    sa.Index('ux_outreach_active',message.c.organization_id,message.c.lead_id,message.c.decision_id,message.c.sender_identity_id,unique=True,
        sqlite_where=message.c.status.not_in(['REJECTED','CANCELLED']),postgresql_where=message.c.status.not_in(['REJECTED','CANCELLED']))
    sa.Index('ix_outreach_lead_time',message.c.organization_id,message.c.lead_id,message.c.created_at,message.c.id)
    attempt = table('outreach_delivery_attempts',C('id',S(36),primary_key=True),C('organization_id',I,nullable=False),C('lead_id',I,nullable=False),C('message_id',S(36),nullable=False,unique=True),
        C('idempotency_key',S(36),nullable=False),C('authorized_by',I,sa.ForeignKey('users.id',ondelete='RESTRICT'),nullable=False),C('started_at',AuditUTCDateTime(),nullable=False),
        C('result',S(32),nullable=False),C('provider_reference',S(64),unique=True),
        constraints=(F(['organization_id','lead_id','message_id'],['outbound_messages.organization_id','outbound_messages.lead_id','outbound_messages.id'],ondelete='RESTRICT'),
        sa.UniqueConstraint('organization_id','id',name='ux_outreach_attempt_scope'),sa.UniqueConstraint('organization_id','idempotency_key',name='ux_outreach_attempt_key'),sa.CheckConstraint("result IN ('SUBMITTING','SUBMITTED','FAILED_NO_ACCEPTANCE','SUBMISSION_UNKNOWN')",name='state')))
    delivery = table('outreach_delivery_events',C('id',S(36),primary_key=True),C('organization_id',I,nullable=False),C('attempt_id',S(36),nullable=False),
        C('occurred_at',AuditUTCDateTime(),nullable=False),C('kind',S(32),nullable=False),C('simulation',sa.Boolean,nullable=False),C('payload_digest',S(64)),C('source_event_id',S(36)),
        constraints=(F(['organization_id','attempt_id'],['outreach_delivery_attempts.organization_id','outreach_delivery_attempts.id'],ondelete='RESTRICT'),
        sa.CheckConstraint("simulation AND kind IN ('SUBMITTED','DELIVERED','BOUNCED','COMPLAINED','FAILED_NO_ACCEPTANCE','SUBMISSION_UNKNOWN','EVIDENCE_CONFLICT')",name='synthetic')))
    return dict(SenderIdentity=sender,OutreachControl=control,RecipientGuard=guard,OutreachEligibilityEvidence=evidence,OutreachSuppression=suppression,
        OutreachQuotaBucket=quota,OutboundMessage=message,DeliveryAttempt=attempt,ProviderDeliveryEvent=delivery)

from backend.database.base import Base
globals().update(define_outreach(Base.metadata))
