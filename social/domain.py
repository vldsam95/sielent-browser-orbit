"""Transactional domain operations shared by the dashboard, worker and MCP."""

from datetime import date, datetime, timezone
import hashlib
import json
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from social import avatars
from pydantic import model_validator
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
)

from social.auth import actor, admin, editor
from social.db import connect

router = APIRouter(prefix="/api")
Short = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=180)
]
Body = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30000)
]
Brief = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]
Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")]
Positive = Annotated[int, Field(gt=0)]
PageSize = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=10_000_000)]
Kind = Literal["content", "reply", "monitor"]


def secure_url(value):
    if not value:
        return value
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme == "https"
            and parsed.hostname
            and not parsed.username
            and not parsed.password
            and not any(c.isspace() or ord(c) < 32 or c == chr(92) for c in value)
        ):
            return value
    except ValueError:
        pass
    raise ValueError("Enter an HTTPS URL without credentials")


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @field_validator("*", mode="before")
    @classmethod
    def db_text(cls, value):
        if isinstance(value, str) and (
            "\x00" in value or any(0xD800 <= ord(ch) <= 0xDFFF for ch in value)
        ):
            raise ValueError("Unsupported text character")
        return value


class PersonaIn(Input):
    name: Short
    kind: Literal["brand", "ai", "creator"] = "brand"
    niche: Annotated[str, Field(max_length=300)] = ""
    brief: Brief = ""
    llm_provider: Literal["openrouter", "gemini", "codex"] | None = None
    llm_model: Annotated[
        str, Field(max_length=200, pattern=r"^[a-zA-Z0-9_./:+-]*$")
    ] = ""
    # Omitted keeps media during a legacy edit. Empty string removes it.
    avatar: Annotated[str, Field(max_length=216000)] | None = None


class PersonaEdit(PersonaIn):
    revision: Positive


class ProfileIn(Input):
    persona_id: Positive
    platform: Slug
    handle: Short
    url: Annotated[str, Field(max_length=2048)] = ""

    _url = field_validator("url")(secure_url)


class DraftIn(Input):
    profile_id: Positive
    title: Short
    body: Body
    follow_up: bool = False
    request_key: (
        Annotated[str, StringConstraints(min_length=1, max_length=160)] | None
    ) = None


class DraftEdit(Input):
    profile_id: Positive
    title: Short
    body: Body
    revision: Positive
    follow_up: bool = False


class Approval(Input):
    revision: Positive
    scheduled_at: AwareDatetime


class LinkIn(Input):
    url: Annotated[str, StringConstraints(min_length=1, max_length=2048)]
    _url = field_validator("url")(secure_url)


class TaskIn(Input):
    persona_id: Positive
    kind: Kind
    title: Short
    brief: Brief = ""


class Outcome(Input):
    result: Body


class WikiIn(Input):
    title: Short
    body: Body
    source: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2048)
    ]
    revision: Annotated[int, Field(ge=0)]


def principal(who):
    if who.get("grant_id") is not None:
        return f"persona-grant:{who['grant_id']}"
    if who.get("agent_id") is not None:
        return f"agent:{who['agent_id']}"
    return f"user:{who['user_id']}"


def conflict(detail):
    return HTTPException(409, detail)


def required(record):
    if record is None:
        raise HTTPException(404, "Record not found")
    return record


def scope(who, table=""):
    prefix = table + "." if table else ""
    predicate = f"{prefix}workspace_id=%s"
    args = [who["workspace_id"]]
    if who.get("persona_id") is not None:
        predicate += f" AND {prefix}persona_id=%s"
        args.append(who["persona_id"])
    return predicate, args


def check_persona(who, persona_id):
    if who.get("persona_id") is not None and who["persona_id"] != persona_id:
        raise HTTPException(404, "Persona not found")


def persona_exists(c, who, persona_id):
    check_persona(who, persona_id)
    return required(
        c.execute(
            "SELECT * FROM personas WHERE workspace_id=%s AND id=%s",
            (who["workspace_id"], persona_id),
        ).fetchone()
    )


