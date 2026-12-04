"""Outbound host registry and exclusive, fenced reservations for managed identities."""

import hashlib
import re
import secrets
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from psycopg.errors import UniqueViolation
from pydantic import Field, StringConstraints

from .auth import admin
from .db import connect
from .domain import Input, principal

router = APIRouter()


def private_response(response: Response):
    response.headers["Cache-Control"] = "no-store"


control = APIRouter(prefix="/api/runtime", dependencies=[Depends(private_response)])
outbound = APIRouter(prefix="/runtime/v1", dependencies=[Depends(private_response)])
Positive = Annotated[int, Field(gt=0, le=2**63 - 1)]
Counter = Annotated[int, Field(ge=0, le=2**63 - 1)]
Slug = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,47}$")]
Label = Annotated[str, StringConstraints(min_length=1, max_length=120, strip_whitespace=True)]
Caps = Annotated[list[Slug], Field(max_length=32)]
Page = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=10_000_000)]


class HostIn(Input):
    name: Label
    host_type: Literal["windows", "linux", "macos", "container"]
    capacity: int = Field(default=1, ge=1, le=16)
    allowed_capabilities: Caps = Field(default_factory=lambda: ["orbit_draft"])


class IdentityIn(Input):
    name: Label
    host_id: Positive
    persona_id: Positive


class Bindings(Input):
    profile_ids: list[Positive] = Field(max_length=500)


class OpenSession(Input):
    instance_id: UUID
    expected_epoch: Counter


class Session(Input):
    epoch: Positive


class Heartbeat(Session):
    sequence: Positive
    capabilities: Caps


class Reservation(Session):
    identity_id: Positive
    request_key: UUID
    capability: Slug = "orbit_draft"


class IdentityReport(Session):
    engine: Literal[
        "unknown", "chromium", "chrome", "edge", "firefox", "webkit", "playwright", "other"
    ] = "unknown"
    engine_version: Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9+._-]{0,48}$")] = ""
    auth_state: Literal["unknown", "signed_in", "signed_out", "reauth_required"] = "unknown"
    health: Literal["unknown", "ready", "degraded", "error"] = "unknown"
    had_activity: bool = False


def fail(code, message):
    raise HTTPException(code, message)


def one(row):
    return row if row is not None else fail(404, "Record not found")


def keypair():
    raw = "orbit_host_" + secrets.token_urlsafe(32)
    return raw, hashlib.sha256(raw.encode("ascii")).digest()


def event(c, host, kind, actor, identity_id=None, generation=None):
    c.execute(
        """INSERT INTO browser_runtime_events(workspace_id,host_id,kind,actor,identity_id,generation)
                 VALUES(%s,%s,%s,%s,%s,%s)""",
        (host["workspace_id"], host["id"], kind, actor, identity_id, generation),
    )


def capabilities(host):
    return sorted(set(host["allowed_capabilities"]).intersection(host["reported_capabilities"]))


def host_auth(request: Request):
    header = request.headers.get("authorization", "")
    if not re.fullmatch(r"Bearer orbit_host_[A-Za-z0-9_-]{43}", header):
        fail(401, "Host authentication required")
    digest = hashlib.sha256(header[7:].encode("ascii")).digest()
    with connect() as c:
        who = c.execute(
            """SELECT id AS host_id,workspace_id,credential_version FROM browser_hosts
                           WHERE credential_digest=%s AND revoked_at IS NULL""",
            (digest,),
        ).fetchone()
    return who or fail(401, "Host authentication required")


ADMIN_AUTH = Depends(admin)
HOST_AUTH = Depends(host_auth)


ONLINE = """(h.last_heartbeat IS NOT NULL AND h.revoked_at IS NULL
             AND h.last_heartbeat > clock_timestamp() - interval '60 seconds')"""


def host_locked(c, ws, hid):
    one(
        c.execute(
            "SELECT id FROM browser_hosts WHERE workspace_id=%s AND id=%s FOR UPDATE", (ws, hid)
        ).fetchone()
    )
    # Evaluate liveness after any lock wait, using the database wall clock.
    return c.execute(
        f"SELECT h.*,{ONLINE} AS online FROM browser_hosts h WHERE id=%s", (hid,)
    ).fetchone()


def authenticated(c, who, epoch=None):
    host = host_locked(c, who["workspace_id"], who["host_id"])
    if host["credential_version"] != who["credential_version"] or host["revoked_at"]:
        fail(401, "Host credential changed")
    if epoch is not None and (host["epoch"] != epoch or not host["online"]):
        fail(409, "Host session expired or replaced")
    return host


