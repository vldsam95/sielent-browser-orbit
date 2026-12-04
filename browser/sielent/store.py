"""Transactional single-operator workspace. The Chromium profiles live outside this DB."""
from __future__ import annotations

import math
import re
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4


class Invalid(ValueError):
    pass


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def field(data, key, default="", *, required=False, limit=10000):
    v = data.get(key, default)
    if not isinstance(v, str) or len(v) > limit or "\x00" in v:
        raise Invalid(f"Invalid {key} (maximum {limit} characters)")
    v = v.strip()
    if required and not v:
        raise Invalid(f"{key} is required")
    return v


def web_url(value):
    try:
        parts = urlsplit(value)
        if (parts.scheme in ("http", "https") and parts.hostname and not parts.username
                and not parts.password and not re.search(r"[\x00-\x20\\]", value)):
            _ = parts.port
            return value
    except ValueError:
        pass
    raise Invalid("Enter a complete http:// or https:// address")


def due_date(value):
    if not value:
        return ""
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            raise ValueError
        return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds")
    except ValueError:
        raise Invalid("due_at needs an ISO date and time with timezone") from None


def lease_end(data, timestamp):
    minutes = data.get("minutes", 20)
    if type(minutes) is not int or not 1 <= minutes <= 1440:
        raise Invalid("minutes must be between 1 and 1440")
    return (datetime.fromisoformat(timestamp)+timedelta(minutes=minutes)).isoformat(timespec="milliseconds")


SCHEMA = """
CREATE TABLE IF NOT EXISTS personas(
 id TEXT PRIMARY KEY, name TEXT NOT NULL, color TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
 wiki TEXT NOT NULL DEFAULT '', strategy TEXT NOT NULL DEFAULT '', handoff TEXT NOT NULL DEFAULT '',
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tasks(
 id TEXT PRIMARY KEY, persona_id TEXT NOT NULL REFERENCES personas(id), title TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'todo', due_at TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
 created_at TEXT NOT NULL, owner TEXT NOT NULL DEFAULT '', lease TEXT NOT NULL DEFAULT '',
 lease_until TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS assets(id TEXT PRIMARY KEY,persona_id TEXT NOT NULL REFERENCES personas(id),
 label TEXT NOT NULL,url TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS saved_tabs(id TEXT PRIMARY KEY,persona_id TEXT NOT NULL REFERENCES personas(id),
 title TEXT NOT NULL,url TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS metrics(id TEXT PRIMARY KEY,persona_id TEXT NOT NULL REFERENCES personas(id),
 label TEXT NOT NULL,value REAL NOT NULL,unit TEXT NOT NULL,created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS drafts(id TEXT PRIMARY KEY,persona_id TEXT NOT NULL REFERENCES personas(id),
 title TEXT NOT NULL,body TEXT NOT NULL,platform TEXT NOT NULL,status TEXT NOT NULL,
 created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS activity(id INTEGER PRIMARY KEY,persona_id TEXT NOT NULL REFERENCES personas(id),
 message TEXT NOT NULL,created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS recent_activity ON activity(persona_id,id DESC);
CREATE INDEX IF NOT EXISTS task_queue ON tasks(status, due_at, lease_until);
"""