def event(c, workspace, persona, kind, entity, detail, author):
    return c.execute(
        """INSERT INTO events(workspace_id,persona_id,kind,entity_id,detail,author)
                 VALUES(%s,%s,%s,%s,%s,%s) RETURNING id""",
        (workspace, persona, kind, entity, detail, author),
    ).fetchone()["id"]


def bounded(limit, offset):
    if not 1 <= limit <= 200 or offset < 0 or offset > 10_000_000:
        raise HTTPException(422, "Invalid page")
    return [limit, offset]


def list_personas(who, limit=100, offset=0, q=""):
    args = [who["workspace_id"]]
    where = "workspace_id=%s"
    if who.get("persona_id") is not None:
        where += " AND id=%s"
        args.append(who["persona_id"])
    if q:
        where += " AND strpos(lower(name || ' ' || niche),lower(%s))>0"
        args.append(q)
    with connect() as c:
        return c.execute(
            f"SELECT * FROM personas WHERE {where} ORDER BY id DESC LIMIT %s OFFSET %s",
            args + bounded(limit, offset),
        ).fetchall()


def list_rows(who, table, limit, offset):
    # Table names and conditions come only from module constants.
    where, args = scope(who)
    if table == "tasks" and who.get("agent_kind"):
        where += " AND kind=%s"
        args.append(who["agent_kind"])
    with connect() as c:
        return c.execute(
            f"SELECT * FROM {table} WHERE {where} ORDER BY id DESC LIMIT %s OFFSET %s",
            args + bounded(limit, offset),
        ).fetchall()


def list_profiles(who, limit=100, offset=0, q=""):
    # Project explicitly: connector/vault schema changes must never expose secrets.
    where, args = scope(who, "p")
    if q:
        where += " AND strpos(lower(p.handle || ' ' || p.platform || ' ' || per.name),lower(%s))>0"
        args.append(q)
    with connect() as c:
        return c.execute(
            f"""SELECT p.id,p.workspace_id,p.persona_id,p.platform,p.handle,p.url,p.created_at FROM profiles p
                            JOIN personas per ON per.id=p.persona_id AND per.workspace_id=p.workspace_id
                            WHERE {where} ORDER BY p.id DESC LIMIT %s OFFSET %s""",
            args + bounded(limit, offset),
        ).fetchall()


def list_events(who, limit=100, offset=0):
    return list_rows(who, "events", limit, offset)


def list_tasks(who, limit=100, offset=0):
    return list_rows(who, "tasks", limit, offset)


def list_drafts(who, limit=100, offset=0):
    return list_rows(who, "drafts", limit, offset)


@router.get("/personas")
def get_personas(
    limit: PageSize = 100,
    offset: Offset = 0,
    who=Depends(actor),
    q: Annotated[str, Query(max_length=240, pattern=r"^[^\x00]*$")] = "",
):
    return list_personas(who, limit, offset, q)


@router.post("/personas")
def create_persona(data: PersonaIn, who=Depends(editor)):
    image = avatars.encode(data.avatar)
    with connect() as c:
        row = c.execute(
            """INSERT INTO personas(workspace_id,name,kind,niche,brief,llm_provider,llm_model,avatar_revision) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)
                         ON CONFLICT DO NOTHING RETURNING *""",
            (
                who["workspace_id"],
                data.name,
                data.kind,
                data.niche,
                data.brief,
                data.llm_provider,
                data.llm_model,
                1 if image else None,
            ),
        ).fetchone()
        if not row:
            raise conflict("Persona name already in use")
        if image:
            avatars.store(c, row, image)
        event(
            c,
            who["workspace_id"],
            row["id"],
            "persona.created",
            row["id"],
            data.name,
            principal(who),
        )
        return row