def reconcile(c, host, *, force=False):
    rows = c.execute(
        """UPDATE browser_leases SET state='quarantined'
                        WHERE host_id=%s AND state IN ('active','stopping')
                        AND (%s OR epoch<>%s OR expires_at<=clock_timestamp() OR NOT (capability=ANY(%s::text[])))
                        RETURNING identity_id,generation""",
        (host["id"], force or not host["online"] or host["paused"], host["epoch"], capabilities(host)),
    ).fetchall()
    for row in rows:
        event(c, host, "lease.quarantined", "system", **row)
    return len(rows)


def reap_leases(c, limit=20):
    """Quarantine stale reservations in a bounded worker transaction."""
    if not 1 <= limit <= 100:
        raise ValueError("Invalid runtime sweep limit")
    rows = c.execute(
        f"""SELECT h.id,h.workspace_id FROM browser_hosts h WHERE EXISTS (
                         SELECT 1 FROM browser_leases l WHERE l.host_id=h.id AND l.state IN ('active','stopping')
                         AND (NOT {ONLINE} OR h.paused OR l.epoch<>h.epoch OR l.expires_at<=clock_timestamp()
                           OR NOT (l.capability=ANY(h.allowed_capabilities)) OR NOT (l.capability=ANY(h.reported_capabilities))))
                         ORDER BY h.id LIMIT %s FOR UPDATE OF h SKIP LOCKED""",
        (limit,),
    ).fetchall()
    return sum(reconcile(c, host_locked(c, r["workspace_id"], r["id"])) for r in rows)


def record_offline(c):
    # Inactive devices may have no leases. Record one timeout per connected epoch;
    # the lock and wall-clock recheck serialize this with a concurrent heartbeat.
    expired = c.execute("""SELECT id,workspace_id FROM browser_hosts WHERE instance_id IS NOT NULL
                           AND last_heartbeat<=clock_timestamp()-interval '60 seconds'
                           ORDER BY last_heartbeat LIMIT 20 FOR UPDATE SKIP LOCKED""").fetchall()
    for row in expired:
        c.execute(
            "UPDATE browser_hosts SET instance_id=NULL,reported_capabilities='{}' WHERE id=%s",
            (row["id"],),
        )
        event(c, row, "host.offline", "system")
    return len(expired)


def public_lease(row):
    return {
        "lease_id": row["id"],
        "identity_id": row["identity_id"],
        "generation": row["generation"],
        "epoch": row["epoch"],
        "expires_at": row["expires_at"],
        "state": row["state"],
        "capability": row["capability"],
    }


@control.post("/hosts", status_code=201)
def register(data: HostIn, who=ADMIN_AUTH):
    key, digest = keypair()
    try:
        with connect() as c:
            host = c.execute(
                """INSERT INTO browser_hosts(workspace_id,name,host_type,capacity,allowed_capabilities,credential_digest)
                                VALUES(%s,%s,%s,%s,%s,%s) RETURNING id,workspace_id""",
                (
                    who["workspace_id"],
                    data.name,
                    data.host_type,
                    data.capacity,
                    sorted(set(data.allowed_capabilities)),
                    digest,
                ),
            ).fetchone()
            event(c, host, "host.registered", principal(who))
    except UniqueViolation:
        fail(409, "A host with this name already exists")
    return {"id": host["id"], "key": key}


@control.get("/hosts")
def hosts(limit: Page = 100, offset: Offset = 0, who=ADMIN_AUTH):
    with connect() as c:
        rows = c.execute(
            f"""SELECT h.id,h.name,h.host_type,h.capacity,h.paused,h.revoked_at IS NOT NULL AS revoked,
                             h.allowed_capabilities,h.reported_capabilities,{ONLINE} AS online,h.epoch,h.last_heartbeat,
                             (SELECT count(*) FROM browser_leases l WHERE l.host_id=h.id AND l.state<>'released') AS occupied
                             FROM browser_hosts h WHERE workspace_id=%s ORDER BY h.id LIMIT %s OFFSET %s""",
            (who["workspace_id"], limit, offset),
        ).fetchall()
        return [dict(r, capabilities=capabilities(r)) for r in rows]


