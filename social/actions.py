"""Workspace action registry, policy gate, execution ledger and independent verification."""

import hashlib
import json
from contextlib import nullcontext
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from jsonschema import Draft202012Validator, SchemaError
from psycopg.types.json import Jsonb
from pydantic import Field, StringConstraints, field_validator, model_validator

from social import domain
from social.auth import actor, admin, editor
from social.actions_wordpress import Probe, fetch_wordpress, prepare_probe
from social.db import connect

router = APIRouter(prefix="/api")
ActionType = Annotated[
    str,
    StringConstraints(pattern=r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$", max_length=80),
]
Text = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1600)
]
Tag = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]
Roles = Literal["content", "reply", "monitor"]
Strategy = Literal[
    "internal_draft",
    "wordpress_api_read",
    "browser_use",
    "computer_use",
    "official_api",
    "manual",
]
bounded = domain.bounded
Positive = domain.Positive
required = domain.required
conflict = domain.conflict


class DraftContent(domain.Input):
    title: domain.Short
    body: domain.Body


class PublishedPost(domain.Input):
    draft_id: Positive
    post_id: Positive | None = None


class DefinitionProposal(domain.Input):
    persona_id: Positive | None = None
    action_type: ActionType
    version: Positive = 1
    description: Text
    input_schema: dict
    platforms: Annotated[list[Tag], Field(min_length=1, max_length=20)]
    strategies: Annotated[list[Strategy], Field(min_length=1, max_length=10)]
    permissions: Annotated[list[Tag], Field(min_length=1, max_length=20)]
    risk: Literal["low", "medium", "high"]
    verification: Text
    idempotency: Literal["required"] = "required"
    timeout_seconds: Annotated[int, Field(ge=1, le=3600)] = 30
    max_retries: Annotated[int, Field(ge=0, le=3)] = 0
    provenance: Text

    @field_validator("input_schema")
    @classmethod
    def schema_safe(cls, schema):
        _check_json(schema, 16_384)

        def check(node):
            if isinstance(node, dict):
                if any(
                    k in node for k in ("$ref", "$dynamicRef", "$recursiveRef", "$id")
                ):
                    raise ValueError("Use a self-contained schema")
                for value in node.values():
                    check(value)
            elif isinstance(node, list):
                for value in node:
                    check(value)

        check(schema)
        if (
            schema.get("type") != "object"
            or schema.get("additionalProperties") is not False
        ):
            raise ValueError("Input schema must describe a closed object")
        try:
            Draft202012Validator.check_schema(schema)
        except (SchemaError, ValueError):
            raise ValueError("Invalid JSON schema") from None
        return schema


class ActionRequest(domain.Input):
    task_id: Positive | None = None
    profile_id: Positive
    action_type: ActionType
    version: Positive = 1
    parameters: dict
    request_key: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=8, max_length=160)
    ]

    @field_validator("parameters")
    @classmethod
    def bounded_parameters(cls, value):
        _check_json(value, 100_000)
        return value


class EvidenceIn(domain.Input):
    kind: Literal[
        "note",
        "url",
        "provider_receipt",
        "screenshot_ref",
        "observation",
        "permalink",
        "remote_resource_id",
        "dom_observation",
        "manual_attestation",
    ]
    detail: Text
    source_url: Annotated[str, Field(max_length=2048)] | None = None
    reference: Tag | None = None

    @field_validator("source_url")
    @classmethod
    def safe_source(cls, value):
        if value is not None:
            from urllib.parse import urlsplit
            import ipaddress

            domain.secure_url(value)
            p = urlsplit(value)
            if (
                not p.hostname
                or "@" in p.netloc
                or p.fragment
                or p.port not in (None, 443)
                or p.hostname.endswith((".localhost", ".local", ".internal"))
                or "." not in p.hostname
            ):
                raise ValueError("Supply a public HTTPS evidence URL")
            try:
                address = ipaddress.ip_address(p.hostname)
            except ValueError:
                address = None
            if address and not address.is_global:
                raise ValueError("Supply a public HTTPS evidence URL")
        return value

    @model_validator(mode="after")
    def check_reference(self):
        if self.kind in ("url", "permalink") and not self.source_url:
            raise ValueError("URL evidence requires a source")
        if self.kind in ("screenshot_ref", "remote_resource_id") and not self.reference:
            raise ValueError("Screenshot evidence requires a stored artifact reference")
        return self


class PolicyIn(domain.Input):
    profile_id: Positive
    action_type: ActionType
    version: Positive = 1
    enabled: bool
    allowed_roles: list[Roles] = Field(default_factory=list, max_length=3)


class ReviewIn(domain.Input):
    lifecycle: Literal["validated", "tested", "enabled", "rejected"]
    note: Text


