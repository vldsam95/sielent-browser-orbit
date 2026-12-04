"""Shared operations for the desktop, CLI, HTTP API and MCP."""
from __future__ import annotations

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

from .browser import BrowserError, BrowserRuntime
from .store import Invalid, Store, field, now


# Signed field names are required. The same registry powers CLI help and MCP discovery.
ACTIONS = {
    "persona.list": ("List persona IDs, names and live browser status", ""),
    "persona.create": ("Create a persistent, isolated persona", "+name color description wiki strategy handoff"),
    "persona.update": ("Update the supplied persona fields", "+persona_id name color description wiki strategy handoff"),
    "browser.launch": ("Open or focus a persona window. Set control=false for human sign-in", "+persona_id url control"),
    "browser.close": ("Close this persona's browser gracefully and keep its session", "+persona_id"),
    "browser.windows": ("Find native window handles owned by this persona for Windows Computer Use", "+persona_id"),
    "tab.list": ("List live tabs in a controlled persona", "+persona_id"),
    "tab.open": ("Open a URL in this persona", "+persona_id +url"),
    "tab.focus": ("Bring one live tab to the foreground", "+persona_id +tab_id"),
    "tab.close": ("Close one live tab", "+persona_id +tab_id"),
    "tab.navigate": ("Navigate an existing tab", "+persona_id +tab_id +url"),
    "tab.snapshot": ("Read the web page accessibility tree", "+persona_id +tab_id"),
    "tab.screenshot": ("Save a viewport PNG in the workspace captures directory", "+persona_id +tab_id"),
    "tab.click": ("Click at viewport CSS coordinates", "+persona_id +tab_id +x +y"),
    "tab.click_node": ("Click a node from a fresh accessibility snapshot", "+persona_id +tab_id +backend_id"),
    "tab.type": ("Insert text in the currently focused field", "+persona_id +tab_id +text"),
    "tab.key": ("Press a keyboard key or supported chord", "+persona_id +tab_id +key"),
    "tab.scroll": ("Scroll a page from a viewport position", "+persona_id +tab_id +x +y +dx +dy"),
    "bookmark.add": ("Save a reusable tab URL", "+persona_id +url title"),
    "bookmark.remove": ("Remove a saved tab URL", "+persona_id +id"),
    "asset.add": ("Link an account, website or digital asset", "+persona_id +url label"),
    "asset.remove": ("Remove an asset reference", "+persona_id +id"),
    "task.add": ("Queue a task, optionally for an ISO date/time with timezone", "+persona_id +title due_at notes"),
    "task.claim": ("Atomically claim one due task. Returns a lease to pass to task.update", "+owner persona_id minutes"),
    "task.renew": ("Extend the current task lease before it expires", "+persona_id +id +lease minutes"),
    "task.update": ("Set task status (todo, doing, done, blocked), notes or due date", "+persona_id +id status notes due_at lease"),
    "activity.add": ("Record an activity or result for the next agent", "+persona_id +message"),
    "metric.add": ("Record a numeric observation", "+persona_id +label +value unit"),
    "draft.add": ("Save content for a persona", "+persona_id +title body platform status"),
    "draft.update": ("Edit a content draft or its editorial status", "+persona_id +id title body platform status"),
    "desktop.sidebar": ("Open the workspace and tab switcher", ""),
}
NUMBERS = {"x", "y", "dx", "dy", "value"}
INTEGERS = {"backend_id","minutes"}


def command_prefix():
    return [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, "-m", "sielent"]


def spawn_self(root, command, *options):
    args = [*command_prefix(), "--data-dir", str(root), command, *options]
    return subprocess.Popen(args, cwd=Path(__file__).resolve().parent.parent,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0), start_new_session=os.name!="nt")


