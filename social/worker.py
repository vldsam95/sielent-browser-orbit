"""Bounded database-backed scheduler. A lost provider acknowledgement requires reconciliation."""

import logging
import os
import signal
import threading
import uuid
from datetime import timedelta

from social.connectors import PublishError, publish_tumblr
from social.db import connect
from social.automation import clean_expired, emit_due
from social.domain import LinkIn, event, published
from social.wordpress import publish_wordpress
from social import artifacts, orchestrator

log = logging.getLogger("social.worker")


def claim_one():
    with connect() as c:
        c.execute("""INSERT INTO worker_health(name,last_tick) VALUES('publisher',now())
                     ON CONFLICT(name) DO UPDATE SET last_tick=excluded.last_tick""")
        expired = c.execute("""UPDATE drafts SET status='uncertain',detail='Provider receipt unknown. Check the blog.',
                         updated_at=now() WHERE status='publishing' AND started_at<now()-interval '10 minutes'
                         RETURNING workspace_id,persona_id,id,title""").fetchall()
        for d in expired:
            event(
                c,
                d["workspace_id"],
                d["persona_id"],
                "post.uncertain",
                d["id"],
                d["title"],
                "scheduler",
            )
        draft = c.execute("""SELECT d.* FROM drafts d JOIN profiles p ON p.id=d.profile_id
                           LEFT JOIN provider_apps b ON b.workspace_id=d.workspace_id AND b.provider=p.platform
                           WHERE d.status='scheduled' AND d.approved_by IS NOT NULL AND d.next_attempt<=now()
                             AND (b.resume_at IS NULL OR b.resume_at<=now())
                           ORDER BY d.next_attempt,d.id FOR UPDATE OF d SKIP LOCKED LIMIT 1""").fetchone()
        if not draft:
            return None
        profile = c.execute(
            """SELECT id,workspace_id,persona_id,platform,handle,url FROM profiles
                        WHERE workspace_id=%s AND id=%s""",
            (draft["workspace_id"], draft["profile_id"]),
        ).fetchone()
        if profile["platform"] not in ("tumblr", "wordpress"):
            c.execute(
                "UPDATE drafts SET status='manual',updated_at=now(),detail='Manual publication required' WHERE id=%s",
                (draft["id"],),
            )
            event(
                c,
                draft["workspace_id"],
                draft["persona_id"],
                "post.manual",
                draft["id"],
                draft["title"],
                "scheduler",
            )
            return {"manual": True}
        draft = c.execute(
            """UPDATE drafts SET status='publishing',dispatch_id=%s,started_at=now(),attempts=attempts+1,
                        updated_at=now() WHERE id=%s RETURNING *""",
            (uuid.uuid4(), draft["id"]),
        ).fetchone()
        event(
            c,
            draft["workspace_id"],
            draft["persona_id"],
            "post.dispatch",
            draft["id"],
            draft["title"],
            "scheduler",
        )
        return {"draft": draft, "profile": profile}


def reconcile(draft, status, *, url="", retry_after=0):
    with connect() as c:
        row = c.execute(
            """SELECT * FROM drafts WHERE id=%s AND dispatch_id=%s AND status='publishing' FOR UPDATE""",
            (draft["id"], draft["dispatch_id"]),
        ).fetchone()
        if not row:
            return
        if status == "published":
            published(c, row, url, "scheduler")
            return
        if status == "retry":
            delay = max(60, int(retry_after or 0), 2 ** row["attempts"] * 15)
            if delay > 30 * 24 * 3600:
                # Provider requested a very long embargo; never retry earlier than requested.
                delay = 30 * 24 * 3600
                status = "failed"
            status = (
                "scheduled" if status == "retry" and row["attempts"] < 5 else "failed"
            )
            if status == "scheduled":
                c.execute(
                    "UPDATE drafts SET next_attempt=now()+%s WHERE id=%s",
                    (timedelta(seconds=delay), row["id"]),
                )
        details = {
            "manual": "Manual publication required",
            "uncertain": "Provider receipt unknown. Check the blog.",
            "failed": "Delivery failed. Review the connection and the draft.",
            "scheduled": "Provider requested backoff",
        }
        c.execute(
            "UPDATE drafts SET status=%s,detail=%s,updated_at=now() WHERE id=%s",
            (status, details[status], row["id"]),
        )
        event(
            c,
            row["workspace_id"],
            row["persona_id"],
            "post." + status,
            row["id"],
            row["title"],
            "scheduler",
        )


def tick():
    with connect() as c:
        clean_expired(c)
        internal_task_created = emit_due(c)
        if os.getenv("ORBIT_HQ_MODE") == "1":
            c.execute("""INSERT INTO worker_health(name,last_tick) VALUES('hq.scheduler',now())
                       ON CONFLICT(name) DO UPDATE SET last_tick=excluded.last_tick""")
            return internal_task_created
    item = claim_one()
    if not item:
        return internal_task_created
    if item.get("manual"):
        return True
    draft = item["draft"]
    try:
        deliver = (
            publish_wordpress
            if item["profile"]["platform"] == "wordpress"
            else publish_tumblr
        )
        url = deliver(draft["workspace_id"], item["profile"], draft)
        receipt = LinkIn(url=url)
    except PublishError as exc:
        status = (
            exc.status
            if exc.status in ("manual", "failed", "retry", "uncertain")
            else "uncertain"
        )
        reconcile(draft, status, retry_after=getattr(exc, "retry_after", 0))
    except Exception:
        # Provider exceptions may contain bearer material. Log only the local draft id.
        log.error("Delivery outcome unknown for draft %s", draft["id"])
        reconcile(draft, "uncertain")
    else:
        reconcile(draft, "published", url=receipt.url)
    return True


def main():
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    logging.basicConfig(level=logging.INFO)
    artifacts_enabled = bool(os.getenv("ORBIT_EVIDENCE_DIR"))
    while not stop.is_set():
        try:
            busy = tick()
        except Exception as exc:
            log.error("Scheduler iteration failed (%s)", type(exc).__name__)
            busy = False
        try:
            if os.getenv("ORBIT_HQ_MODE") != "1":
                busy = orchestrator.tick() or busy
        except Exception as exc:
            log.error("Action reconciliation failed (%s)", type(exc).__name__)
        if artifacts_enabled:
            try:
                with connect() as c:
                    artifacts.expire(c)
            except Exception as exc:
                log.error("Evidence retention failed (%s)", type(exc).__name__)
        stop.wait(1 if busy else 10)


if __name__ == "__main__":
    main()