class CorrectionIn(domain.Input):
    reason: Text
    evidence_id: Positive


def _check_json(value, limit):
    try:
        encoded = json.dumps(
            value, sort_keys=True, ensure_ascii=False, allow_nan=False
        ).encode()
    except (TypeError, ValueError, RecursionError, UnicodeError):
        raise ValueError("Not representable as JSON") from None
    if len(encoded) > limit or b"\\u0000" in encoded:
        raise ValueError("Invalid or oversized JSON")


def _digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _spec(
    name,
    description,
    schema,
    strategies,
    permissions,
    verification,
    platforms,
    risk="low",
):
    return dict(
        action_type=name,
        version=1,
        description=description,
        input_schema=schema,
        strategies=strategies,
        platforms=platforms,
        permissions=permissions,
        verification=verification,
        risk=risk,
        idempotency="required",
        max_retries=0,
        timeout_seconds=30,
        provenance="Orbit built-in action catalogue v1",
    )


CATALOG = {
    "content.draft.create": _spec(
        "content.draft.create",
        "Create a private editorial draft.",
        DraftContent.model_json_schema(),
        ["internal_draft"],
        ["draft.write"],
        "Server readback of the exact private draft and bound profile.",
        ["*"],
    ),
    "post.verify": _spec(
        "post.verify",
        "Independently check a recorded WordPress.com publication.",
        PublishedPost.model_json_schema(),
        ["wordpress_api_read"],
        ["post.read"],
        "Official API permalink, site ID, post ID, status, timestamp and content.",
        ["wordpress"],
    ),
    "post.publish": _spec(
        "post.publish",
        "Publish an approved post.",
        {
            "type": "object",
            "properties": {"draft_id": {"type": "integer", "minimum": 1}},
            "required": ["draft_id"],
            "additionalProperties": False,
        },
        ["official_api", "browser_use", "computer_use", "manual"],
        ["post.publish"],
        "Provider receipt and independent post readback.",
        ["*"],
        "high",
    ),
    "video.upload": _spec(
        "video.upload",
        "Upload an approved video.",
        {
            "type": "object",
            "properties": {"asset_id": {"type": "integer", "minimum": 1}},
            "required": ["asset_id"],
            "additionalProperties": False,
        },
        ["official_api", "browser_use", "computer_use", "manual"],
        ["video.upload"],
        "Provider receipt, channel and media identity readback.",
        ["*"],
        "high",
    ),
}
IMPLEMENTED = {
    "content.draft.create": (DraftContent, {"content", "reply"}),
    "post.verify": (PublishedPost, {"monitor"}),
}


def principal(who):
    if who.get("system") == "scheduler":
        return "scheduler"
    if who.get("runtime_id") is not None:
        return f"host:{who['runtime_id']}"
    return domain.principal(who)


def _db(db):
    return nullcontext(db) if db is not None else connect()


def _event(c, row, verb, author, detail):
    domain.event(
        c,
        row["workspace_id"],
        row["persona_id"],
        "action." + verb,
        row["id"],
        detail[:1600],
        author,
    )


def _get(c, who, id, lock=False):
    where, args = domain.scope(who)
    return required(
        c.execute(
            f"SELECT * FROM action_executions WHERE {where} AND id=%s"
            + (" FOR UPDATE" if lock else ""),
            args + [id],
        ).fetchone()
    )


def _scope_profile(c, who, id):
    where, args = domain.scope(who)
    return required(
        c.execute(
            f"SELECT id,workspace_id,persona_id,platform FROM profiles WHERE {where} AND id=%s",
            args + [id],
        ).fetchone()
    )


def _catalogue(wid, c):
    for name, spec in CATALOG.items():
        c.execute(
            """INSERT INTO action_definitions(workspace_id,action_type,version,spec,lifecycle,provenance)
            VALUES(%s,%s,1,%s,%s,%s) ON CONFLICT DO NOTHING""",
            (
                wid,
                name,
                Jsonb(spec),
                "tested" if name in IMPLEMENTED else "validated",
                spec["provenance"],
            ),
        )


def get_available_actions(who, profile_id):
    if who.get("role") == "viewer":
        return []
    with connect() as c:
        profile = _scope_profile(c, who, profile_id)
        rows = c.execute(
            """SELECT d.spec,p.allowed_roles FROM action_policies p JOIN action_definitions d
                  USING(workspace_id,action_type,version) WHERE p.workspace_id=%s AND p.profile_id=%s AND p.enabled
                  AND d.lifecycle='enabled' ORDER BY p.action_type""",
            (who["workspace_id"], profile_id),
        ).fetchall()
        return [
            r["spec"]
            for r in rows
            if r["spec"]["action_type"] in IMPLEMENTED
            and (
                "*" in r["spec"]["platforms"]
                or profile["platform"] in r["spec"]["platforms"]
            )
            and (
                who.get("agent_kind") is None or who["agent_kind"] in r["allowed_roles"]
            )
        ]


