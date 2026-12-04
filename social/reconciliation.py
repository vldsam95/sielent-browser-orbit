"""One durable monitor task for an inconclusive publication readback."""

from .domain import event


def sync_task(db, action):
    if action["action_type"] != "post.verify" or action["status"] not in (
        "uncertain",
        "verified",
        "invalidated",
        "failed",
    ):
        return
    # The caller holds the action lock. Do not use draft_id as a uniqueness key on
    # tasks: an editorial follow-up for the same draft is a separate user workflow.
    prior = db.execute(
        "SELECT task_id FROM action_review_tasks WHERE action_id=%s", (action["id"],)
    ).fetchone()
    scope = (action["workspace_id"], action["persona_id"])
    if action["status"] == "uncertain" and not prior:
        title = f"בדיקת תוצאת אימות · פעולה {action['id']}"
        task = db.execute(
            """INSERT INTO tasks(workspace_id,persona_id,kind,title,brief) VALUES(%s,%s,'monitor',%s,%s)
               RETURNING id""",
            (
                *scope,
                title,
                (
                    f"יש לקרוא את ההיסטוריה של פעולה {action['id']}, לבדוק את הפרסום בחשבון המורשה "
                    "ולצרף קישור ותצפית. יש לתעד אם נדרש טיפול ידני."
                ),
            ),
        ).fetchone()
        db.execute(
            "INSERT INTO action_review_tasks(workspace_id,persona_id,action_id,task_id) VALUES(%s,%s,%s,%s)",
            (*scope, action["id"], task["id"]),
        )
        event(db, *scope, "task.created", task["id"], title, "verifier")
    elif action["status"] != "uncertain" and prior:
        row = db.execute(
            """UPDATE tasks SET status='done',owner='verifier',lease_until=NULL,
               result=%s,updated_at=now() WHERE id=%s AND status<>'done' RETURNING id,title""",
            (
                f"Orbit recorded {action['status']} for action {action['id']}",
                prior["task_id"],
            ),
        ).fetchone()
        if row:
            event(db, *scope, "task.completed", row["id"], row["title"], "verifier")