@router.put("/personas/{id}")
def edit_persona(id: int, data: PersonaEdit, who=Depends(editor)):
    from psycopg.errors import UniqueViolation

    image = avatars.encode(data.avatar)
    try:
        with connect() as c:
            current = persona_exists(c, who, id)
            row = c.execute(
                """UPDATE personas SET name=%s,kind=%s,niche=%s,brief=%s,llm_provider=%s,llm_model=%s,avatar_revision=%s,revision=revision+1
                     WHERE workspace_id=%s AND id=%s AND revision=%s RETURNING *""",
                (
                    data.name,
                    data.kind,
                    data.niche,
                    data.brief,
                    data.llm_provider
                    if "llm_provider" in data.model_fields_set
                    else current["llm_provider"],
                    data.llm_model
                    if "llm_model" in data.model_fields_set
                    else current["llm_model"],
                    current["avatar_revision"]
                    if data.avatar is None
                    else (data.revision + 1 if image else None),
                    who["workspace_id"],
                    id,
                    data.revision,
                ),
            ).fetchone()
            if not row:
                raise conflict("Persona changed. Reload before saving.")
            if data.avatar is not None:
                avatars.store(c, row, image)
            event(
                c,
                who["workspace_id"],
                id,
                "persona.updated",
                id,
                data.name,
                principal(who),
            )
            return row
    except UniqueViolation:
        raise conflict("Persona name already in use")


@router.get("/personas/{id}/avatar")
def persona_avatar(id: Positive, who=Depends(actor)):
    with connect() as c:
        row = c.execute(
            "SELECT image FROM persona_avatars WHERE workspace_id=%s AND persona_id=%s",
            (who["workspace_id"], id),
        ).fetchone()
    if not row:
        raise HTTPException(404)
    return Response(bytes(row["image"]), media_type="image/webp")


@router.get("/profiles")
def get_profiles(
    limit: PageSize = 100,
    offset: Offset = 0,
    who=Depends(actor),
    q: Annotated[str, Query(max_length=240, pattern=r"^[^\x00]*$")] = "",
):
    return list_profiles(who, limit, offset, q)


def create_profile(who, data: ProfileIn):
    with connect() as c:
        persona_exists(c, who, data.persona_id)
        row = c.execute(
            """INSERT INTO profiles(workspace_id,persona_id,platform,handle,url) VALUES(%s,%s,%s,%s,%s)
                          ON CONFLICT DO NOTHING RETURNING id,workspace_id,persona_id,platform,handle,url,created_at""",
            (
                who["workspace_id"],
                data.persona_id,
                data.platform,
                data.handle,
                data.url,
            ),
        ).fetchone()
        if not row:
            raise conflict("Profile already registered")
        c.execute("""INSERT INTO browser_profile_bindings(workspace_id,persona_id,identity_id,profile_id)
            SELECT workspace_id,persona_id,id,%s FROM browser_identities WHERE workspace_id=%s AND persona_id=%s
            AND engine='sielent' ON CONFLICT DO NOTHING""", (row["id"],who["workspace_id"],data.persona_id))
        event(
            c,
            who["workspace_id"],
            data.persona_id,
            "profile.created",
            row["id"],
            data.handle,
            principal(who),
        )
        return row


@router.post("/profiles")
def add_profile(data: ProfileIn, who=Depends(editor)):
    return create_profile(who, data)


@router.get("/drafts")
def get_drafts(limit: PageSize = 100, offset: Offset = 0, who=Depends(actor)):
    return list_drafts(who, limit, offset)


def lookup_profile(c, who, id):
    where, args = scope(who)
    return required(
        c.execute(
            f"SELECT id,persona_id FROM profiles WHERE {where} AND id=%s", args + [id]
        ).fetchone()
    )


def create_draft(who, data: DraftIn):
    with connect() as c:
        profile = lookup_profile(c, who, data.profile_id)
        fingerprint = hashlib.sha256(
            json.dumps(
                data.model_dump(exclude={"request_key"}), sort_keys=True
            ).encode()
        ).hexdigest()
        author = principal(who)
        row = c.execute(
            """INSERT INTO drafts(workspace_id,persona_id,profile_id,title,body,follow_up,requested_by,request_key,request_hash)
                            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)
                            ON CONFLICT (workspace_id,requested_by,request_key) DO NOTHING RETURNING *""",
            (
                who["workspace_id"],
                profile["persona_id"],
                data.profile_id,
                data.title,
                data.body,
                data.follow_up,
                author,
                data.request_key,
                fingerprint,
            ),
        ).fetchone()
        if not row:
            where, args = scope(who)
            existing = c.execute(
                f"SELECT * FROM drafts WHERE {where} AND requested_by=%s AND request_key=%s",
                args + [author, data.request_key],
            ).fetchone()
            if existing and existing["request_hash"] == fingerprint:
                return existing
            raise conflict("Request key already used with different content")
        event(
            c,
            who["workspace_id"],
            row["persona_id"],
            "draft.created",
            row["id"],
            data.title,
            author,
        )
        return row


