"""Bounded, opt-in publication readback. Only the local publisher can produce a signal."""

from uuid import uuid4

from fastapi import HTTPException

from . import actions, runs, runtime
from .db import connect


def enqueue_publication(db, draft, event_id):
    inserted = db.execute(
        """INSERT INTO publication_signals(workspace_id,persona_id,draft_id,correlation_id,source_event_id,status)
           SELECT p.workspace_id,p.persona_id,%s,%s,%s,'pending' FROM action_policies p
           WHERE (p.workspace_id,p.persona_id,p.profile_id)=(%s,%s,%s) AND p.action_type='post.verify'
             AND p.version=1 AND p.enabled AND 'monitor'=ANY(p.allowed_roles)
           ON CONFLICT(workspace_id,draft_id) DO NOTHING RETURNING correlation_id""",
        (
            draft["id"],
            uuid4(),
            event_id,
            draft["workspace_id"],
            draft["persona_id"],
            draft["profile_id"],
        ),
    ).fetchone()
    if inserted:
        from .actions_publications import observe_publication

        observe_publication(db, draft, event_id)


def consume_signal(db):
    signal = db.execute(
        """SELECT s.*,d.profile_id FROM publication_signals s JOIN drafts d ON d.id=s.draft_id
           WHERE s.status='pending' ORDER BY s.source_event_id LIMIT 1 FOR UPDATE OF s SKIP LOCKED"""
    ).fetchone()
    if not signal:
        return False
    who = {
        "workspace_id": signal["workspace_id"],
        "persona_id": signal["persona_id"],
        "system": "scheduler",
    }
    request = actions.ActionRequest(
        profile_id=signal["profile_id"],
        action_type="post.verify",
        parameters={"draft_id": signal["draft_id"]},
        request_key=str(signal["correlation_id"]),
    )
    try:
        action_id = actions.request_action(who, request, db=db)["id"]
    except HTTPException as exc:
        if exc.status_code not in (403, 404, 409):
            raise
        action_id = None
    db.execute(
        """UPDATE publication_signals SET status=%s,processed_at=now(),action_id=%s WHERE correlation_id=%s""",
        ("consumed" if action_id else "skipped", action_id, signal["correlation_id"]),
    )
    return True


def _server_reader(row):
    return {
        "workspace_id": row["workspace_id"],
        "persona_id": row["persona_id"],
        "runtime_id": 0,
    }


def recover_reader(db):
    stale = db.execute(
        """SELECT * FROM action_executions WHERE runtime_id=0 AND action_type='post.verify'
            AND status IN ('observed','attempted') AND updated_at < clock_timestamp()-interval '2 minutes'
            ORDER BY updated_at LIMIT 5 FOR UPDATE SKIP LOCKED"""
    ).fetchall()
    for row in stale:
        actions.recover_runtime(
            db,
            _server_reader(row),
            row["id"],
            run_id=row["run_id"],
            lease_id=row["lease_id"],
        )


def run_readback():
    with connect() as db:
        row = db.execute(
            """SELECT a.* FROM eligible_action_queue q JOIN action_executions a ON a.id=q.id
               WHERE q.action_type='post.verify' AND q.version=1
               ORDER BY a.id LIMIT 1 FOR UPDATE OF a SKIP LOCKED"""
        ).fetchone()
        if not row:
            return False
        who = _server_reader(row)
        binding = {"run_id": uuid4(), "lease_id": 1}
        for state in ("leased", "running", "attempted"):
            actions.advance_runtime(who, row["id"], state, db=db, **binding)
        probe = actions.prepare_wordpress(who, row["id"], db=db, **binding)
    # Do not hold a database connection while waiting for a remote response.
    result = actions.fetch_wordpress(probe)
    with connect() as db:
        active = db.execute(
            "SELECT status FROM action_executions WHERE id=%s FOR UPDATE", (row["id"],)
        ).fetchone()
        if active["status"] == "attempted":
            try:
                actions.finish_wordpress(
                    who, row["id"], probe, result, db=db, **binding
                )
            except HTTPException as exc:
                if exc.status_code not in (403, 404, 409):
                    raise
                actions.recover_runtime(db, who, row["id"], **binding)
    return True


def tick():
    with connect() as db:
        runtime.record_offline(db)
    with connect() as db:
        runtime.reap_leases(db)
    with connect() as db:
        runs.recover_interrupted(db)
        recover_reader(db)
        consume_signal(db)
    return run_readback()