def propose_action_definition(who, data: DefinitionProposal):
    persona = data.persona_id or who.get("persona_id")
    if not persona:
        raise HTTPException(422, "Choose a persona for the proposal")
    spec = data.model_dump(exclude={"persona_id"})
    with connect() as c:
        domain.persona_exists(c, who, persona)
        key = (who["workspace_id"], persona, principal(who), _digest(spec))
        row = c.execute(
            """INSERT INTO action_proposals(workspace_id,persona_id,author,digest,spec)
                  VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING *""",
            key + (Jsonb(spec),),
        ).fetchone()
        if row:
            _event(c, row, "definition.proposed", key[2], spec["action_type"])
            return row
        return required(
            c.execute(
                """SELECT * FROM action_proposals WHERE workspace_id=%s AND persona_id=%s AND author=%s AND digest=%s""",
                key,
            ).fetchone()
        )


@router.get("/action-registry/available")
def available(profile_id: Positive, who=Depends(actor)):
    return get_available_actions(who, profile_id)


@router.get("/action-registry/definitions")
def definitions(who=Depends(actor)):
    with connect() as c:
        _catalogue(who["workspace_id"], c)
        catalog = c.execute(
            "SELECT * FROM action_definitions WHERE workspace_id=%s ORDER BY action_type",
            (who["workspace_id"],),
        ).fetchall()
        proposals = c.execute(
            "SELECT * FROM action_proposals WHERE workspace_id=%s ORDER BY id DESC LIMIT 200",
            (who["workspace_id"],),
        ).fetchall()
        return {
            "definitions": [
                {**r, "implemented": r["action_type"] in IMPLEMENTED} for r in catalog
            ],
            "proposals": proposals,
        }


@router.post("/action-registry/definitions")
def propose(data: DefinitionProposal, who=Depends(editor)):
    return propose_action_definition(who, data)


@router.post("/action-registry/proposals/{id}/review")
def review(id: Positive, data: ReviewIn, who=Depends(admin)):
    with connect() as c:
        row = required(
            c.execute(
                "SELECT * FROM action_proposals WHERE id=%s AND workspace_id=%s FOR UPDATE",
                (id, who["workspace_id"]),
            ).fetchone()
        )
        if row["lifecycle"] == data.lifecycle:
            return row
        allowed = {
            "proposed": {"validated", "rejected"},
            "validated": {"tested", "rejected"},
            "tested": {"enabled", "rejected"},
        }
        if data.lifecycle not in allowed.get(row["lifecycle"], set()):
            raise conflict("Invalid definition lifecycle transition")
        spec = row["spec"]
        if data.lifecycle in {"tested", "enabled"}:
            compiled = CATALOG.get(spec["action_type"])
            if (
                spec["action_type"] not in IMPLEMENTED
                or not compiled
                or any(
                    spec[k] != compiled[k]
                    for k in compiled
                    if k not in ("description", "provenance")
                )
            ):
                raise conflict(
                    "No tested adapter matches this exact executable contract"
                )
        updated = c.execute(
            """UPDATE action_proposals SET lifecycle=%s,reviewer=%s,review_note=%s WHERE id=%s RETURNING *""",
            (data.lifecycle, principal(who), data.note, id),
        ).fetchone()
        _event(c, row, "definition." + data.lifecycle, principal(who), data.note)
        return updated


@router.get("/action-registry/policies")
def policies(who=Depends(admin)):
    with connect() as c:
        return c.execute(
            "SELECT * FROM action_policies WHERE workspace_id=%s ORDER BY profile_id,action_type",
            (who["workspace_id"],),
        ).fetchall()