@router.post("/drafts")
def add_draft(data: DraftIn, who=Depends(editor)):
    return create_draft(who, data)


def locked_draft(c, who, id):
    where, args = scope(who)
    return required(
        c.execute(
            f"SELECT * FROM drafts WHERE {where} AND id=%s FOR UPDATE", args + [id]
        ).fetchone()
    )


@router.put("/drafts/{id}")
def edit_draft(id: int, data: DraftEdit, who=Depends(editor)):
    with connect() as c:
        old = locked_draft(c, who, id)
        if old["revision"] != data.revision or old["status"] not in (
            "draft",
            "failed",
            "cancelled",
            "scheduled",
            "manual",
        ):
            raise conflict("Draft changed or delivery already started")
        profile = lookup_profile(c, who, data.profile_id)
        # Preserve event and task ownership when editing an existing item.
        if old["persona_id"] != profile["persona_id"]:
            raise conflict("Create a new draft to change persona")
        row = c.execute(
            """UPDATE drafts SET profile_id=%s,title=%s,body=%s,status='draft',revision=revision+1,
                       approved_by=NULL,scheduled_at=NULL,next_attempt=NULL,attempts=0,dispatch_id=NULL,
                       started_at=NULL,detail='',follow_up=%s,updated_at=now() WHERE id=%s RETURNING *""",
            (data.profile_id, data.title, data.body, data.follow_up, id),
        ).fetchone()
        event(
            c,
            who["workspace_id"],
            row["persona_id"],
            "draft.updated",
            id,
            data.title,
            principal(who),
        )
        return row


@router.post("/drafts/{id}/approve")
def approve(id: int, data: Approval, who=Depends(admin)):
    with connect() as c:
        row = locked_draft(c, who, id)
        if (
            row["status"] == "scheduled"
            and row["revision"] == data.revision
            and row["scheduled_at"] == data.scheduled_at
        ):
            return row
        if row["revision"] != data.revision or row["status"] != "draft":
            raise conflict("Approval requires the current draft revision")
        row = c.execute(
            """UPDATE drafts SET status='scheduled',approved_by=%s,scheduled_at=%s,next_attempt=%s,
                         updated_at=now() WHERE id=%s RETURNING *""",
            (who["user_id"], data.scheduled_at, data.scheduled_at, id),
        ).fetchone()
        event(
            c,
            who["workspace_id"],
            row["persona_id"],
            "post.scheduled",
            id,
            row["title"],
            principal(who),
        )
        return row


@router.post("/drafts/{id}/cancel")
def cancel(id: int, who=Depends(editor)):
    with connect() as c:
        row = locked_draft(c, who, id)
        if row["status"] == "cancelled":
            return row
        if row["status"] not in ("scheduled", "manual", "draft", "failed"):
            raise conflict("Delivery already started")
        row = c.execute(
            """UPDATE drafts SET status='cancelled',revision=revision+1,approved_by=NULL,
                         next_attempt=NULL,updated_at=now() WHERE id=%s RETURNING *""",
            (id,),
        ).fetchone()
        event(
            c,
            who["workspace_id"],
            row["persona_id"],
            "post.cancelled",
            id,
            row["title"],
            principal(who),
        )
        return row


