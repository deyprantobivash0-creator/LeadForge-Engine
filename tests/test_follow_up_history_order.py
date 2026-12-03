"""P2-F history must retain transition order at a coarse clock boundary."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.orm import Session
from uuid import uuid4

from tests.test_follow_up_actions import ledger_database, ledger_engine, setup, prepared, command


@pytest.mark.parametrize("spacing", [timedelta(0), timedelta(microseconds=1), timedelta(seconds=1)])
def test_history_revision_ties_and_chronology(ledger_engine, monkeypatch, spacing):
    import backend.services.follow_up_action_service as module
    base_time = datetime.now(timezone.utc)
    ticks = iter(base_time + spacing * n for n in range(20))

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return next(ticks)

    monkeypatch.setattr(module, "datetime", Clock)
    case, decision = setup(ledger_engine)
    foreign, _ = setup(ledger_engine)
    import backend.services.audit_event_builder as builder
    ids = iter(sorted([uuid4() for _ in range(4)], reverse=True))
    monkeypatch.setattr(builder, 'uuid4', lambda: next(ids))
    with Session(ledger_engine) as db:
        value = prepared(db, case, decision)
        value = command(db, case, value, "approve")
        done = command(db, case, value, "execute")
        assert [r.revision for r in done.history] == [1, 2, 3, 4]
        assert [r.transition for r in done.history] == ["PREPARED", "APPROVED", "EXECUTING", "SUCCEEDED"]
        assert len({r.event_id for r in done.history}) == 4
        if spacing == timedelta(0):
            assert len({r.occurred_at for r in done.history}) == 1
        for _ in range(3):
            assert module.FollowUpActionService(db).detail(case["principal"], case["ids"]["lead"], value.action.id).history == done.history
        with pytest.raises(Exception) as denied:
            module.FollowUpActionService(db).detail(foreign["principal"], foreign["ids"]["lead"], value.action.id)
        assert denied.value.status_code == 404