@control.post("/hosts/{id}/{operation}")
def manage_host(
    id: Positive, operation: Literal["pause", "resume", "revoke", "rotate"], who=ADMIN_AUTH
):
    with connect() as c:
        host = host_locked(c, who["workspace_id"], id)
        result = {"id": id, "ok": True}
        if operation in ("pause", "resume"):
            paused = operation == "pause"
            c.execute("UPDATE browser_hosts SET paused=%s WHERE id=%s", (paused, id))
            if paused:
                reconcile(c, host, force=True)
        else:
            raw, digest = keypair()
            revoked = operation == "revoke"
            c.execute(
                """UPDATE browser_hosts SET credential_digest=%s,credential_version=credential_version+1,
                         revoked_at=CASE WHEN %s THEN now() ELSE NULL END,instance_id=NULL,last_heartbeat=NULL,
                         reported_capabilities='{}' WHERE id=%s""",
                (digest, revoked, id),
            )
            reconcile(c, host, force=True)
            if not revoked:
                result["key"] = raw
        event(c, host, "host." + operation, principal(who))
        return result


@control.post("/identities", status_code=201)
def create_identity(data: IdentityIn, who=ADMIN_AUTH):
    try:
        with connect() as c:
            host = host_locked(c, who["workspace_id"], data.host_id)
            if host["revoked_at"]:
                fail(409, "Host revoked")
            row = one(
                c.execute(
                    """INSERT INTO browser_identities(workspace_id,host_id,persona_id,name,local_ref)
                                   SELECT workspace_id,%s,id,%s,%s FROM personas WHERE workspace_id=%s AND id=%s
                                   RETURNING id,name,persona_id,host_id""",
                    (host["id"], data.name, uuid4(), who["workspace_id"], data.persona_id),
                ).fetchone()
            )
            event(c, host, "identity.created", principal(who), row["id"])
            return row
    except UniqueViolation:
        fail(409, "An identity with this name already exists in this persona")


STATE = f"""CASE WHEN l.id IS NULL THEN 'idle'
           WHEN l.state='quarantined' OR NOT {ONLINE} OR h.paused OR l.epoch<>h.epoch
             OR l.expires_at<=clock_timestamp() THEN 'quarantined' ELSE l.state END"""
IDENTITY_FROM = """ FROM browser_identities i JOIN browser_hosts h ON h.id=i.host_id
                    LEFT JOIN browser_leases l ON l.identity_id=i.id AND l.state<>'released' """


def identity_records(c, ws, limit, offset, host_id=None):
    return c.execute(
        f"""SELECT i.id,i.name,i.persona_id,i.host_id,i.generation,{STATE} AS state,l.expires_at,
                         i.engine,i.engine_version,i.auth_state,i.health,i.last_activity_at,i.reported_at,i.report_generation,
                         ARRAY(SELECT b.profile_id FROM browser_profile_bindings b WHERE b.identity_id=i.id
                             ORDER BY b.profile_id) AS profile_ids
                         {IDENTITY_FROM} WHERE i.workspace_id=%s AND (%s::bigint IS NULL OR i.host_id=%s)
                         ORDER BY i.id LIMIT %s OFFSET %s""",
        (ws, host_id, host_id, limit, offset),
    ).fetchall()


@control.get("/identities")
def identities(limit: Page = 100, offset: Offset = 0, who=ADMIN_AUTH):
    with connect() as c:
        return identity_records(c, who["workspace_id"], limit, offset)


@control.put("/identities/{id}/profiles")
def bind_profiles(id: Positive, data: Bindings, who=ADMIN_AUTH):
    ws = who["workspace_id"]
    wanted = sorted(set(data.profile_ids))
    with connect() as c:
        identity = one(
            c.execute(
                "SELECT id,persona_id,host_id FROM browser_identities WHERE workspace_id=%s AND id=%s",
                (ws, id),
            ).fetchone()
        )
        host = host_locked(c, ws, identity["host_id"])
        rows = c.execute(
            "SELECT profile_id FROM browser_profile_bindings WHERE identity_id=%s ORDER BY profile_id",
            (id,),
        ).fetchall()
        if [r["profile_id"] for r in rows] == wanted:
            return {"id": id, "profile_ids": wanted}
        if c.execute(
            "SELECT 1 FROM browser_leases WHERE identity_id=%s AND state<>'released'", (id,)
        ).fetchone():
            fail(409, "Stop the current reservation before changing bindings")
        owned = c.execute(
            "SELECT id FROM profiles WHERE workspace_id=%s AND persona_id=%s AND id=ANY(%s::bigint[]) ORDER BY id FOR UPDATE",
            (ws, identity["persona_id"], wanted),
        ).fetchall()
        if len(owned) != len(wanted):
            fail(404, "Profile does not belong to this persona")
        if c.execute(
            """SELECT 1 FROM browser_profile_bindings WHERE workspace_id=%s AND identity_id<>%s
                        AND profile_id=ANY(%s::bigint[]) LIMIT 1""",
            (ws, id, wanted),
        ).fetchone():
            fail(409, "A selected profile is already bound to another identity")
        c.execute("DELETE FROM browser_profile_bindings WHERE identity_id=%s", (id,))
        c.execute(
            """INSERT INTO browser_profile_bindings(workspace_id,persona_id,identity_id,profile_id)
                     SELECT %s,%s,%s,unnest(%s::bigint[])""",
            (ws, identity["persona_id"], id, wanted),
        )
        event(c, host, "identity.bound", principal(who), id)
        return {"id": id, "profile_ids": wanted}


