"""Repeating internal tasks and editorial profile associations."""

import hashlib
from datetime import datetime, timedelta, timezone as utc_zone
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException
from psycopg.errors import UniqueViolation
from pydantic import AwareDatetime, Field, field_validator

from social.auth import actor, editor
from social.db import connect
from social.domain import (
    TaskIn,
    Input,
    Brief,
    Positive,
    PageSize,
    Offset,
    bounded,
    conflict,
    required,
    event,
    principal,
    persona_exists,
    lookup_profile,
)

router = APIRouter(prefix="/api")


class ScheduleIn(TaskIn):
    frequency: Literal["daily", "weekly"]
    next_run_at: AwareDatetime
    timezone: Annotated[str, Field(min_length=1, max_length=100)] = "Asia/Jerusalem"

    @field_validator("timezone")
    @classmethod
    def supported_timezone(cls, value):
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError):
            raise ValueError("Use an IANA timezone name") from None
        return value

    @field_validator("next_run_at")
    @classmethod
    def valid_date(cls, value):
        if not 1970 <= value.year <= 9998:
            raise ValueError("Date out of range")
        return value


@router.get("/schedules")
def schedules(limit: PageSize = 100, offset: Offset = 0, who=Depends(actor)):
    with connect() as c:
        return c.execute(
            """SELECT id,workspace_id,persona_id,title,brief,kind,frequency,timezone,anchor,next_run_at,active
                         FROM task_schedules WHERE workspace_id=%s ORDER BY id DESC LIMIT %s OFFSET %s""",
            [who["workspace_id"], *bounded(limit, offset)],
        ).fetchall()


@router.post("/schedules")
def add_schedule(data: ScheduleIn, who=Depends(editor)):
    with connect() as c:
        persona_exists(c, who, data.persona_id)
        key = hashlib.sha256(data.model_dump_json().encode()).hexdigest()
        row = c.execute(
            """INSERT INTO task_schedules(workspace_id,persona_id,kind,title,brief,frequency,timezone,anchor,next_run_at,fingerprint)
                         VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(workspace_id,fingerprint) DO NOTHING RETURNING *""",
            (
                who["workspace_id"],
                data.persona_id,
                data.kind,
                data.title,
                data.brief,
                data.frequency,
                data.timezone,
                data.next_run_at,
                data.next_run_at,
                key,
            ),
        ).fetchone()
        if not row:
            return c.execute(
                "SELECT * FROM task_schedules WHERE workspace_id=%s AND fingerprint=%s",
                (who["workspace_id"], key),
            ).fetchone()
        event(
            c,
            who["workspace_id"],
            data.persona_id,
            "schedule.created",
            row["id"],
            row["title"],
            principal(who),
        )
        return row


def occurrence_window(row, now):
    """Most recent and next wall-clock occurrences. Spring gaps move forward, autumn folds use the first occurrence."""
    tz = ZoneInfo(row["timezone"])
    anchor = row["anchor"].astimezone(tz)
    step = 7 if row["frequency"] == "weekly" else 1
    today = now.astimezone(tz).date()
    n = (today - anchor.date()).days // step

    def at(i):
        if i == 0:
            return row["anchor"]
        day = anchor.date() + timedelta(days=i * step)
        local = datetime.combine(day, anchor.time(), tzinfo=tz).replace(fold=0)
        return local.astimezone(utc_zone.utc)

    if at(n) > now:
        n -= 1
    return at(n), at(n + 1)


def set_active(who, id, active):
    with connect() as c:
        row = required(
            c.execute(
                """SELECT *,now() AS db_now FROM task_schedules
                              WHERE workspace_id=%s AND id=%s FOR UPDATE""",
                (who["workspace_id"], id),
            ).fetchone()
        )
        if row["active"] == active:
            return row
        next_at = row["next_run_at"]
        if active and next_at <= row["db_now"]:
            _, next_at = occurrence_window(row, row["db_now"])
        updated = c.execute(
            "UPDATE task_schedules SET active=%s,next_run_at=%s WHERE id=%s RETURNING *",
            (active, next_at, id),
        ).fetchone()
        event(
            c,
            who["workspace_id"],
            row["persona_id"],
            "schedule.resumed" if active else "schedule.paused",
            id,
            row["title"],
            principal(who),
        )
        return updated


@router.post("/schedules/{id}/pause")
def pause(id: int, who=Depends(editor)):
    return set_active(who, id, False)


@router.post("/schedules/{id}/resume")
def resume(id: int, who=Depends(editor)):
    return set_active(who, id, True)


def emit_due(c):
    row = c.execute("""SELECT *,now() AS db_now FROM task_schedules WHERE active AND next_run_at<=now()
                   ORDER BY next_run_at,id FOR UPDATE SKIP LOCKED LIMIT 1""").fetchone()
    if not row:
        return False
    latest, future = occurrence_window(row, row["db_now"])
    task = c.execute(
        """INSERT INTO tasks(workspace_id,persona_id,kind,title,brief,schedule_id,scheduled_for)
                   VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(schedule_id,scheduled_for)
                   WHERE schedule_id IS NOT NULL DO NOTHING RETURNING id""",
        (
            row["workspace_id"],
            row["persona_id"],
            row["kind"],
            row["title"],
            row["brief"],
            row["id"],
            latest,
        ),
    ).fetchone()
    if task:
        event(
            c,
            row["workspace_id"],
            row["persona_id"],
            "task.created",
            task["id"],
            row["title"],
            "scheduler",
        )
    c.execute(
        "UPDATE task_schedules SET next_run_at=%s WHERE id=%s", (future, row["id"])
    )
    return True