@router.post("/action-registry/policies")
def set_policy(data: PolicyIn, who=Depends(admin)):
    impl = IMPLEMENTED.get(data.action_type)
    if not impl or data.version != 1:
        raise conflict("No tested adapter for this definition")
    if not set(data.allowed_roles) <= impl[1]:
        raise HTTPException(422, "Role is outside the adapter's permissions")
    with connect() as c:
        profile = _scope_profile(c, who, data.profile_id)
        spec = CATALOG[data.action_type]
        if (
            "*" not in spec["platforms"]
            and profile["platform"] not in spec["platforms"]
        ):
            raise conflict("Unsupported platform")
        _catalogue(who["workspace_id"], c)
        key = (
            who["workspace_id"],
            profile["persona_id"],
            data.profile_id,
            data.action_type,
            data.version,
        )
        if data.enabled:
            c.execute(
                "UPDATE action_definitions SET lifecycle='enabled' WHERE workspace_id=%s AND action_type=%s AND version=%s",
                (key[0], key[3], key[4]),
            )
        row = c.execute(
            """INSERT INTO action_policies(workspace_id,persona_id,profile_id,action_type,version,enabled,allowed_roles,approved_by)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(workspace_id,profile_id,action_type,version) DO UPDATE
            SET enabled=excluded.enabled,allowed_roles=excluded.allowed_roles,approved_by=excluded.approved_by,updated_at=now() RETURNING *""",
            key + (data.enabled, sorted(set(data.allowed_roles)), principal(who)),
        ).fetchone()
        domain.event(
            c,
            key[0],
            key[1],
            "action.policy.updated",
            data.profile_id,
            f"{data.action_type} enabled={data.enabled} roles={row['allowed_roles']}",
            principal(who),
        )
        return row


def _permit(c, row):
    author = row["requested_by"]
    role = row["requested_role"]
    if author.startswith("user:"):
        active = c.execute(
            """SELECT id FROM users WHERE workspace_id=%s AND 'user:'||id::text=%s
                            AND active AND role=%s AND role IN ('admin','editor') FOR SHARE""",
            (row["workspace_id"], author, role),
        ).fetchone()
    elif author.startswith("agent:"):
        active = c.execute(
            """SELECT k.id FROM agent_keys k JOIN users u ON u.id=k.issued_by AND u.workspace_id=k.workspace_id
              WHERE k.workspace_id=%s AND 'agent:'||k.id::text=%s
              AND ((k.persona_id=%s AND k.role=%s) OR (k.role='workspace_admin' AND u.role='admin'))
              AND k.revoked_at IS NULL AND u.active FOR SHARE OF k,u""",
            (row["workspace_id"], author, row["persona_id"], role),
        ).fetchone()
    else:
        active = (
            author == "scheduler"
            and role == "monitor"
            and row["action_type"] == "post.verify"
        )
    if not active:
        raise HTTPException(403, "The requester no longer holds this role")
    policy = c.execute(
        """SELECT p.enabled,p.allowed_roles,d.lifecycle FROM action_policies p JOIN action_definitions d
          USING(workspace_id,action_type,version) WHERE p.workspace_id=%s AND p.persona_id=%s AND p.profile_id=%s
          AND p.action_type=%s AND p.version=%s FOR SHARE OF p,d""",
        tuple(
            row[k]
            for k in (
                "workspace_id",
                "persona_id",
                "profile_id",
                "action_type",
                "version",
            )
        ),
    ).fetchone()
    if (
        not policy
        or not policy["enabled"]
        or policy["lifecycle"] != "enabled"
        or (
            row["requested_role"] not in ("admin", "editor")
            and row["requested_role"] not in policy["allowed_roles"]
        )
    ):
        raise HTTPException(403, "Action policy does not allow this profile and role")