def published(c, row, url, author):
    updated = c.execute(
        """UPDATE drafts SET status='published',published_at=now(),url=%s,detail='',updated_at=now()
                         WHERE id=%s RETURNING *""",
        (url, row["id"]),
    ).fetchone()
    event_id = event(
        c,
        row["workspace_id"],
        row["persona_id"],
        "post.published",
        row["id"],
        row["title"],
        author,
    )
    from .orchestrator import enqueue_publication
    enqueue_publication(c, updated, event_id)
    if row["follow_up"]:
        task = c.execute(
            """INSERT INTO tasks(workspace_id,persona_id,kind,title,brief,draft_id)
                    VALUES(%s,%s,'monitor',%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id""",
            (
                row["workspace_id"],
                row["persona_id"],
                "מעקב פרסום · " + row["title"],
                url,
                row["id"],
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
                author,
            )
    return updated


@router.post("/drafts/{id}/complete")
def complete_manual(id: int, data: LinkIn, who=Depends(admin)):
    with connect() as c:
        row = locked_draft(c, who, id)
        if row["status"] == "published" and row["url"] == data.url:
            return row
        if row["status"] not in ("manual", "uncertain"):
            raise conflict("Only a manual or unconfirmed delivery can be reconciled")
        return published(c, row, data.url, principal(who))


class DeliveryReview(Input):
    revision: Positive
    evidence: Short


@router.post("/drafts/{id}/confirm-absent")
def confirm_absent(id: int, data: DeliveryReview, who=Depends(admin)):
    with connect() as c:
        row = locked_draft(c, who, id)
        if row["status"] != "uncertain" or row["revision"] != data.revision:
            raise conflict("Delivery is no longer awaiting reconciliation")
        new = c.execute(
            """UPDATE drafts SET status='draft',revision=revision+1,scheduled_at=NULL,
                      next_attempt=NULL,started_at=NULL,approved_by=NULL,dispatch_id=NULL,
                      attempts=0,detail='',updated_at=now() WHERE id=%s RETURNING *""",
            (id,),
        ).fetchone()
        event(
            c,
            who["workspace_id"],
            row["persona_id"],
            "post.confirmed_absent",
            id,
            data.evidence,
            principal(who),
        )
        return new


@router.get("/events")
def get_events(limit: PageSize = 100, offset: Offset = 0, who=Depends(actor)):
    return list_events(who, limit, offset)


EVENT_PAGE_SIZE = 65


@router.get("/events/page")
def events_page(
    before: Annotated[int | None, Query(gt=0, le=9223372036854775807)] = None,
    who=Depends(actor),
):
    where, args = scope(who)
    if before is not None:
        where += " AND id<%s"
        args.append(before)
    with connect() as c:
        records = c.execute(
            f"""SELECT e.id,e.created_at,e.kind,e.detail,e.author,e.entity_id,e.persona_id,
                       p.name AS persona_name,u.username AS author_name
                FROM (SELECT * FROM events WHERE {where} ORDER BY id DESC LIMIT %s) e
                LEFT JOIN personas p ON (p.workspace_id,p.id)=(e.workspace_id,e.persona_id)
                LEFT JOIN users u ON u.workspace_id=e.workspace_id
                    AND u.id=substring(e.author FROM '^user:([0-9]{{1,18}})$')::bigint
                ORDER BY e.id DESC""",
            args + [EVENT_PAGE_SIZE + 1],
        ).fetchall()
    items = records[:EVENT_PAGE_SIZE]
    return {
        "items": items,
        "next_cursor": str(items[-1]["id"]) if len(records) > EVENT_PAGE_SIZE else None,
    }


@router.get("/tasks")
def get_tasks(limit: PageSize = 100, offset: Offset = 0, who=Depends(actor)):
    return list_tasks(who, limit, offset)


@router.post("/tasks")
def add_task(data: TaskIn, who=Depends(editor)):
    with connect() as c:
        persona_exists(c, who, data.persona_id)
        row = c.execute(
            """INSERT INTO tasks(workspace_id,persona_id,kind,title,brief) VALUES(%s,%s,%s,%s,%s)
                        RETURNING *""",
            (who["workspace_id"], data.persona_id, data.kind, data.title, data.brief),
        ).fetchone()
        event(
            c,
            who["workspace_id"],
            data.persona_id,
            "task.created",
            row["id"],
            row["title"],
            principal(who),
        )
        return row


def locked_task(c, who, id):
    where, args = scope(who)
    if who.get("agent_kind"):
        where += " AND kind=%s"
        args.append(who["agent_kind"])
    row = required(c.execute(
        f"SELECT * FROM tasks WHERE {where} AND id=%s FOR UPDATE", args + [id],
    ).fetchone())
    # PostgreSQL now() is fixed at transaction start. A waiter may get the row
    # lock after its lease expires, so test the wall clock after acquiring it.
    row["lease_active"] = c.execute("SELECT %s::timestamptz > clock_timestamp() AS active",
                                    (row["lease_until"],)).fetchone()["active"]
    return row


def claim_task(who, id):
    with connect() as c:
        row = locked_task(c, who, id)
        owner = principal(who)
        if row["status"] == "done":
            raise conflict("Task already completed")
        # Lock each policy row through commit, so pause and claim have a definite order.
        workspace = c.execute("SELECT hub_paused FROM workspaces WHERE id=%s FOR SHARE",(row["workspace_id"],)).fetchone()
        persona = c.execute("SELECT hub_paused FROM personas WHERE id=%s FOR SHARE",(row["persona_id"],)).fetchone()
        asset = c.execute("SELECT hub_paused FROM profiles WHERE id=%s FOR SHARE",(row["profile_id"],)).fetchone() if row["profile_id"] else None
        if workspace["hub_paused"] or persona["hub_paused"] or (asset and asset["hub_paused"]):
            raise conflict("Work is paused by the owner")
        if row.get("blocked_reason"):
            raise conflict("Owner clearance required for this blocked task")
        if row["status"] == "claimed" and row["lease_active"] and row["owner"] != owner:
            raise conflict("Another worker holds the task")
        updated = c.execute(
            """UPDATE tasks SET status='claimed',owner=%s,lease_until=clock_timestamp()+interval '30 minutes',
                        updated_at=now() WHERE id=%s RETURNING *""",
            (owner, id),
        ).fetchone()
        if (
            row["status"] != "claimed"
            or row["owner"] != owner
            or not row["lease_active"]
        ):
            event(
                c,
                who["workspace_id"],
                row["persona_id"],
                "task.claimed",
                id,
                row["title"],
                owner,
            )
        return updated


def finish_task(who, id, result):
    result = Outcome(result=result).result
    with connect() as c:
        row = locked_task(c, who, id)
        owner = principal(who)
        if (
            row["status"] == "done"
            and row["owner"] == owner
            and row["result"] == result
        ):
            return row
        if (
            row["status"] != "claimed"
            or row["owner"] != owner
            or not row["lease_active"]
        ):
            raise conflict("Claim the task before completing it")
        updated = c.execute(
            """UPDATE tasks SET status='done',result=%s,lease_until=NULL,updated_at=now()
                         WHERE id=%s RETURNING *""",
            (result, id),
        ).fetchone()
        event(
            c,
            who["workspace_id"],
            row["persona_id"],
            "task.completed",
            id,
            row["title"],
            owner,
        )
        return updated


@router.post("/tasks/{id}/claim")
def claim(id: int, who=Depends(editor)):
    return claim_task(who, id)


@router.post("/tasks/{id}/complete")
def finish(id: int, data: Outcome, who=Depends(editor)):
    return finish_task(who, id, data.result)


def list_wiki(who, limit=100, offset=0, q=""):
    where, args = scope(who)
    with connect() as c:
        return c.execute(
            f"""SELECT * FROM (SELECT DISTINCT ON(persona_id,slug) * FROM wiki_revisions
                    WHERE {where} ORDER BY persona_id,slug,revision DESC) latest
                    WHERE strpos(lower(title || ' ' || body || ' ' || slug),lower(%s))>0
                    ORDER BY updated_at DESC,persona_id,slug LIMIT %s OFFSET %s""",
            args + [q[:240]] + bounded(limit, offset),
        ).fetchall()


@router.get("/personas/{id}/wiki")
def get_wiki(
    id: int,
    q: Annotated[str, Query(max_length=240)] = "",
    limit: PageSize = 100,
    offset: Offset = 0,
    who=Depends(actor),
):
    check_persona(who, id)
    return list_wiki({**who, "persona_id": id}, limit, offset, q)


@router.put("/personas/{id}/wiki/{slug}")
def put_wiki(id: int, slug: Slug, data: WikiIn, who=Depends(editor)):
    with connect() as c:
        persona_exists(c, who, id)
        # Serialize creates and edits of this page, including its first revision.
        c.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
            (f"wiki/{who['workspace_id']}/{id}/{slug}",),
        )
        key = (who["workspace_id"], id, slug)
        last = c.execute(
            """SELECT * FROM wiki_revisions WHERE workspace_id=%s AND persona_id=%s AND slug=%s
                         ORDER BY revision DESC LIMIT 1""",
            key,
        ).fetchone()
        current = last["revision"] if last else 0
        if current != data.revision:
            if (
                last
                and current == data.revision + 1
                and last["author"] == principal(who)
                and all(
                    last[k] == getattr(data, k) for k in ("title", "body", "source")
                )
            ):
                return last
            raise conflict(
                "Wiki page changed. Read the current revision before saving."
            )
        row = c.execute(
            """INSERT INTO wiki_revisions(workspace_id,persona_id,slug,revision,title,body,source,author)
                        VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
            key + (current + 1, data.title, data.body, data.source, principal(who)),
        ).fetchone()
        event(
            c,
            who["workspace_id"],
            id,
            "wiki.updated",
            id,
            f"{slug} · v{current + 1}",
            principal(who),
        )
        return row


@router.get("/personas/{id}/wiki/{slug}/history")
def wiki_history(
    id: int, slug: Slug, limit: PageSize = 100, offset: Offset = 0, who=Depends(actor)
):
    check_persona(who, id)
    with connect() as c:
        return c.execute(
            """SELECT * FROM wiki_revisions WHERE workspace_id=%s AND persona_id=%s AND slug=%s
                         ORDER BY revision DESC LIMIT %s OFFSET %s""",
            (who["workspace_id"], id, slug, limit, offset),
        ).fetchall()


@router.get("/metrics")
def metrics(who=Depends(actor)):
    with connect() as c:
        c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        counts = c.execute(
            """SELECT count(*) FILTER(WHERE status='draft') AS drafts,
                        count(*) FILTER(WHERE status='draft') AS needs_review,
                        count(*) FILTER(WHERE status='scheduled') AS scheduled,
                        count(*) FILTER(WHERE status='published') AS published,
                        count(*) FILTER(WHERE status='manual') AS manual,
                        count(*) FILTER(WHERE status IN ('failed','uncertain')) AS needs_attention
                        FROM drafts WHERE workspace_id=%s""",
            (who["workspace_id"],),
        ).fetchone()
        for key, table in (
            ("personas", "personas"),
            ("profiles", "profiles"),
            ("open_tasks", "tasks"),
        ):
            extra = " AND status!='done'" if table == "tasks" else ""
            counts[key] = c.execute(
                f"SELECT count(*) AS n FROM {table} WHERE workspace_id=%s{extra}",
                (who["workspace_id"],),
            ).fetchone()["n"]
        counts["activity"] = c.execute(
            """SELECT (created_at AT TIME ZONE 'UTC')::date AS day,count(*) AS count
                         FROM events WHERE workspace_id=%s AND created_at>=date_trunc('day',now() AT TIME ZONE 'UTC')
                         AT TIME ZONE 'UTC' - interval '6 days' GROUP BY 1 ORDER BY 1""",
            (who["workspace_id"],),
        ).fetchall()
        counts["scheduler"] = (
            c.execute("""SELECT last_tick,last_tick>now()-interval '2 minutes' AS healthy
                                      FROM worker_health WHERE name='publisher'""").fetchone()
        )
        return counts


@router.get("/calendar")
def calendar(limit: PageSize = 100, offset: Offset = 0, who=Depends(actor)):
    where, args = scope(who)
    with connect() as c:
        return c.execute(
            f"""SELECT id,profile_id,persona_id,title,status,scheduled_at,revision,detail,url
                         FROM drafts WHERE {where} AND status IN ('scheduled','publishing','manual','uncertain')
                         ORDER BY scheduled_at,id LIMIT %s OFFSET %s""",
            args + bounded(limit, offset),
        ).fetchall()


@router.get("/personas/{id}/context.json")
def export_context(id: int, who=Depends(actor)):
    from fastapi.encoders import jsonable_encoder
    from fastapi.responses import JSONResponse

    with connect() as c:
        c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        persona = persona_exists(c, who, id)
        key = (who["workspace_id"], id)
        pages = c.execute(
            """SELECT DISTINCT ON(slug) slug,title,body,source,revision,author,updated_at
                        FROM wiki_revisions WHERE workspace_id=%s AND persona_id=%s
                        ORDER BY slug,revision DESC""",
            key,
        ).fetchall()
        tasks = c.execute(
            """SELECT id,kind,status,title,brief,lease_until FROM tasks WHERE workspace_id=%s AND persona_id=%s
                        AND status!='done' ORDER BY id""",
            key,
        ).fetchall()
        profiles = c.execute(
            """SELECT id,platform,handle,url FROM profiles WHERE workspace_id=%s AND persona_id=%s
                            ORDER BY id""",
            key,
        ).fetchall()
        snapshot = c.execute("SELECT now() AS at").fetchone()["at"]
    body = {
        "version": 1,
        "exported_at": snapshot,
        "persona": persona,
        "pages": pages,
        "profiles": profiles,
        "open_tasks": tasks,
        "entry": "Read the current persona brief and relevant pages. Verify each cited source before relying on it. "
        "Refresh open tasks and permissions through the live service before acting.",
    }
    return JSONResponse(
        jsonable_encoder(body),
        headers={
            "Content-Disposition": f'attachment; filename="persona-{id}-context.json"'
        },
    )


Count = Annotated[int, Field(ge=0, le=9223372036854775807, strict=True)]


class InsightIn(Input):
    profile_id: Positive
    period_start: date
    period_end: date
    followers: Count | None = None
    views: Count | None = None
    engagements: Count | None = None
    source_url: Annotated[str, StringConstraints(min_length=1, max_length=2048)]
    revision: Annotated[int, Field(ge=0)] = 0
    _url = field_validator("source_url")(secure_url)

    @model_validator(mode="after")
    def valid_snapshot(self):
        if (
            self.period_start > self.period_end
            or self.period_end > datetime.now(timezone.utc).date()
        ):
            raise ValueError("Use a completed date range in UTC")
        if self.followers is None and self.views is None and self.engagements is None:
            raise ValueError("Supply at least one observed measurement")
        return self


@router.post("/insights")
def save_insight(data: InsightIn, who=Depends(editor)):
    with connect() as c:
        profile = lookup_profile(c, who, data.profile_id)
        key = (who["workspace_id"], data.profile_id, data.period_end, data.period_start)
        c.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
            ("/".join(["insight", *map(str, key)]),),
        )
        latest = c.execute(
            """SELECT * FROM profile_insights WHERE workspace_id=%s AND profile_id=%s AND
                    period_end=%s AND period_start=%s ORDER BY revision DESC LIMIT 1""",
            key,
        ).fetchone()
        fields = ("followers", "views", "engagements", "source_url")
        if latest and all(latest[k] == getattr(data, k) for k in fields):
            return latest
        revision = latest["revision"] if latest else 0
        if revision != data.revision:
            raise conflict(
                "A snapshot already exists for this period. Reload its revision before correcting it."
            )
        row = c.execute(
            """INSERT INTO profile_insights(workspace_id,profile_id,period_end,period_start,persona_id,
                    followers,views,engagements,source_url,author,revision)
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
            key
            + (
                profile["persona_id"],
                data.followers,
                data.views,
                data.engagements,
                data.source_url,
                principal(who),
                revision + 1,
            ),
        ).fetchone()
        event(
            c,
            who["workspace_id"],
            profile["persona_id"],
            "insight.recorded",
            row["id"],
            f"{data.period_start} – {data.period_end}",
            principal(who),
        )
        return row


@router.get("/insights")
def insights(
    profile_id: Positive | None = None,
    limit: PageSize = 100,
    offset: Offset = 0,
    who=Depends(actor),
):
    where, args = scope(who)
    if profile_id is not None:
        where += " AND profile_id=%s"
        args.append(profile_id)
    with connect() as c:
        return c.execute(
            f"""SELECT * FROM (SELECT DISTINCT ON(profile_id,period_end,period_start) *
                    FROM profile_insights WHERE {where} ORDER BY profile_id,period_end,period_start,revision DESC) snapshots
                    ORDER BY period_end DESC,recorded_at DESC,id DESC LIMIT %s OFFSET %s""",
            args + bounded(limit, offset),
        ).fetchall()