class Workspace:
    def __init__(self, root):
        self.root = Path(root).expanduser().resolve()
        self.db = Store(self.root)
        self.browser = BrowserRuntime(self.root)

    def state(self, persona_id=None, *, browser_only=False):
        people = self.db.state(persona_id,browser_only=browser_only)
        def attach(p):
            p.update(running=False, control=False, tabs=[])
            try:
                status = self.browser.status(p["id"])
                p.update(running=status["running"], control=status["control"])
                if p["running"] and p["control"]:
                    p["tabs"] = self.browser.tabs(p["id"])
            except BrowserError as exc:
                p["browser_error"] = str(exc)
            return p
        if len(people) > 1:
            with ThreadPoolExecutor(max_workers=min(len(people),8)) as pool:
                people = list(pool.map(attach, people))
        else:
            people = list(map(attach, people))
        try:
            engine = self.browser.engine()
        except BrowserError as exc:
            engine = {"name":"Unavailable","path":"","version":"","error":str(exc)}
        return {"personas": people, "browser": engine, "now": now()}

    def act(self, data):
        if not isinstance(data,dict):
            raise Invalid("Expected a JSON object")
        action = field(data,"action",required=True,limit=80)
        if action not in ACTIONS:
            raise Invalid("Unknown action")
        fields = ACTIONS[action][1].split()
        required = {f[1:] for f in fields if f.startswith("+")}
        allowed = {f.lstrip("+") for f in fields} | {"action"}
        extra, missing = sorted(set(data)-allowed), sorted(required-set(data))
        if extra or missing:
            raise Invalid(f"Unexpected fields: {extra}; missing fields: {missing}")
        if action == "persona.list":
            return [{key:p[key] for key in ("id","name","color","running","control")}
                    for p in self.state(browser_only=True)["personas"]]
        if action == "desktop.sidebar":
            spawn_self(self.root,"sidebar")
            return {"opened":True}
        if not action.startswith(("browser.","tab.")):
            return self.db.mutate(action,data)
        pid = field(data,"persona_id",required=True,limit=64)
        self.db.require_persona(pid)
        rt = self.browser
        if action == "browser.launch":
            control = data.get("control",True)
            if type(control) is not bool:
                raise Invalid("control must be true or false")
            url = field(data,"url",limit=8000) or None
            result = rt.launch(pid,url=url,control=control)
        elif action == "browser.windows":
            return rt.windows(pid)
        elif action == "browser.close":
            result = rt.stop(pid)
        elif action == "tab.list":
            return rt.tabs(pid)
        elif action == "tab.open":
            url = field(data,"url",required=True,limit=8000)
            status = rt.status(pid)
            if not status["running"] or not status["control"]:
                result = rt.launch(pid,url=url,control=status["control"] if status["running"] else True)
            else:
                result = rt.open_tab(pid,url)
        else:
            tab = field(data,"tab_id",required=True,limit=128)
            if action == "tab.snapshot":
                return rt.snapshot(pid,tab)
            if action == "tab.screenshot":
                dest = self.root / "captures" / pid
                dest.mkdir(parents=True,exist_ok=True)
                return rt.screenshot(pid,tab,dest / (uuid4().hex+".png"))
            if action == "tab.navigate":
                result = rt.navigate(pid,tab,field(data,"url",required=True,limit=8000))
            elif action == "tab.type":
                if not isinstance(data["text"],str) or len(data["text"]) > 200000:
                    raise Invalid("Invalid text")
                result = rt.type_text(pid,tab,data["text"])
            elif action == "tab.key":
                result = rt.press_key(pid,tab,field(data,"key",required=True))
            elif action == "tab.click_node":
                result = rt.click_node(pid,tab,data["backend_id"])
            elif action == "tab.scroll":
                result = rt.scroll(pid,tab,data["x"],data["y"],data["dx"],data["dy"])
            elif action == "tab.click":
                result = rt.click(pid,tab,data["x"],data["y"])
            elif action == "tab.focus":
                result = rt.focus_tab(pid,tab)
            else:
                result = rt.close_tab(pid,tab)
        # Never log typed content, URL query strings, cookies or page text.
        if action in ("tab.open","tab.focus") and isinstance(result,dict) and result.get("id"):
            self.browser._save(self.root/"workspace-selection.json",{"persona_id":pid,"tab_id":result["id"]})
        self.db.record(pid,action)
        return result