def _record(c, row, previous, status, author, detail):
    journal = c.execute(
        """INSERT INTO action_transitions(execution_id,previous,status,actor,detail,runtime_id,run_id,lease_id)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
        (
            row["id"],
            previous,
            status,
            author,
            detail,
            row["runtime_id"],
            row["run_id"],
            row["lease_id"],
        ),
    ).fetchone()
    _event(c, row, status, author, detail)
    return journal["id"]


def _move(c, row, status, author, detail, *, from_verdict=False):
    updated = c.execute(
        """UPDATE action_executions SET status=%s,updated_at=now(),
       first_attempt_at=CASE WHEN %s='attempted' THEN coalesce(first_attempt_at,now()) ELSE first_attempt_at END,
       verified_at=CASE WHEN %s='verified' THEN now() ELSE verified_at END WHERE id=%s RETURNING *""",
        (status, status, status, row["id"]),
    ).fetchone()
    journal_id = _record(c, updated, row["status"], status, author, detail)
    if updated["action_type"] == "post.verify" and status in {
        "uncertain",
        "verified",
        "invalidated",
        "failed",
    }:
        from social.reconciliation import sync_task

        sync_task(c, updated)
        if not from_verdict:
            from social.actions_publications import propagate_state

            propagate_state(c, updated, journal_id)
    return updated


def request_action(who, data: ActionRequest, db=None):
    impl = IMPLEMENTED.get(data.action_type)
    role = who.get("agent_kind") or who.get("role")
    if who.get("system") == "scheduler":
        if data.action_type != "post.verify" or not who.get("persona_id"):
            raise HTTPException(403, "Scheduler may only request scoped post checks")
        role = "monitor"
    if role not in {"admin", "editor", "content", "monitor", "reply"}:
        raise HTTPException(403, "Writing role required")
    if not impl or data.version != 1:
        raise conflict("Action has no enabled implementation")
    if who.get("agent_kind") and role not in impl[1]:
        raise HTTPException(403, "Role cannot request this action")
    params = (
        impl[0]
        .model_validate(data.parameters, strict=True)
        .model_dump(exclude_none=True)
    )
    with _db(db) as c:
        profile = _scope_profile(c, who, data.profile_id)
        wid = profile["workspace_id"]
        persona = profile["persona_id"]
        author = principal(who)
        digest = _digest([data.action_type, data.version, data.profile_id, params])
        key = (wid, persona, author, data.request_key)
        spec = CATALOG[data.action_type]
        _permit(
            c,
            dict(
                workspace_id=wid,
                persona_id=persona,
                profile_id=data.profile_id,
                action_type=data.action_type,
                version=data.version,
                requested_role=role,
                requested_by=author,
            ),
        )
        if data.task_id is not None:
            task = domain.locked_task(c, {**who, "persona_id": persona}, data.task_id)
            if (
                task["status"] != "claimed"
                or task["owner"] != author
                or not task["lease_active"]
            ):
                raise conflict("An active claim by this requester is required")
        if data.action_type == "post.verify":
            _published_draft(c, wid, persona, data.profile_id, params["draft_id"])
        row = c.execute(
            """INSERT INTO action_executions(workspace_id,persona_id,requested_by,request_key,digest,profile_id,
                         action_type,version,strategy,parameters,status,requested_role,task_id) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'requested',%s,%s)
                         ON CONFLICT DO NOTHING RETURNING *""",
            key
            + (
                digest,
                data.profile_id,
                data.action_type,
                data.version,
                spec["strategies"][0],
                Jsonb(params),
                role,
                data.task_id,
            ),
        ).fetchone()
        if not row:
            if data.task_id is not None:
                old = c.execute(
                    """SELECT * FROM action_executions WHERE workspace_id=%s AND persona_id=%s AND task_id=%s AND request_key=%s""",
                    (wid, persona, data.task_id, data.request_key),
                ).fetchone()
            else:
                old = c.execute(
                    """SELECT * FROM action_executions WHERE workspace_id=%s AND persona_id=%s AND requested_by=%s AND request_key=%s
                              AND task_id IS NULL""",
                    key,
                ).fetchone()
            if not old or old["digest"] != digest:
                raise conflict(
                    "Idempotency key used for a different task or parameters"
                )
            return old
        _record(c, row, None, "requested", author, data.action_type)
        return _move(c, row, "queued", author, "Scoped action policy approved")


def _published_draft(c, wid, persona, profile, draft_id):
    row = required(
        c.execute(
            """SELECT id,profile_id,revision,title,body,url,published_at,status FROM drafts
                   WHERE workspace_id=%s AND persona_id=%s AND profile_id=%s AND id=%s""",
            (wid, persona, profile, draft_id),
        ).fetchone()
    )
    if row["status"] != "published" or not row["url"] or not row["published_at"]:
        raise conflict("Publication needs a persisted receipt")
    return row


def get_action_status(who, id):
    with connect() as c:
        return _get(c, who, id)


def list_executions(who, profile_id=None, limit=50, offset=0, action_type=None):
    where, args = domain.scope(who)
    if profile_id:
        where += " AND profile_id=%s"
        args.append(profile_id)
    if action_type:
        where += " AND action_type=%s"
        args.append(action_type)
    with connect() as c:
        return c.execute(
            f"SELECT * FROM action_executions WHERE {where} ORDER BY id DESC LIMIT %s OFFSET %s",
            args + bounded(limit, offset),
        ).fetchall()


def get_action_history(who, id, limit=100, offset=0):
    with connect() as c:
        _get(c, who, id)
        return {
            key: c.execute(
                f"SELECT * FROM {table} WHERE execution_id=%s ORDER BY id DESC LIMIT %s OFFSET %s",
                [id, *bounded(limit, offset)],
            ).fetchall()
            for key, table in (
                ("transitions", "action_transitions"),
                ("evidence", "action_evidence"),
                ("corrections", "action_corrections"),
                ("verifications", "action_verifications"),
            )
        }


def append_action_evidence(who, id, data: EvidenceIn):
    if data.kind == "screenshot_ref":
        raise HTTPException(
            422, "Upload a redacted screenshot through the protected artifact endpoint"
        )
    with connect() as c:
        row = _get(c, who, id, lock=True)
        return _evidence(c, row, principal(who), data)


def _evidence(c, row, author, data):
    digest = _digest(data.model_dump())
    rec = c.execute(
        """INSERT INTO action_evidence(execution_id,actor,digest,kind,detail,source_url,reference)
                 VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING *""",
        (
            row["id"],
            author,
            digest,
            data.kind,
            data.detail,
            data.source_url,
            data.reference,
        ),
    ).fetchone()
    if rec:
        _event(c, row, "evidence", author, data.kind)
        return rec
    return c.execute(
        "SELECT * FROM action_evidence WHERE execution_id=%s AND actor=%s AND digest=%s",
        (row["id"], author, digest),
    ).fetchone()


def attach_artifact(c, who, id, artifact_id: int, detail: str):
    row = _get(c, who, id, lock=True)
    return _evidence(
        c,
        row,
        principal(who),
        EvidenceIn(kind="screenshot_ref", detail=detail, reference=str(artifact_id)),
    )


def _fence(who, run_id, lease_id):
    if (
        who.get("runtime_id") is None
        or not who.get("workspace_id")
        or not who.get("persona_id")
    ):
        raise HTTPException(403, "An authenticated, persona-scoped runtime is required")
    try:
        run = UUID(str(run_id))
        if (
            type(lease_id) is not int
            or lease_id < 1
            or type(who["runtime_id"]) is not int
            or who["runtime_id"] < 0
        ):
            raise ValueError
    except (TypeError, ValueError):
        raise HTTPException(422, "Invalid runtime lease") from None
    return (who["runtime_id"], run, lease_id)


def _bound(row, who, run_id, lease_id):
    fence = _fence(who, run_id, lease_id)
    if (row["runtime_id"], row["run_id"], row["lease_id"]) != fence:
        raise conflict("Stale or different runtime lease")
    return fence


def advance_runtime(who, id, state, *, run_id, lease_id, db=None, detail=""):
    """Caller must authenticate the host and lock its active run and lease in db."""
    fence = _fence(who, run_id, lease_id)
    with _db(db) as c:
        row = _get(c, who, id, lock=True)
        if state == "leased" and row["status"] == "queued":
            _permit(c, row)
            row = c.execute(
                "UPDATE action_executions SET runtime_id=%s,run_id=%s,lease_id=%s WHERE id=%s RETURNING *",
                fence + (id,),
            ).fetchone()
        else:
            _bound(row, who, run_id, lease_id)
        permitted = {
            "queued": {"leased"},
            "leased": {"running", "failed"},
            "running": {"attempted", "failed", "uncertain"},
            "attempted": {"observed", "uncertain"},
            "observed": {"uncertain"},
        }
        if state not in {
            "leased",
            "running",
            "attempted",
            "observed",
            "uncertain",
            "failed",
        }:
            raise conflict("Reserved action state")
        if row["status"] == state:
            return row
        if state not in permitted.get(row["status"], set()):
            raise conflict("Invalid runtime transition")
        if state in {"leased", "running", "attempted"}:
            _permit(c, row)
        return _move(c, row, state, principal(who), detail[:1600] or f"Runtime {state}")


def recover_runtime(c, who, id, *, run_id, lease_id):
    row = _get(c, who, id, lock=True)
    if row["status"] in {"failed", "uncertain", "cancelled", "invalidated", "verified"}:
        return row
    _bound(row, who, run_id, lease_id)
    if row["status"] in {"leased", "running"} and row["first_attempt_at"] is None:
        _move(c, row, "queued", "lease.recovery", "Lease expired before dispatch")
        return c.execute(
            "UPDATE action_executions SET runtime_id=NULL,run_id=NULL,lease_id=NULL WHERE id=%s RETURNING *",
            (id,),
        ).fetchone()
    if row["status"] in {"attempted", "observed"}:
        return _move(
            c,
            row,
            "uncertain",
            "lease.recovery",
            "Lease expired after dispatch; independent reconciliation required",
        )
    raise conflict("Execution has no recoverable lease")


def materialize_draft(who, id, *, run_id, lease_id, db=None):
    with _db(db) as c:
        row = _get(c, who, id, lock=True)
        _bound(row, who, run_id, lease_id)
        if row["action_type"] != "content.draft.create":
            raise conflict("Expected a private draft operation")
        if row["status"] in {"observed", "verified"} and row["draft_id"]:
            return row
        if row["status"] != "running":
            raise conflict("A running private draft action is required")
        row = advance_runtime(
            who, id, "attempted", run_id=run_id, lease_id=lease_id, db=c
        )
        params = DraftContent.model_validate(row["parameters"])
        draft = c.execute(
            """INSERT INTO drafts(workspace_id,persona_id,profile_id,title,body,requested_by,request_key,request_hash)
                           VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (
                row["workspace_id"],
                row["persona_id"],
                row["profile_id"],
                params.title,
                params.body,
                "action:" + str(id),
                str(id),
                _digest(row["parameters"]),
            ),
        ).fetchone()
        domain.event(
            c,
            row["workspace_id"],
            row["persona_id"],
            "draft.created",
            draft["id"],
            params.title,
            "action:" + str(id),
        )
        row = c.execute(
            "UPDATE action_executions SET draft_id=%s WHERE id=%s RETURNING *",
            (draft["id"], id),
        ).fetchone()
        _evidence(
            c,
            row,
            principal(who),
            EvidenceIn(
                kind="observation",
                detail="Private draft write returned a row ID",
                reference=str(draft["id"]),
            ),
        )
        return _move(
            c,
            row,
            "observed",
            principal(who),
            "Local write observed; independent readback pending",
        )