RelationKind = Literal["shared_owner", "editorial"]


class RelationIn(Input):
    source_profile_id: Positive
    target_profile_id: Positive
    kind: RelationKind
    note: Brief = ""


class RelationEdit(Input):
    kind: RelationKind
    note: Brief = ""
    revision: Positive


_RELATIONS = """SELECT r.*,a.handle AS source_handle,b.handle AS target_handle,a.platform AS source_platform,
 b.platform AS target_platform,a.persona_id AS source_persona_id,b.persona_id AS target_persona_id
 FROM profile_relationships r JOIN profiles a ON a.id=r.source_profile_id JOIN profiles b ON b.id=r.target_profile_id
 WHERE r.workspace_id=%s"""


@router.get("/relationships")
def relationships(limit: PageSize = 100, offset: Offset = 0, who=Depends(actor)):
    with connect() as c:
        return c.execute(
            _RELATIONS + " ORDER BY r.id DESC LIMIT %s OFFSET %s",
            [who["workspace_id"], *bounded(limit, offset)],
        ).fetchall()


def relationship_event(c, who, row, verb):
    for persona in {row["source_persona_id"], row["target_persona_id"]}:
        event(
            c,
            who["workspace_id"],
            persona,
            "relationship." + verb,
            row["id"],
            row["kind"],
            principal(who),
        )


@router.post("/relationships")
def add_relationship(data: RelationIn, who=Depends(editor)):
    a, b = sorted((data.source_profile_id, data.target_profile_id))
    if a == b:
        raise HTTPException(422, "Choose two different profiles")
    with connect() as c:
        for id in (a, b):
            lookup_profile(c, who, id)
        args = (who["workspace_id"], a, b, data.kind)
        inserted = c.execute(
            """INSERT INTO profile_relationships(workspace_id,source_profile_id,target_profile_id,kind,note)
               VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id""",
            args + (data.note,),
        ).fetchone()
        row = required(
            c.execute(
                _RELATIONS
                + " AND r.source_profile_id=%s AND r.target_profile_id=%s AND r.kind=%s",
                args,
            ).fetchone()
        )
        if not inserted and row["note"] != data.note:
            raise conflict(
                "Association exists. Read the current revision before editing."
            )
        if inserted:
            relationship_event(c, who, row, "created")
        return row


@router.put("/relationships/{id}")
def edit_relationship(id: int, data: RelationEdit, who=Depends(editor)):
    try:
        with connect() as c:
            key = (who["workspace_id"], id)
            row = required(
                c.execute(_RELATIONS + " AND r.id=%s FOR UPDATE OF r", key).fetchone()
            )
            if row["kind"] == data.kind and row["note"] == data.note:
                return row
            if row["revision"] != data.revision:
                raise conflict("Relationship changed. Reload before editing.")
            c.execute(
                "UPDATE profile_relationships SET kind=%s,note=%s,revision=revision+1,updated_at=now() WHERE id=%s",
                (data.kind, data.note, id),
            )
            row = c.execute(_RELATIONS + " AND r.id=%s", key).fetchone()
            relationship_event(c, who, row, "updated")
            return row
    except UniqueViolation:
        raise conflict("The same relationship already exists for this pair") from None


@router.delete("/relationships/{id}")
def remove_relationship(id: int, who=Depends(editor)):
    with connect() as c:
        row = c.execute(
            _RELATIONS + " AND r.id=%s FOR UPDATE OF r", (who["workspace_id"], id)
        ).fetchone()
        if row:
            c.execute("DELETE FROM profile_relationships WHERE id=%s", (id,))
            relationship_event(c, who, row, "deleted")
        return {"ok": True}


@router.get("/drafts/{id}")
def draft_detail(id: Positive, who=Depends(actor)):
    with connect() as c:
        return required(
            c.execute(
                "SELECT * FROM drafts WHERE workspace_id=%s AND id=%s",
                (who["workspace_id"], id),
            ).fetchone()
        )


def clean_expired(c):
    due = c.execute("""INSERT INTO worker_health(name,last_tick) VALUES('auth.cleanup',now())
        ON CONFLICT(name) DO UPDATE SET last_tick=excluded.last_tick
        WHERE worker_health.last_tick<now()-interval '1 hour' RETURNING last_tick""").fetchone()
    if not due:
        return
    for table, key, where in [
        ("sessions", "digest", "expires_at<=now()"),
        ("login_challenge_uses", "digest", "expires_at<=now()"),
        ("oauth_requests", "digest", "expires_at<=now()"),
        (
            "login_limits",
            "ip",
            "started_at<now()-interval '2 days' AND (blocked_until IS NULL OR blocked_until<=now())",
        ),
    ]:
        # A batch per table bounds WAL and lock pressure even after a long outage.
        c.execute(f"""DELETE FROM {table} WHERE {key} IN (SELECT {key} FROM {table}
                   WHERE {where} LIMIT 500 FOR UPDATE SKIP LOCKED)""")
