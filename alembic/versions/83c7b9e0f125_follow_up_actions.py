"""Internal human-approved actions; preserve existing audit rows and constraints.

Revision ID: 83c7b9e0f125
Revises: 72b6a8d9e014
"""
from alembic import op
import sqlalchemy as sa

revision = "83c7b9e0f125"
down_revision = "72b6a8d9e014"
branch_labels = None
depends_on = None

OLD_ACTIONS = "'lead.create','lead.lifecycle.change','lead.import'"
NEW_ACTIONS = OLD_ACTIONS + ",'lead.followup.prepare','lead.followup.review','lead.followup.execute'"
OLD_TARGET = "action IN ('lead.create','lead.lifecycle.change')"
NEW_TARGET = "action IN ('lead.create','lead.lifecycle.change','lead.followup.prepare','lead.followup.review','lead.followup.execute')"


def audit_constraints(reverse=False):
    bind = op.get_bind()
    constraints = ([{"name": "ck_audit_events_" + suffix} for suffix in ("domains", "target")]
        if op.get_context().as_sql and bind.dialect.name == "postgresql"
        else sa.inspect(bind).get_check_constraints("audit_events"))
    canonical = {'domains': "event_type IN ('business.command.completed','permission.denied','security.command.rejected') AND action IN ('lead.create','lead.lifecycle.change','lead.import') AND outcome IN ('SUCCEEDED','DENIED') AND reason_code IN ('COMMAND_COMPLETED','ACTION_PERMISSION_DENIED','EXECUTION_TENANT_MISMATCH') AND principal_type IN ('USER','SYSTEM','AGENT','WORKFLOW','INTEGRATION') AND (delegated_by_type IS NULL OR delegated_by_type IN ('USER','SYSTEM','AGENT','WORKFLOW','INTEGRATION')) AND target_type IN ('lead','lead_import') AND (authority_role IS NULL OR authority_role IN ('owner','admin','member'))", 'target': "((action IN ('lead.create','lead.lifecycle.change') AND target_type = 'lead') OR (action = 'lead.import' AND target_type = 'lead_import')) AND ((outcome = 'SUCCEEDED' AND target_id IS NOT NULL) OR (outcome = 'DENIED' AND target_id IS NULL))"}
    changes = {}
    for item in constraints:
        for suffix, old in canonical.items():
            if item['name'] == 'ck_audit_events_' + suffix:
                changes[item['name']] = old if reverse else old.replace(OLD_ACTIONS, NEW_ACTIONS).replace(OLD_TARGET, NEW_TARGET)
    if len(changes) != 2:
        raise RuntimeError("Expected named audit constraints missing.")
    triggers = []
    if bind.dialect.name == "sqlite":
        triggers = list(bind.execute(sa.text("SELECT sql FROM sqlite_master WHERE type='trigger' AND tbl_name='audit_events'" )).scalars())
    with op.batch_alter_table("audit_events", recreate="always" if bind.dialect.name == "sqlite" else "auto") as batch:
        for name, sql in changes.items():
            batch.drop_constraint(op.f(name), type_="check")
            batch.create_check_constraint(op.f(name), sql)
    for sql in triggers:
        op.execute(sql)


def upgrade():
    if op.get_bind().dialect.name not in {"sqlite", "postgresql"}:
        raise RuntimeError("Unsupported action storage dialect.")
    audit_constraints()
    op.create_table("follow_up_actions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("lead_id", sa.Integer(), nullable=False),
        sa.Column("decision_id", sa.String(36), nullable=False),
        sa.Column("action_type", sa.String(40), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("prepared_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("prepared_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.ForeignKeyConstraint(["organization_id", "lead_id", "decision_id"],
            ["decision_ledger.organization_id", "decision_ledger.lead_id", "decision_ledger.id"], ondelete="RESTRICT"),
        sa.CheckConstraint("action_type = 'CREATE_INTERNAL_FOLLOW_UP_TASK'", name=op.f("ck_follow_up_actions_supported_type")),
        sa.CheckConstraint("status IN ('PREPARED','APPROVED','REJECTED','EXECUTING','SUCCEEDED','FAILED')", name=op.f("ck_follow_up_actions_state")),
        sa.CheckConstraint("revision >= 1 AND length(title) BETWEEN 1 AND 200 AND length(id) = 36", name=op.f("ck_follow_up_actions_bounds")),
    )
    op.create_index("ux_follow_up_scope", "follow_up_actions", ["organization_id", "lead_id", "id"], unique=True)
    op.create_index("ux_follow_up_active_decision", "follow_up_actions", ["organization_id", "decision_id", "action_type"],
        unique=True, sqlite_where=sa.text("status <> 'REJECTED'"), postgresql_where=sa.text("status <> 'REJECTED'"))
    op.create_table("internal_follow_up_tasks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("lead_id", sa.Integer(), nullable=False),
        sa.Column("action_id", sa.String(36), nullable=False, unique=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.ForeignKeyConstraint(["organization_id", "lead_id", "action_id"],
            ["follow_up_actions.organization_id", "follow_up_actions.lead_id", "follow_up_actions.id"], ondelete="RESTRICT"),
    )
    if op.get_bind().dialect.name == "postgresql":
        op.execute("""CREATE FUNCTION lf_internal_task_immutable_v1() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'Internal result is immutable.' USING ERRCODE = '23514'; RETURN OLD; END; $$""")
        op.execute("CREATE TRIGGER internal_task_immutable BEFORE UPDATE OR DELETE ON internal_follow_up_tasks FOR EACH ROW EXECUTE FUNCTION lf_internal_task_immutable_v1()")
        op.execute("""CREATE FUNCTION lf_follow_up_payload_v1() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'Action deletion forbidden.';
            ELSIF (to_jsonb(NEW) - 'status' - 'revision') IS DISTINCT FROM (to_jsonb(OLD) - 'status' - 'revision') THEN
            RAISE EXCEPTION 'Prepared payload is immutable.'; END IF; RETURN NEW; END; $$""")
        op.execute("CREATE TRIGGER follow_up_payload BEFORE UPDATE OR DELETE ON follow_up_actions FOR EACH ROW EXECUTE FUNCTION lf_follow_up_payload_v1()")
    else:
        for operation in ("UPDATE", "DELETE"):
            op.execute(f"CREATE TRIGGER internal_task_no_{operation.lower()} BEFORE {operation} ON internal_follow_up_tasks BEGIN SELECT RAISE(ABORT, 'Internal result is immutable.'); END")
        op.execute("CREATE TRIGGER follow_up_no_delete BEFORE DELETE ON follow_up_actions BEGIN SELECT RAISE(ABORT, 'Action deletion forbidden.'); END")
        op.execute("""CREATE TRIGGER follow_up_payload BEFORE UPDATE OF id,organization_id,lead_id,decision_id,action_type,title,prepared_at,prepared_by
            ON follow_up_actions BEGIN SELECT RAISE(ABORT, 'Prepared payload is immutable.'); END""")


def downgrade():
    bind = op.get_bind()
    if bind.scalar(sa.text("SELECT count(*) FROM follow_up_actions")) or bind.scalar(sa.text("SELECT count(*) FROM audit_events WHERE action LIKE 'lead.followup.%'")):
        raise RuntimeError("Downgrade would erase action evidence; export/archive separately before rollback.")
    op.drop_table("internal_follow_up_tasks")
    op.drop_table("follow_up_actions")
    if bind.dialect.name == "postgresql":
        op.execute("DROP FUNCTION lf_internal_task_immutable_v1()")
        op.execute("DROP FUNCTION lf_follow_up_payload_v1()")
    audit_constraints(reverse=True)