def _verdict(c, row, outcome, verifier, expected, observed, detail):
    receipt = c.execute(
        """INSERT INTO action_verifications(execution_id,outcome,verifier,expected,observed,detail)
                VALUES(%s,%s,%s,%s,%s,%s) RETURNING id""",
        (row["id"], outcome, verifier, Jsonb(expected), Jsonb(observed), detail),
    ).fetchone()
    if row["status"] == outcome:
        _event(c, row, "verification", verifier, detail)
    else:
        row = _move(c, row, outcome, verifier, detail, from_verdict=True)
    if row["action_type"] == "post.verify":
        from social.actions_publications import propagate_verdict

        propagate_verdict(c, row, receipt["id"])
    return row


def verify_action(who, id, *, run_id=None, lease_id=None, db=None):
    with _db(db) as c:
        row = _get(c, who, id, lock=True)
        if who.get("runtime_id") is not None:
            _bound(row, who, run_id, lease_id)
        if row["action_type"] != "content.draft.create":
            raise conflict("This action requires official provider readback")
        if row["status"] == "verified":
            return row
        if row["status"] not in {"observed", "uncertain"}:
            raise conflict("Observation required for verification")
        _permit(c, row)
        expected = {
            "profile_id": row["profile_id"],
            "digest": _digest(row["parameters"]),
            "attribution": "action:" + str(id),
        }
        draft = c.execute(
            """SELECT id,profile_id,title,body,requested_by,status,revision FROM drafts WHERE workspace_id=%s AND persona_id=%s
                        AND id=%s FOR SHARE""",
            (row["workspace_id"], row["persona_id"], row["draft_id"]),
        ).fetchone()
        observed = (
            {}
            if not draft
            else {
                "draft_id": draft["id"],
                "profile_id": draft["profile_id"],
                "digest": _digest({"title": draft["title"], "body": draft["body"]}),
                "attribution": draft["requested_by"],
                "status": draft["status"],
                "revision": draft["revision"],
            }
        )
        ok = (
            draft
            and draft["status"] == "draft"
            and all(expected[k] == observed[k] for k in expected)
        )
        return _verdict(
            c,
            row,
            "verified" if ok else "uncertain",
            "postgres.draft.readback",
            expected,
            observed,
            "Exact authored private draft found"
            if ok
            else "Private draft attribution or content could not be confirmed",
        )


