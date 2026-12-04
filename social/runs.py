"""Task handoff and dispatch of explicitly implemented, host-scoped adapters."""

from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import actions, domain, runtime
from .db import connect

router = APIRouter(prefix="/runtime/v1")
HOST = Depends(runtime.host_auth)
DRAFT_CAPABILITY = "orbit_draft"


def get_checkpoint(who, task_id):
    with connect() as db:
        domain.locked_task(db, who, task_id)
        where, args = domain.scope(who)
        return db.execute(
            f"""SELECT task_id,revision,summary,next_step,author,created_at FROM agent_checkpoints
                WHERE {where} AND task_id=%s ORDER BY revision DESC LIMIT 1""",
            args + [task_id],
        ).fetchone() or {"task_id": task_id, "revision": 0}


class Progress(domain.Input):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    expected_revision: int = Field(ge=0, le=2**63 - 2)
    summary: str = Field(min_length=1, max_length=3000)
    next_step: str = Field(min_length=1, max_length=1500)


def save_checkpoint(who, task_id, expected_revision, summary, next_step):
    data = Progress(
        expected_revision=expected_revision, summary=summary, next_step=next_step
    )
    with connect() as db:
        # Serialize updates with the same row used for task claim and takeover.
        task = domain.locked_task(db, who, task_id)
        owner = domain.principal(who)
        if (
            task["owner"] != owner
            or task["status"] != "claimed"
            or not task["lease_active"]
        ):
            raise domain.conflict("Claim the task before saving a checkpoint")
        key = (task["workspace_id"], task["persona_id"], task_id)
        latest = db.execute(
            """SELECT * FROM agent_checkpoints WHERE (workspace_id,persona_id,task_id)=(%s,%s,%s)
               ORDER BY revision DESC LIMIT 1""",
            key,
        ).fetchone()
        current = latest["revision"] if latest else 0
        if current != data.expected_revision:
            if (
                current == data.expected_revision + 1
                and latest["author"] == owner
                and latest["summary"] == data.summary
                and latest["next_step"] == data.next_step
            ):
                return latest
            raise domain.conflict("Checkpoint changed; load the latest revision")
        row = db.execute(
            """INSERT INTO agent_checkpoints(workspace_id,persona_id,task_id,revision,summary,next_step,author)
               VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
            (*key, current + 1, data.summary, data.next_step, owner),
        ).fetchone()
        domain.event(
            db, *key[:2], "task.checkpoint", task_id, f"revision {current + 1}", owner
        )
        return row


class Fence(BaseModel):
    model_config = ConfigDict(extra="forbid")
    identity_id: int = Field(gt=0, le=2**63 - 1)
    generation: int = Field(gt=0, le=2**63 - 1)
    epoch: int = Field(gt=0, le=2**63 - 1)


class Claim(Fence):
    request_key: UUID
    # Descriptive metadata; authority comes from the device grant and destination policy.
    harness: str = Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_.-]*$")


def controller(db, who, body):
    lease = runtime.lock_lease(
        db,
        {**who, "epoch": body.epoch},
        body.identity_id,
        body.generation,
        capability=DRAFT_CAPABILITY,
    )
    return {
        "workspace_id": who["workspace_id"],
        "persona_id": lease["persona_id"],
        "runtime_id": who["host_id"],
    }


def run_view(run):
    return {
        k: run[k]
        for k in (
            "id",
            "action_id",
            "identity_id",
            "generation",
            "status",
            "harness",
            "capability",
        )
    }


def next_action(db, workspace, persona, identity):
    # The same eligibility view powers the idle poll and locked claim. The service
    # rechecks the current grant under locks before dispatch.
    sql = """SELECT a.id FROM eligible_action_queue q
             JOIN action_executions a ON a.id=q.id
             JOIN browser_profile_bindings b ON (b.workspace_id,b.persona_id,b.profile_id)=
                                                (q.workspace_id,q.persona_id,q.profile_id)
             WHERE b.identity_id=%s AND q.workspace_id=%s AND q.persona_id=%s
               AND q.action_type='content.draft.create' AND q.version=1 AND q.strategy='internal_draft'
             ORDER BY a.id LIMIT 1 FOR UPDATE OF a SKIP LOCKED"""
    return db.execute(sql, (identity, workspace, persona)).fetchone()


class Poll(BaseModel):
    model_config = ConfigDict(extra="forbid")
    epoch: runtime.Positive
    identity_ids: list[runtime.Positive] = Field(min_length=1, max_length=128)


@router.post("/runs/ready")
def ready(body: Poll, who=HOST):
    with connect() as db:
        host = runtime.authenticated(db, who, body.epoch)
        requested = list(dict.fromkeys(body.identity_ids))
        owned = db.execute(
            """SELECT id FROM browser_identities WHERE workspace_id=%s AND host_id=%s AND id=ANY(%s)
               ORDER BY id""",
            (who["workspace_id"], who["host_id"], requested),
        ).fetchall()
        if len(owned) != len(requested):
            raise HTTPException(404, "Unknown host identity")
        if host["paused"] or DRAFT_CAPABILITY not in runtime.capabilities(host):
            return {"ready": [], "free": 0}
        occupied = db.execute(
            "SELECT identity_id FROM browser_leases WHERE host_id=%s AND state<>'released'",
            (who["host_id"],),
        ).fetchall()
        free = max(0, host["capacity"] - len(occupied))
        occupied_ids = {row["identity_id"] for row in occupied}
        waiting = [identity for identity in requested if identity not in occupied_ids]
        # Polling is read-only. An idle Windows client creates no leases or audit rows.
        ids = (
            db.execute(
                """SELECT b.identity_id FROM browser_profile_bindings b JOIN eligible_action_queue q
               USING(workspace_id,persona_id,profile_id) WHERE b.workspace_id=%s AND b.identity_id=ANY(%s)
                 AND q.action_type='content.draft.create' AND q.version=1 AND q.strategy='internal_draft'
               GROUP BY b.identity_id ORDER BY min(q.id) LIMIT %s""",
                (host["workspace_id"], waiting, free),
            ).fetchall()
            if free and waiting
            else []
        )
        return {"ready": [r["identity_id"] for r in ids], "free": free}


@router.post("/runs/claim")
def claim(body: Claim, who=HOST):
    with connect() as db:
        principal = controller(db, who, body)
        prior = db.execute(
            "SELECT * FROM agent_runs WHERE host_id=%s AND claim_key=%s",
            (who["host_id"], body.request_key),
        ).fetchone()
        if prior:
            if (prior["identity_id"], prior["generation"], prior["harness"]) != (
                body.identity_id,
                body.generation,
                body.harness,
            ):
                raise domain.conflict("Claim key belongs to another request")
            return {"run": run_view(prior)}
        if db.execute(
            "SELECT id FROM agent_runs WHERE identity_id=%s AND status='active'",
            (body.identity_id,),
        ).fetchone():
            raise domain.conflict("An active run already owns this identity")
        row = next_action(
            db,
            principal["workspace_id"],
            principal["persona_id"],
            body.identity_id,
        )
        if not row:
            return {"run": None}
        run_id = uuid4()
        actions.advance_runtime(
            principal,
            row["id"],
            "leased",
            run_id=run_id,
            lease_id=body.generation,
            db=db,
        )
        run = db.execute(
            """INSERT INTO agent_runs(id,workspace_id,persona_id,action_id,host_id,identity_id,generation,
                       claim_key,harness,capability,status) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'active') RETURNING *""",
            (
                run_id,
                principal["workspace_id"],
                principal["persona_id"],
                row["id"],
                who["host_id"],
                body.identity_id,
                body.generation,
                body.request_key,
                body.harness,
                DRAFT_CAPABILITY,
            ),
        ).fetchone()
        return {"run": run_view(run)}


def bound_run(db, who, run_id, body):
    principal = controller(db, who, body)
    run = domain.required(
        db.execute(
            """SELECT * FROM agent_runs WHERE id=%s AND host_id=%s AND workspace_id=%s AND persona_id=%s
           AND identity_id=%s AND generation=%s FOR UPDATE""",
            (
                run_id,
                who["host_id"],
                principal["workspace_id"],
                principal["persona_id"],
                body.identity_id,
                body.generation,
            ),
        ).fetchone()
    )
    return principal, run


@router.post("/runs/{run_id}/execute")
def execute(run_id: UUID, body: Fence, who=HOST):
    """Only the installed internal-draft adapter is dispatchable in this version."""
    with connect() as db:
        principal, run = bound_run(db, who, run_id, body)
        if run["status"] == "completed":
            outcome = db.execute(
                "SELECT status FROM action_executions WHERE id=%s", (run["action_id"],)
            ).fetchone()
            return dict(run_view(run), action_status=outcome["status"])
        if run["status"] != "active":
            raise domain.conflict("Run is closed")
        action_id = run["action_id"]
        binding = {"run_id": run_id, "lease_id": body.generation, "db": db}
        actions.advance_runtime(principal, action_id, "running", **binding)
        actions.materialize_draft(principal, action_id, **binding)
        outcome = actions.verify_action(principal, action_id, **binding)
        finished = db.execute(
            "UPDATE agent_runs SET status='completed',ended_at=now() WHERE id=%s RETURNING *",
            (run_id,),
        ).fetchone()
        return dict(run_view(finished), action_status=outcome["status"])


@router.post("/runs/{run_id}/cancel")
def cancel(run_id: UUID, body: Fence, who=HOST):
    with connect() as db:
        principal, run = bound_run(db, who, run_id, body)
        if run["status"] == "active":
            actions.recover_runtime(
                db, principal, run["action_id"], run_id=run_id, lease_id=body.generation
            )
            run = db.execute(
                "UPDATE agent_runs SET status='cancelled',ended_at=now() WHERE id=%s RETURNING *",
                (run_id,),
            ).fetchone()
        return run_view(run)


def recover_interrupted(db):
    # Keys in a stale generation are never accepted again. SKIP LOCKED leaves an
    # in-flight transaction to complete before the next sweep considers its run.
    db.execute("""WITH closed AS (
                    SELECT r.id FROM agent_runs r JOIN action_executions a ON a.id=r.action_id
                    WHERE r.status='active' AND a.status IN ('cancelled','invalidated')
                    ORDER BY r.created_at LIMIT 20 FOR UPDATE OF r SKIP LOCKED)
                  UPDATE agent_runs SET status='cancelled',ended_at=now() FROM closed
                  WHERE agent_runs.id=closed.id""")
    stale = db.execute(
        """SELECT r.* FROM agent_runs r
           JOIN browser_leases l ON l.identity_id=r.identity_id AND l.generation=r.generation
           WHERE r.status='active' AND l.state IN ('stopping','quarantined','released')
           ORDER BY r.created_at LIMIT 20 FOR UPDATE OF r SKIP LOCKED"""
    ).fetchall()
    for row in stale:
        who = {
            "workspace_id": row["workspace_id"],
            "persona_id": row["persona_id"],
            "runtime_id": row["host_id"],
        }
        actions.recover_runtime(
            db, who, row["action_id"], run_id=row["id"], lease_id=row["generation"]
        )
        db.execute(
            "UPDATE agent_runs SET status='interrupted',ended_at=now() WHERE id=%s",
            (row["id"],),
        )
        domain.event(
            db,
            row["workspace_id"],
            row["persona_id"],
            "run.interrupted",
            row["action_id"],
            str(row["id"]),
            "scheduler",
        )
    return len(stale)