@control.get("/events")
def runtime_events(limit: Page = 100, offset: Offset = 0, who=ADMIN_AUTH):
    with connect() as c:
        return c.execute(
            """SELECT id,kind,host_id,identity_id,generation,actor,occurred_at FROM browser_runtime_events
                            WHERE workspace_id=%s ORDER BY id DESC LIMIT %s OFFSET %s""",
            (who["workspace_id"], limit, offset),
        ).fetchall()


def get_browser_identity_status(who, profile_id):
    if who.get("agent_id") is not None and who.get("persona_id") is None:
        fail(403, "A persona-scoped agent key is required")
    with connect() as c:
        p = one(
            c.execute(
                """SELECT persona_id FROM profiles WHERE workspace_id=%s AND id=%s
                             AND (%s::bigint IS NULL OR persona_id=%s)""",
                (who["workspace_id"], profile_id, who.get("persona_id"), who.get("persona_id")),
            ).fetchone()
        )
        row = c.execute(
            f"""SELECT i.id AS identity_id,i.host_id,i.persona_id,i.generation,{ONLINE} AS host_online,
                            {STATE} AS state,l.expires_at,i.engine,i.engine_version,i.auth_state,i.health,
                            i.last_activity_at,i.reported_at,i.report_generation {IDENTITY_FROM}
                            JOIN browser_profile_bindings b ON b.identity_id=i.id
                            WHERE b.workspace_id=%s AND b.profile_id=%s""",
            (who["workspace_id"], profile_id),
        ).fetchone()
        return {"bound": True, **row} if row else {"bound": False, **p}


def host_summary(c, host, limit=100, offset=0):
    reconcile(c, host)
    leases = c.execute(
        """SELECT id,identity_id,generation,epoch,expires_at,state,capability FROM browser_leases
                          WHERE host_id=%s AND state<>'released' ORDER BY identity_id""",
        (host["id"],),
    ).fetchall()
    return {
        "host_id": host["id"],
        "epoch": host["epoch"],
        "online": host["online"],
        "paused": host["paused"],
        "capacity": host["capacity"],
        "capabilities": capabilities(host),
        "sequence": host["heartbeat_sequence"],
        "last_heartbeat": host["last_heartbeat"],
        "leases": [public_lease(r) for r in leases],
        "identities": identity_records(c, host["workspace_id"], limit, offset, host["id"]),
    }


@outbound.get("/status")
def host_status(limit: Page = 100, offset: Offset = 0, who=HOST_AUTH):
    with connect() as c:
        return host_summary(c, authenticated(c, who), limit, offset)


@outbound.post("/connect")
def open_session(data: OpenSession, who=HOST_AUTH):
    with connect() as c:
        host = authenticated(c, who)
        if host["online"]:
            if host["instance_id"] == data.instance_id and data.expected_epoch in (
                host["epoch"],
                host["epoch"] - 1,
            ):
                return host_summary(c, host)
            fail(409, "Another instance holds the host session")
        if data.expected_epoch != host["epoch"]:
            fail(409, "Read the current host epoch")
        if host["instance_id"] is not None:
            event(c, host, "host.offline", "system")
        reconcile(c, host, force=True)
        c.execute(
            """UPDATE browser_hosts SET epoch=epoch+1,instance_id=%s,last_heartbeat=clock_timestamp(),
                     heartbeat_sequence=0,reported_capabilities='{}' WHERE id=%s""",
            (data.instance_id, host["id"]),
        )
        event(c, host, "host.connected", "host")
        return host_summary(c, authenticated(c, who))