def _invalidate(c, who, id, data):
    row = _get(c, who, id, lock=True)
    evidence = required(
        c.execute(
            "SELECT id FROM action_evidence WHERE execution_id=%s AND id=%s",
            (id, data.evidence_id),
        ).fetchone()
    )
    if row["status"] == "invalidated":
        old = c.execute(
            "SELECT * FROM action_corrections WHERE execution_id=%s AND evidence_id=%s",
            (id, evidence["id"]),
        ).fetchone()
        if old and old["reason"] == data.reason:
            return row
        raise conflict("Execution already invalidated")
    if row["status"] not in {
        "attempted",
        "observed",
        "uncertain",
        "verified",
        "failed",
    }:
        raise conflict("Only an attempted or completed action can be corrected")
    c.execute(
        """INSERT INTO action_corrections(execution_id,evidence_id,reason,actor,prior_status) VALUES(%s,%s,%s,%s,%s)""",
        (id, data.evidence_id, data.reason, principal(who), row["status"]),
    )
    return _move(c, row, "invalidated", principal(who), data.reason)


@router.post("/actions/{id}/corrections")
def correct(id: Positive, data: CorrectionIn, who=Depends(admin)):
    with connect() as c:
        return _invalidate(c, who, id, data)


@router.post("/actions/{id}/cancel")
def cancel_execution(id: Positive, who=Depends(editor)):
    with connect() as c:
        row = _get(c, who, id, True)
        if row["status"] == "cancelled":
            return row
        if (
            row["status"] not in {"requested", "queued", "leased", "running"}
            or row["first_attempt_at"]
        ):
            raise conflict("An attempted action requires reconciliation")
        return _move(c, row, "cancelled", principal(who), "Cancelled before dispatch")