class Store:
    def __init__(self, root: Path):
        self.path = root / "workspace.sqlite3"
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        db = sqlite3.connect(self.path, timeout=10)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
        finally:
            db.close()

    @contextmanager
    def connection(self, write=False):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        finally:
            db.close()

    @staticmethod
    def log(db, pid, message, timestamp):
        db.execute("INSERT INTO activity(persona_id,message,created_at) VALUES(?,?,?)",
                   (pid, message, timestamp))
        db.execute("UPDATE personas SET updated_at=? WHERE id=?", (timestamp, pid))

    def check(self, db, pid):
        if not db.execute("SELECT 1 FROM personas WHERE id=?", (pid,)).fetchone():
            raise Invalid("Unknown persona")

    def require_persona(self, pid):
        with self.connection() as db:
            self.check(db, pid)

    def record(self, pid, message):
        with self.connection(True) as db:
            self.log(db, pid, message, now())

    def state(self, pid=None, *, browser_only=False):
        with self.connection() as db:
            args = (pid,) if pid else ()
            where = " WHERE persona_id=?" if pid else ""
            columns = "id,name,color" if browser_only else "*"
            sql = f"SELECT {columns} FROM personas" + (" WHERE id=?" if pid else "") + " ORDER BY created_at,id"
            people = {p["id"]: dict(p) for p in db.execute(sql, args)}
            if pid and not people:
                raise Invalid("Unknown persona")
            tables = ("saved_tabs",) if browser_only else ("tasks","assets","saved_tabs","activity","metrics","drafts")
            for table in tables:
                for person in people.values():
                    person[table] = []
                if table == "activity":
                    # A bounded indexed query per persona avoids reading years of event history.
                    for person in people.values():
                        rows = db.execute("SELECT * FROM activity WHERE persona_id=? ORDER BY id DESC LIMIT 30",
                                          (person["id"],))
                        person[table] = [dict(row) for row in rows]
                    continue
                for row in db.execute(f"SELECT * FROM {table}" + where + " ORDER BY rowid DESC", args):
                    item = dict(row)
                    item.pop("lease", None)
                    people[item["persona_id"]][table].append(item)
            return list(people.values())

    def mutate(self, action, data):
        timestamp = now()
        pid = field(data, "persona_id", limit=64)
        new_id = uuid4().hex
        with self.connection(True) as db:
            if action == "task.claim":
                return self.claim(db, data, pid, timestamp)
            if action != "persona.create":
                self.check(db, pid)
            if action in ("persona.create", "persona.update"):
                values = {}
                for key, limit in (("name", 120), ("color", 7), ("description", 4000), ("wiki", 200000),
                                   ("strategy", 80000), ("handoff", 80000)):
                    if key in data:
                        values[key] = field(data, key, required=key in ("name", "color"), limit=limit)
                if "color" in values and not re.fullmatch(r"#[0-9a-fA-F]{6}", values["color"]):
                    raise Invalid("color must have the form #RRGGBB")
                if action == "persona.create":
                    pid = new_id
                    if not values.get("name"):
                        raise Invalid("name is required")
                    db.execute("INSERT INTO personas(id,name,color,created_at,updated_at) VALUES(?,?,?,?,?)",
                               (pid, values["name"], values.get("color", "#5369ce"), timestamp, timestamp))
                if not values:
                    raise Invalid("Supply a persona field to update")
                sets = ", ".join(k+"=?" for k in values)
                db.execute(f"UPDATE personas SET {sets} WHERE id=?", (*values.values(), pid))
                result = {"id": pid}
                message = "Persona created" if action.endswith("create") else "Persona updated"
            elif action == "task.add":
                title = field(data, "title", required=True, limit=400)
                db.execute("INSERT INTO tasks(id,persona_id,title,due_at,notes,created_at) VALUES(?,?,?,?,?,?)",
                           (new_id, pid, title, due_date(field(data,"due_at")), field(data,"notes",limit=80000), timestamp))
                result, message = {"id": new_id}, f"Task added · {title}"
            elif action == "task.renew":
                item_id = field(data,"id",required=True)
                lease = field(data,"lease",required=True)
                until = lease_end(data,timestamp)
                changed = db.execute("""UPDATE tasks SET lease_until=? WHERE id=? AND persona_id=?
                     AND status='doing' AND lease=? AND lease_until>?""", (until,item_id,pid,lease,timestamp))
                if not changed.rowcount:
                    raise Invalid("Task lease expired or held by another agent")
                return {"id":item_id,"lease_until":until}
            elif action == "task.update":
                item_id = field(data, "id", required=True)
                task = db.execute("SELECT * FROM tasks WHERE id=? AND persona_id=?", (item_id,pid)).fetchone()
                if not task:
                    raise Invalid("Unknown task for this persona")
                supplied = field(data, "lease")
                if (supplied or (task["lease"] and task["lease_until"] > timestamp)) and not (
                    supplied and secrets.compare_digest(task["lease"].encode(), supplied.encode()) and task["lease_until"] > timestamp):
                    raise Invalid("Task lease expired or task is held by another agent")
                status = field(data, "status", task["status"])
                if status not in ("todo","doing","done","blocked"):
                    raise Invalid("Invalid task status")
                notes = field(data,"notes",task["notes"],limit=80000)
                due = due_date(field(data,"due_at",task["due_at"]))
                if status == "doing" and supplied:
                    db.execute("UPDATE tasks SET status=?,notes=?,due_at=? WHERE id=?", (status,notes,due,item_id))
                else:
                    db.execute("UPDATE tasks SET status=?,notes=?,due_at=?,owner='',lease='',lease_until='' WHERE id=?",
                               (status,notes,due,item_id))
                result, message = {"id": item_id}, f"Task {status} · {task['title']}"
            elif action in ("asset.add","bookmark.add"):
                asset = action == "asset.add"
                table, key = ("assets","label") if asset else ("saved_tabs","title")
                url = web_url(field(data, "url", required=True, limit=8000))
                label = field(data,key,limit=400) or urlsplit(url).hostname
                db.execute(f"INSERT INTO {table}(id,persona_id,{key},url) VALUES(?,?,?,?)", (new_id,pid,label,url))
                result, message = {"id": new_id}, f"{'Asset' if asset else 'Bookmark'} saved · {label}"
            elif action in ("asset.remove","bookmark.remove"):
                table = "assets" if action == "asset.remove" else "saved_tabs"
                item_id = field(data,"id",required=True)
                if not db.execute(f"DELETE FROM {table} WHERE id=? AND persona_id=?", (item_id,pid)).rowcount:
                    raise Invalid("Unknown item for this persona")
                result, message = {"id": item_id}, "Asset removed" if table == "assets" else "Bookmark removed"
            elif action == "metric.add":
                label = field(data,"label",required=True,limit=160)
                try:
                    value = float(data["value"])
                    if not math.isfinite(value):
                        raise ValueError
                except (ValueError, TypeError, KeyError, OverflowError):
                    raise Invalid("value must be a finite number") from None
                db.execute("INSERT INTO metrics VALUES(?,?,?,?,?,?)",
                           (new_id,pid,label,value,field(data,"unit",limit=50),timestamp))
                result, message = {"id": new_id}, f"Metric recorded · {label}"
            elif action in ("draft.add","draft.update"):
                old = {"title":"","body":"","platform":"","status":"draft"}
                if action == "draft.update":
                    new_id = field(data,"id",required=True)
                    old = db.execute("SELECT * FROM drafts WHERE id=? AND persona_id=?", (new_id,pid)).fetchone()
                    if not old:
                        raise Invalid("Unknown draft for this persona")
                title = field(data,"title",old["title"],required=True,limit=400)
                body = field(data,"body",old["body"],limit=200000)
                platform = field(data,"platform",old["platform"],limit=160)
                status = field(data,"status",old["status"])
                if status not in ("draft","ready","published","archived"):
                    raise Invalid("Unknown draft status")
                db.execute("""INSERT INTO drafts VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                    title=excluded.title,body=excluded.body,platform=excluded.platform,status=excluded.status,
                    updated_at=excluded.updated_at""", (new_id,pid,title,body,platform,status,timestamp,timestamp))
                result, message = {"id": new_id}, f"Draft saved · {title}"
            elif action == "activity.add":
                result, message = {"persona_id":pid}, field(data,"message",required=True,limit=2000)
            else:
                raise Invalid("Unknown action")
            self.log(db, pid, message, timestamp)
            return result

    def claim(self, db, data, pid, timestamp):
        owner = field(data,"owner",required=True,limit=160)
        if pid:
            self.check(db,pid)
        until = lease_end(data,timestamp)
        sql = """SELECT * FROM tasks WHERE (status='todo' OR
                 (status='doing' AND lease!='' AND lease_until<=?)) AND (due_at='' OR due_at<=?)
                 AND NOT EXISTS (SELECT 1 FROM tasks AS busy WHERE busy.persona_id=tasks.persona_id
                     AND busy.status='doing' AND busy.lease!='' AND busy.lease_until>?)"""
        args = [timestamp,timestamp,timestamp]
        if pid:
            sql += " AND persona_id=?"
            args.append(pid)
        row = db.execute(sql+" ORDER BY CASE WHEN due_at='' THEN created_at ELSE due_at END,id LIMIT 1",args).fetchone()
        if not row:
            return None
        lease = secrets.token_hex(18)
        db.execute("UPDATE tasks SET owner=?,lease=?,lease_until=?,status='doing' WHERE id=?",
                   (owner,lease,until,row["id"]))
        self.log(db,row["persona_id"],f"Task claimed by {owner} · {row['title']}",timestamp)
        return {**dict(row),"status":"doing","owner":owner,"lease":lease,"lease_until":until}