@outbound.post("/heartbeat")
def heartbeat(data: Heartbeat, who=HOST_AUTH):
    with connect() as c:
        host = authenticated(c, who, data.epoch)
        reported = sorted(set(data.capabilities))
        if data.sequence < host["heartbeat_sequence"] or (
            data.sequence == host["heartbeat_sequence"] and reported != host["reported_capabilities"]
        ):
            fail(409, "Outdated heartbeat")
        if data.sequence > host["heartbeat_sequence"]:
            updated = c.execute(
                """UPDATE browser_hosts SET last_heartbeat=clock_timestamp(),heartbeat_sequence=%s,
                         reported_capabilities=%s WHERE id=%s AND last_heartbeat>clock_timestamp()-interval '60 seconds'
                         RETURNING id""",
                (data.sequence, reported, host["id"]),
            ).fetchone()
            if not updated:
                fail(409, "Host session expired")
            if reported != host["reported_capabilities"]:
                event(c, host, "host.capabilities", "host")
            host = authenticated(c, who, data.epoch)
        # A retransmission acknowledges the original packet without extending its liveness.
        reconcile(c, host)
        stops = c.execute(
            """SELECT identity_id,generation FROM browser_leases
                           WHERE host_id=%s AND state IN ('quarantined','stopping') ORDER BY identity_id""",
            (host["id"],),
        ).fetchall()
        return {
            "host_id": host["id"],
            "epoch": host["epoch"],
            "sequence": host["heartbeat_sequence"],
            "paused": host["paused"],
            "capabilities": capabilities(host),
            "stop_required": stops,
        }


@outbound.post("/disconnect")
def disconnect(data: Session, who=HOST_AUTH):
    with connect() as c:
        host = authenticated(c, who)
        if host["epoch"] != data.epoch:
            fail(409, "Host session replaced")
        reconcile(c, host, force=True)
        if host["instance_id"] is not None:
            c.execute(
                "UPDATE browser_hosts SET last_heartbeat=NULL,instance_id=NULL,reported_capabilities='{}' WHERE id=%s",
                (host["id"],),
            )
            event(c, host, "host.disconnected", "host")
        return {"online": False, "epoch": host["epoch"]}


def identity_for_host(c, host, id):
    return one(
        c.execute(
            """SELECT id,persona_id,host_id,local_ref,generation FROM browser_identities
                            WHERE workspace_id=%s AND host_id=%s AND id=%s""",
            (host["workspace_id"], host["id"], id),
        ).fetchone()
    )


def fenced(c, host, identity_id, generation, capability=None):
    if host["paused"]:
        fail(409, "Host paused")
    row = c.execute(
        f"""SELECT l.id AS lease_id,i.id AS identity_id,i.persona_id,i.host_id,l.generation,l.expires_at,
                        l.epoch,l.capability FROM browser_leases l JOIN browser_identities i ON i.id=l.identity_id
                        JOIN browser_hosts h ON h.id=i.host_id WHERE i.workspace_id=%s AND i.host_id=%s AND i.id=%s
                        AND l.generation=%s AND l.state='active' AND {ONLINE} AND h.epoch=l.epoch
                        AND l.expires_at>clock_timestamp() AND l.capability=ANY(h.allowed_capabilities)
                        AND l.capability=ANY(h.reported_capabilities)""",
        (host["workspace_id"], host["id"], identity_id, generation),
    ).fetchone()
    if not row:
        fail(409, "Reservation expired or fenced")
    if capability is not None and row["capability"] != capability:
        fail(403, "Reservation lacks the requested capability")
    return dict(row, capabilities=capabilities(host))


def lock_lease(db, who, identity_id, generation, capability=None):
    """Call inside a transaction before action locks. The host row serializes all lease changes."""
    if not who.get("epoch"):
        fail(409, "Host epoch required")
    host = authenticated(db, who, who["epoch"])
    return fenced(db, host, identity_id, generation, capability)


