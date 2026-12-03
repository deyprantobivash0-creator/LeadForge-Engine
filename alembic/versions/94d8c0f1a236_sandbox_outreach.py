"""Tenant-safe synthetic outreach; new additive sandbox storage only."""
from alembic import op
import sqlalchemy as sa
revision = '94d8c0f1a236'
down_revision = '83c7b9e0f125'
branch_labels = None
depends_on = None
"""Frozen additive sandbox schema; customer references are composite tenant keys."""
import sqlalchemy as sa
def AuditUTCDateTime():
    return sa.DateTime(timezone=True)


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


def upgrade():
    bind = op.get_bind()
    metadata = sa.MetaData(naming_convention={'ix':'ix_%(column_0_label)s','uq':'uq_%(table_name)s_%(column_0_name)s','ck':'ck_%(table_name)s_%(constraint_name)s','fk':'fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s','pk':'pk_%(table_name)s'})
    metadata.reflect(bind=bind)
    tables = define_outreach(metadata)
    for table in tables.values():
        table.create(bind)
    # Database-level immutable snapshots/evidence; no history rewriting.
    payload = ['id','organization_id','lead_id','decision_id','source_action_id','replaces_message_id','sender_identity_id','snapshot','snapshot_sha256','preparation_key','prepared_by','created_at']
    immutable = ['outreach_delivery_events','outreach_suppressions','outreach_eligibility_evidence']
    if bind.dialect.name == 'sqlite':
        op.execute("CREATE TRIGGER outreach_payload BEFORE UPDATE OF " + ','.join(payload) + " ON outbound_messages BEGIN SELECT RAISE(ABORT,'Immutable outreach snapshot'); END")
        for table in immutable + ['outbound_messages','outreach_delivery_attempts']:
            op.execute(f"CREATE TRIGGER {table}_no_delete BEFORE DELETE ON {table} BEGIN SELECT RAISE(ABORT,'Outreach evidence deletion forbidden'); END")
        for table in immutable:
            op.execute(f"CREATE TRIGGER {table}_no_update BEFORE UPDATE ON {table} BEGIN SELECT RAISE(ABORT,'Immutable outreach evidence'); END")
    elif bind.dialect.name == 'postgresql':
        op.execute("CREATE FUNCTION lf_outreach_immutable_v1() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'Immutable outreach evidence'; END $$")
        for table in immutable + ['outbound_messages','outreach_delivery_attempts']:
            op.execute(f"CREATE TRIGGER {table}_no_delete BEFORE DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION lf_outreach_immutable_v1()")
        for table in immutable:
            op.execute(f"CREATE TRIGGER {table}_no_update BEFORE UPDATE ON {table} FOR EACH ROW EXECUTE FUNCTION lf_outreach_immutable_v1()")
        op.execute("CREATE TRIGGER outreach_payload BEFORE UPDATE OF " + ','.join(payload) + " ON outbound_messages FOR EACH ROW EXECUTE FUNCTION lf_outreach_immutable_v1()")
    else:
        raise RuntimeError('Unsupported outreach dialect')
    # Control versions and delivery-attempt settlement are monotonic in storage.
    legal = "((OLD.status='DRAFT' AND NEW.status IN ('READY_FOR_REVIEW','CANCELLED')) OR (OLD.status='READY_FOR_REVIEW' AND NEW.status IN ('APPROVED','REJECTED','CANCELLED')) OR (OLD.status='APPROVED' AND NEW.status IN ('SEND_AUTHORIZED','CANCELLED')) OR (OLD.status='SEND_AUTHORIZED' AND NEW.status IN ('SUBMITTING','CANCELLED')) OR (OLD.status IN ('SUBMITTING','SUBMISSION_UNKNOWN') AND NEW.status IN ('SUBMITTED','FAILED_NO_ACCEPTANCE','SUBMISSION_UNKNOWN')) OR (OLD.status=NEW.status AND OLD.status IN ('SUBMITTED','FAILED_NO_ACCEPTANCE'))) AND NEW.version=OLD.version+1"
    if bind.dialect.name == 'sqlite':
        op.execute("CREATE TRIGGER outreach_state BEFORE UPDATE OF status,version ON outbound_messages WHEN NOT ("+legal+") BEGIN SELECT RAISE(ABORT,'Invalid outreach transition'); END")
        op.execute("CREATE TRIGGER outreach_attempt_state BEFORE UPDATE ON outreach_delivery_attempts WHEN OLD.result NOT IN ('SUBMITTING','SUBMISSION_UNKNOWN') BEGIN SELECT RAISE(ABORT,'Settled attempt is immutable'); END")
    else:
        op.execute("CREATE FUNCTION lf_outreach_state_v1() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF NOT ("+legal+") THEN RAISE EXCEPTION 'Invalid outreach transition'; END IF; RETURN NEW; END $$")
        op.execute("CREATE TRIGGER outreach_state BEFORE UPDATE OF status,version ON outbound_messages FOR EACH ROW EXECUTE FUNCTION lf_outreach_state_v1()")
        op.execute("CREATE FUNCTION lf_outreach_attempt_v1() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF OLD.result NOT IN ('SUBMITTING','SUBMISSION_UNKNOWN') THEN RAISE EXCEPTION 'Settled attempt is immutable'; END IF; RETURN NEW; END $$")
        op.execute("CREATE TRIGGER outreach_attempt_state BEFORE UPDATE ON outreach_delivery_attempts FOR EACH ROW EXECUTE FUNCTION lf_outreach_attempt_v1()")
    if bind.dialect.name=='sqlite':
        op.execute("CREATE TRIGGER outreach_approval BEFORE UPDATE OF approved_at,approved_by ON outbound_messages WHEN OLD.approved_at IS NOT NULL BEGIN SELECT RAISE(ABORT,'Immutable approval'); END")
        op.execute("CREATE TRIGGER outreach_attempt_identity BEFORE UPDATE OF id,organization_id,lead_id,message_id,idempotency_key,authorized_by,started_at ON outreach_delivery_attempts BEGIN SELECT RAISE(ABORT,'Immutable attempt identity'); END")
    else:
        op.execute("CREATE FUNCTION lf_outreach_approval_v1() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF OLD.approved_at IS NOT NULL THEN RAISE EXCEPTION 'Immutable approval'; END IF; RETURN NEW; END $$")
        op.execute("CREATE TRIGGER outreach_approval BEFORE UPDATE OF approved_at,approved_by ON outbound_messages FOR EACH ROW EXECUTE FUNCTION lf_outreach_approval_v1()")
        op.execute("CREATE TRIGGER outreach_attempt_identity BEFORE UPDATE OF id,organization_id,lead_id,message_id,idempotency_key,authorized_by,started_at ON outreach_delivery_attempts FOR EACH ROW EXECUTE FUNCTION lf_outreach_immutable_v1()")
    extend_audit()