@router.get("/action-registry/metrics")
def action_metrics(
    profile_id: Positive | None = None,
    who=Depends(actor),
    action_type: ActionType | None = None,
    group_by: Literal["action_type"] | None = None,
):
    where, args = domain.scope(who)
    if profile_id:
        where += " AND profile_id=%s"
        args.append(profile_id)
    if action_type:
        where += " AND action_type=%s"
        args.append(action_type)
    column = "action_type," if group_by else ""
    grouping = " GROUP BY action_type ORDER BY action_type" if group_by else ""
    with connect() as c:
        result = c.execute(
            f"""SELECT {column} count(*) FILTER(WHERE first_attempt_at IS NOT NULL) AS attempted,
                         count(*) FILTER(WHERE status='verified') AS verified,count(*) FILTER(WHERE status='failed') AS failed,
                         count(*) FILTER(WHERE status='uncertain') AS uncertain,count(*) FILTER(WHERE status='invalidated') AS invalidated
                         FROM action_executions WHERE {where}{grouping}""",
            args,
        )
        return result.fetchall() if group_by else result.fetchone()


@router.get("/actions")
def executions(
    profile_id: Positive | None = None,
    limit: domain.PageSize = 50,
    offset: domain.Offset = 0,
    who=Depends(actor),
    action_type: ActionType | None = None,
):
    return list_executions(who, profile_id, limit, offset, action_type)


@router.post("/actions")
def request(data: ActionRequest, who=Depends(editor)):
    from pydantic import ValidationError

    try:
        return request_action(who, data)
    except ValidationError:
        raise HTTPException(
            422, "Parameters do not match the action contract"
        ) from None


@router.get("/actions/{id}")
def status(id: Positive, who=Depends(actor)):
    return get_action_status(who, id)


@router.get("/actions/{id}/history")
def history(
    id: Positive,
    limit: domain.PageSize = 100,
    offset: domain.Offset = 0,
    who=Depends(actor),
):
    return get_action_history(who, id, limit, offset)


@router.post("/actions/{id}/evidence")
def evidence(id: Positive, data: EvidenceIn, who=Depends(editor)):
    return append_action_evidence(who, id, data)


@router.post("/actions/{id}/verify")
def verify(id: Positive, who=Depends(admin)):
    with connect() as c:
        row = _get(c, who, id)
    if row["action_type"] == "post.verify":
        probe = prepare_wordpress(who, id)
        return finish_wordpress(who, id, probe, fetch_wordpress(probe))
    return verify_action(who, id)


# Keep the token-bearing probe private to the server. Only redacted comparison data enters the journal.


def _wp_context(c, who, id, run_id, lease_id):
    row = _get(c, who, id, lock=True)
    if who.get("runtime_id") is not None:
        _bound(row, who, run_id, lease_id)
    if row["action_type"] != "post.verify" or row["status"] not in {
        "attempted",
        "observed",
        "uncertain",
    }:
        raise conflict("WordPress verification requires an observed publication check")
    _permit(c, row)
    draft = _published_draft(
        c,
        row["workspace_id"],
        row["persona_id"],
        row["profile_id"],
        row["parameters"]["draft_id"],
    )
    connection = c.execute(
        """SELECT k.identity,k.remote_id,k.tokens,k.generation,k.expires_at FROM connections k
                    JOIN provider_apps a USING(workspace_id,provider,generation)
                    WHERE k.workspace_id=%s AND k.profile_id=%s AND k.provider='wordpress' AND k.healthy FOR SHARE OF k,a""",
        (row["workspace_id"], row["profile_id"]),
    ).fetchone()
    return row, draft, connection


def prepare_wordpress(who, id, *, run_id=None, lease_id=None, db=None):
    with _db(db) as c:
        row, draft, connection = _wp_context(c, who, id, run_id, lease_id)
        return prepare_probe(row, draft, connection)


def finish_wordpress(
    who, id, probe: Probe, result, *, run_id=None, lease_id=None, db=None
):
    with _db(db) as c:
        row, draft, connection = _wp_context(c, who, id, run_id, lease_id)
        current = prepare_probe(row, draft, connection)
        if (
            current.snapshot != probe.snapshot
            or probe.action_id != id
            or result.snapshot != probe.snapshot
        ):
            raise conflict("WordPress verification inputs changed; repeat the read")
        if row["status"] == "attempted" and result.observed:
            row = _move(
                c,
                row,
                "observed",
                "wordpress.official.readback",
                "Received a structured WordPress.com post",
            )
        return _verdict(
            c,
            row,
            result.outcome,
            "wordpress.official.readback",
            probe.expected,
            result.observed,
            result.detail,
        )