@outbound.post("/leases/acquire")
def acquire(data: Reservation, who=HOST_AUTH):
    with connect() as c:
        host = authenticated(c, who, data.epoch)
        if host["paused"]:
            fail(409, "Host paused")
        if data.capability not in capabilities(host):
            fail(403, "Capability unavailable")
        identity = identity_for_host(c, host, data.identity_id)
        reconcile(c, host)
        previous = c.execute(
            "SELECT * FROM browser_leases WHERE host_id=%s AND request_key=%s",
            (host["id"], data.request_key),
        ).fetchone()
        if previous:
            if (previous["identity_id"], previous["epoch"], previous["capability"]) != (
                identity["id"],
                data.epoch,
                data.capability,
            ):
                fail(409, "Request key already used for another reservation")
            fenced(c, host, identity["id"], previous["generation"], data.capability)
            return dict(public_lease(previous), local_ref=identity["local_ref"])
        occupied = c.execute(
            """SELECT count(*) AS total,bool_or(identity_id=%s) AS occupied FROM browser_leases
                                WHERE host_id=%s AND state<>'released'""",
            (identity["id"], host["id"]),
        ).fetchone()
        if occupied["occupied"] or occupied["total"] >= host["capacity"]:
            fail(409, "Identity or host capacity occupied; confirm any stopped runner")
        generation = c.execute(
            "UPDATE browser_identities SET generation=generation+1 WHERE id=%s RETURNING generation",
            (identity["id"],),
        ).fetchone()["generation"]
        lease = c.execute(
            """INSERT INTO browser_leases(id,workspace_id,host_id,identity_id,generation,epoch,
                             capability,request_key,state,expires_at)
                             VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'active',clock_timestamp()+interval '90 seconds') RETURNING *""",
            (
                uuid4(),
                host["workspace_id"],
                host["id"],
                identity["id"],
                generation,
                data.epoch,
                data.capability,
                data.request_key,
            ),
        ).fetchone()
        event(c, host, "lease.acquired", "host", identity["id"], generation)
        return dict(public_lease(lease), local_ref=identity["local_ref"])


@outbound.post("/leases/{identity_id}/{generation}/renew")
def renew(identity_id: Positive, generation: Positive, data: Session, who=HOST_AUTH):
    with connect() as c:
        host = authenticated(c, who, data.epoch)
        fenced(c, host, identity_id, generation)
        row = c.execute(
            """UPDATE browser_leases SET expires_at=clock_timestamp()+interval '90 seconds'
                           WHERE host_id=%s AND identity_id=%s AND generation=%s AND expires_at>clock_timestamp()
                           RETURNING *""",
            (host["id"], identity_id, generation),
        ).fetchone()
        if not row:
            fail(409, "Reservation expired")
        return public_lease(row)


@outbound.post("/leases/{identity_id}/{generation}/{operation}")
def stop(
    identity_id: Positive,
    generation: Positive,
    operation: Literal["release", "stopped"],
    data: Session,
    who=HOST_AUTH,
):
    with connect() as c:
        host = authenticated(c, who, data.epoch)
        identity = identity_for_host(c, host, identity_id)
        if identity["generation"] != generation:
            fail(409, "Outdated generation")
        reconcile(c, host)
        lease = one(
            c.execute(
                "SELECT * FROM browser_leases WHERE host_id=%s AND identity_id=%s AND generation=%s",
                (host["id"], identity_id, generation),
            ).fetchone()
        )
        if operation == "release" and lease["state"] == "active":
            lease = c.execute(
                "UPDATE browser_leases SET state='stopping' WHERE id=%s RETURNING *", (lease["id"],)
            ).fetchone()
            event(c, host, "lease.stop_requested", "host", identity_id, generation)
        elif operation == "stopped" and lease["state"] != "released":
            # Only this authenticated host can attest its local runner has actually exited.
            lease = c.execute(
                """UPDATE browser_leases SET state='released',stopped_at=clock_timestamp()
                               WHERE id=%s RETURNING *""",
                (lease["id"],),
            ).fetchone()
            event(c, host, "lease.stopped", "host", identity_id, generation)
        return public_lease(lease)


@outbound.post("/identities/{identity_id}/{generation}/report")
def report_identity(
    identity_id: Positive, generation: Positive, data: IdentityReport, who=HOST_AUTH
):
    with connect() as c:
        lock_lease(c, dict(who, epoch=data.epoch), identity_id, generation)
        return c.execute(
            """UPDATE browser_identities SET engine=%s,engine_version=%s,auth_state=%s,health=%s,
                            report_generation=%s,reported_at=clock_timestamp(),
                            last_activity_at=CASE WHEN %s THEN clock_timestamp() ELSE last_activity_at END
                            WHERE workspace_id=%s AND host_id=%s AND id=%s
                            RETURNING id,report_generation,reported_at,last_activity_at""",
            (
                data.engine,
                data.engine_version,
                data.auth_state,
                data.health,
                generation,
                data.had_activity,
                who["workspace_id"],
                who["host_id"],
                identity_id,
            ),
        ).fetchone()


router.include_router(control)
router.include_router(outbound)