CANONICAL_AUDIT = {'ck_audit_events_target': "((action IN ('lead.create','lead.lifecycle.change','lead.followup.prepare','lead.followup.review','lead.followup.execute','lead.outreach.prepare','lead.outreach.review','lead.outreach.send','lead.outreach.control') AND target_type = 'lead') OR (action = 'lead.import' AND target_type = 'lead_import')) AND ((outcome = 'SUCCEEDED' AND target_id IS NOT NULL) OR (outcome = 'DENIED' AND target_id IS NULL))", 'ck_audit_events_domains': "event_type IN ('business.command.completed','permission.denied','security.command.rejected') AND action IN ('lead.create','lead.lifecycle.change','lead.import','lead.followup.prepare','lead.followup.review','lead.followup.execute','lead.outreach.prepare','lead.outreach.review','lead.outreach.send','lead.outreach.control') AND outcome IN ('SUCCEEDED','DENIED') AND reason_code IN ('COMMAND_COMPLETED','ACTION_PERMISSION_DENIED','EXECUTION_TENANT_MISMATCH') AND principal_type IN ('USER','SYSTEM','AGENT','WORKFLOW','INTEGRATION') AND (delegated_by_type IS NULL OR delegated_by_type IN ('USER','SYSTEM','AGENT','WORKFLOW','INTEGRATION')) AND target_type IN ('lead','lead_import') AND (authority_role IS NULL OR authority_role IN ('owner','admin','member'))"}

def extend_audit():
    bind = op.get_bind()
    new = ",".join("'lead.outreach." + a + "'" for a in ['prepare','review','send','control'])
    changes = {}
    for c in sa.inspect(bind).get_check_constraints('audit_events'):
        if c['name'] in ['ck_audit_events_domains','ck_audit_events_target']:
            changes[c['name']] = CANONICAL_AUDIT[c['name']]
    if len(changes) != 2:raise RuntimeError('Expected audit constraints missing')
    triggers = list(bind.execute(sa.text("SELECT sql FROM sqlite_master WHERE type='trigger' AND tbl_name='audit_events'" )).scalars()) if bind.dialect.name == 'sqlite' else []
    with op.batch_alter_table('audit_events', recreate='always' if bind.dialect.name == 'sqlite' else 'auto') as batch:
        for name, sql in changes.items():
            batch.drop_constraint(op.f(name),type_='check');batch.create_check_constraint(op.f(name),sql)
    for sql in triggers:op.execute(sql)


def downgrade():
    bind=op.get_bind()
    names=['outreach_delivery_events','outreach_delivery_attempts','outbound_messages','outreach_quota_buckets','outreach_suppressions','outreach_eligibility_evidence','outreach_recipient_guards','outreach_controls','outreach_sender_identities']
    if any(bind.scalar(sa.text('SELECT count(*) FROM '+n)) for n in names) or bind.scalar(sa.text("SELECT count(*) FROM audit_events WHERE action LIKE 'lead.outreach.%'")):
        raise RuntimeError('Downgrade would erase outreach evidence; disable forward')
    for name in names:op.drop_table(name)
    if bind.dialect.name=='postgresql':
        for name in ['lf_outreach_immutable_v1','lf_outreach_state_v1','lf_outreach_attempt_v1','lf_outreach_approval_v1']:op.execute('DROP FUNCTION '+name+'()')
    changes=dict(CANONICAL_AUDIT)
    triggers=list(bind.execute(sa.text("SELECT sql FROM sqlite_master WHERE type='trigger' AND tbl_name='audit_events'")).scalars()) if bind.dialect.name=='sqlite' else []
    with op.batch_alter_table('audit_events',recreate='always' if bind.dialect.name=='sqlite' else 'auto') as batch:
        for name,sql in changes.items():
            for action in ['prepare','review','send','control']:sql=sql.replace(",'lead.outreach."+action+"'",'')
            batch.drop_constraint(op.f(name),type_='check');batch.create_check_constraint(op.f(name),sql)
    for sql in triggers:op.execute(sql)
