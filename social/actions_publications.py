"""Observe the existing publisher's event and reconcile it with its one designated readback."""

import re
from datetime import datetime, timezone

from psycopg.types.json import Jsonb

from social import actions
from social.actions_wordpress import text_hash


def observe_publication(db, draft, event_id):
    # Only an existing, matching opt-in signal can create this record. The caller's
    # draft dict is a locator. The persisted event supplies the source and actor.
    source = db.execute(
        """SELECT d.*,e.author AS witness,e.created_at AS event_time,s.correlation_id,
               k.remote_id AS site_id,k.identity AS site_host
        FROM publication_signals s JOIN events e ON e.id=s.source_event_id
          AND (e.workspace_id,e.persona_id,e.entity_id)=(s.workspace_id,s.persona_id,s.draft_id)
        JOIN drafts d ON (d.workspace_id,d.persona_id,d.id)=(s.workspace_id,s.persona_id,s.draft_id)
        LEFT JOIN (connections k JOIN provider_apps app USING(workspace_id,provider,generation))
          ON k.workspace_id=d.workspace_id AND k.profile_id=d.profile_id AND k.provider='wordpress' AND k.healthy
        WHERE (s.workspace_id,s.persona_id,d.profile_id,s.draft_id,s.source_event_id)=(%s,%s,%s,%s,%s)
          AND e.kind='post.published' AND d.status='published' AND d.published_at IS NOT NULL AND d.url<>''
        FOR UPDATE OF s""",
        (
            draft["workspace_id"],
            draft["persona_id"],
            draft["profile_id"],
            draft["id"],
            event_id,
        ),
    ).fetchone()
    if source is None:
        return None
    existing = db.execute(
        "SELECT action_id FROM action_publications WHERE workspace_id=%s AND draft_id=%s",
        (source["workspace_id"], source["id"]),
    ).fetchone()
    if existing:
        return existing["action_id"]
    if source["witness"] == "scheduler":
        kind, strategy = "provider_receipt", "official_api"
    elif re.fullmatch(r"user:[1-9][0-9]*", source["witness"]):
        kind, strategy = "manual_attestation", "manual"
    else:
        return None
    snapshot = {
        "draft_id": source["id"],
        "profile_id": source["profile_id"],
        "revision": source["revision"],
        "site_id": source["site_id"],
        "site_host": source["site_host"],
        "published_at": source["published_at"].astimezone(timezone.utc).isoformat(),
        "url": source["url"],
        "title_sha256": text_hash(source["title"]),
        "body_sha256": text_hash(source["body"]),
        "reported_by": source["witness"],
        "reported_at": source["event_time"].astimezone(timezone.utc).isoformat(),
    }
    actions._catalogue(source["workspace_id"], db)
    key = str(source["correlation_id"])
    pub = db.execute(
        """INSERT INTO action_executions(workspace_id,persona_id,profile_id,action_type,version,strategy,
                  parameters,status,requested_by,requested_role,request_key,digest,draft_id,first_attempt_at)
                  VALUES(%s,%s,%s,'post.publish',1,%s,%s,'observed','publication.observer','observer',%s,%s,%s,%s)
                  RETURNING *""",
        (
            source["workspace_id"],
            source["persona_id"],
            source["profile_id"],
            strategy,
            Jsonb({"draft_id": source["id"]}),
            key,
            actions._digest(snapshot),
            source["id"],
            source["started_at"],
        ),
    ).fetchone()
    db.execute(
        """INSERT INTO action_publications(workspace_id,persona_id,profile_id,draft_id,action_id,source_event_id,
               source_kind,snapshot) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            pub["workspace_id"],
            pub["persona_id"],
            pub["profile_id"],
            source["id"],
            pub["id"],
            event_id,
            kind,
            Jsonb(snapshot),
        ),
    )
    # There is no historical action lease, and a manual report can lack an attempt timestamp.
    actions._record(
        db,
        pub,
        None,
        "observed",
        "publication.observer",
        f"Imported {kind} from post.published event {event_id}",
    )
    try:
        public_url = actions.EvidenceIn.safe_source(source["url"])
    except ValueError:
        # Existing manual receipts may contain a non-public URL. Keep its source
        # reference while applying the stricter evidence-link rules to new links.
        public_url = None
    actions._evidence(
        db,
        pub,
        source["witness"],
        actions.EvidenceIn(
            kind=kind,
            detail="Publication reported by the official publishing worker"
            if strategy == "official_api"
            else "Administrator recorded a published permalink",
            reference=f"events:{event_id}",
            source_url=public_url,
        ),
    )
    return pub["id"]


def _linked(db, check):
    return db.execute(
        """SELECT a.*,p.snapshot FROM publication_signals s
                 JOIN action_publications p ON (p.workspace_id,p.persona_id,p.draft_id,p.source_event_id)=
                     (s.workspace_id,s.persona_id,s.draft_id,s.source_event_id)
                 JOIN action_executions a ON a.id=p.action_id AND a.action_type='post.publish'
                 WHERE s.workspace_id=%s AND s.persona_id=%s AND s.draft_id=%s AND p.profile_id=%s
                   AND s.status='consumed' AND s.action_id=%s FOR UPDATE OF a""",
        (
            check["workspace_id"],
            check["persona_id"],
            check["parameters"]["draft_id"],
            check["profile_id"],
            check["id"],
        ),
    ).fetchone()


def _reference(db, pub, check, table, source_id, detail):
    ref = f"{table}:{source_id}"
    actor = "publication.readback"
    if db.execute(
        """SELECT id FROM action_evidence WHERE execution_id=%s AND actor=%s AND reference=%s""",
        (pub["id"], actor, ref),
    ).fetchone():
        return None
    return actions._evidence(
        db,
        pub,
        actor,
        actions.EvidenceIn(
            kind="observation",
            detail=f"Linked check {check['id']}. {detail}",
            reference=ref,
        ),
    )


def propagate_verdict(db, check, verification_id):
    pub = _linked(db, check)
    if not pub:
        return
    v = db.execute(
        """SELECT * FROM action_verifications WHERE execution_id=%s AND id=%s
                    AND verifier='wordpress.official.readback'""",
        (check["id"], verification_id),
    ).fetchone()
    if not v or not _reference(
        db, pub, check, "action_verifications", v["id"], v["detail"]
    ):
        return
    expected = pub["snapshot"]
    # A later edit of the underlying draft cannot change the work this import attests to.
    same = all(
        v["expected"].get(k) == expected[k]
        for k in (
            "draft_id",
            "site_id",
            "site_host",
            "revision",
            "url",
            "profile_id",
            "title_sha256",
            "body_sha256",
        )
    )
    time_matches = datetime.fromisoformat(
        v["expected"]["published_at"]
    ) == datetime.fromisoformat(expected["published_at"])
    matches = (
        v["outcome"] == "verified"
        and bool(expected["site_id"])
        and same
        and time_matches
    )
    report = {
        "check_id": check["id"],
        "verification_id": v["id"],
        "check_outcome": v["outcome"],
        "receipt": v["observed"],
    }
    detail = (
        "Independent readback confirms the reported publication"
        if matches
        else "Readback did not establish the reported publication"
    )
    # Once invalidated, a subsequent machine result is preserved solely as evidence.
    if pub["status"] == "invalidated":
        return
    actions._verdict(
        db,
        pub,
        "verified" if matches else "uncertain",
        "publication.linked_readback",
        expected,
        report,
        detail,
    )


def propagate_state(db, check, transition_id):
    # Some paths (lease recovery, invalidation) terminate the check without an API verdict.
    pub = _linked(db, check)
    if not pub:
        return
    state = check["status"]
    ev = _reference(
        db,
        pub,
        check,
        "action_transitions",
        transition_id,
        f"Verification action became {state}",
    )
    if not ev or pub["status"] == "invalidated":
        return
    if state == "invalidated" and pub["status"] == "verified":
        correction = db.execute(
            """SELECT id,actor,reason FROM action_corrections WHERE execution_id=%s ORDER BY id DESC LIMIT 1""",
            (check["id"],),
        ).fetchone()
        if not correction:
            raise actions.conflict("Linked check invalidation has no correction")
        reason = f"Check {check['id']}, correction {correction['id']}: {correction['reason']}"
        db.execute(
            """INSERT INTO action_corrections(execution_id,evidence_id,reason,actor,prior_status)
                     VALUES(%s,%s,%s,%s,%s)""",
            (pub["id"], ev["id"], reason, correction["actor"], pub["status"]),
        )
        actions._move(db, pub, "invalidated", correction["actor"], reason)
    elif pub["status"] != "uncertain":
        actions._move(
            db,
            pub,
            "uncertain",
            "publication.readback",
            "Linked check has no reliable publication verdict",
        )
