"""Interactive Google entry point. Account pages stay in a standalone browser."""
from concurrent.futures import ThreadPoolExecutor
import tkinter as tk
from tkinter import messagebox,ttk

from .browser import BrowserError


SEARCH = "https://www.google.com/"
SIGN_IN = "https://accounts.google.com/"


def needs_restart(runtime,pid,state):
    return state["running"] and (state["control"] or any(w.get("hosted") for w in runtime.windows(pid)))


def open_interactive(app,pid,url,confirmed_pid=None):
    app.db.require_persona(pid)
    runtime=app.browser
    state=runtime.status(pid)
    if needs_restart(runtime,pid,state):
        if confirmed_pid is None or state["pid"]!=confirmed_pid:
            raise BrowserError("The browser state changed. Select the persona again.")
        runtime.stop(pid,expected_pid=confirmed_pid)
    return runtime.launch(pid,url=url,control=False)


def run(app,selected=None):
    root=tk.Tk()
    root.title("SIELENT · Google")
    root.resizable(False,False)
    container=ttk.Frame(root,padding=20)
    container.pack(fill="both",expand=True)
    people=app.db.state(browser_only=True)
    ids=[p["id"] for p in people]
    names=[p["name"] for p in people]
    labels=[name if names.count(name)==1 else f"{name} · {p['id'][:8]}" for p,name in zip(people,names)]
    ttk.Label(container,text="Google in a standard Chrome window",font=("Segoe UI Semibold",15)).pack(anchor="e")
    ttk.Label(container,text="Persona",padding=(0,12,0,4)).pack(anchor="e")
    chooser=ttk.Combobox(container,state="readonly",values=labels,width=38,justify="right")
    chooser.pack(fill="x")
    if selected in ids:
        chooser.current(ids.index(selected))
    elif len(ids)==1:
        chooser.current(0)
    destination=tk.StringVar(value=SIGN_IN)
    for title,url in (("Sign in to Google",SIGN_IN),("Google Search",SEARCH)):
        ttk.Radiobutton(container,text=title,value=url,variable=destination).pack(anchor="e",pady=(8,0))
    status=tk.StringVar(value="Select a persona" if people else "Create a persona in Workspaces to get started")
    ttk.Label(container,textvariable=status,wraplength=330).pack(pady=(12,6))
    worker=ThreadPoolExecutor(max_workers=1)
    def start():
        index=chooser.current()
        if index<0:
            chooser.focus_set()
            return
        pid=ids[index]
        state=app.browser.status(pid)
        approved=None
        if needs_restart(app.browser,pid,state):
            if not messagebox.askokcancel("Switch to a standard window",
                    f"The window for {labels[index]} will close and reopen with the same profile. Save any text you are editing before continuing.",
                    parent=root):
                return
            approved=state["pid"]
        submit.configure(state="disabled")
        root.protocol("WM_DELETE_WINDOW",lambda:None)
        status.set("Opening the persona window…")
        future=worker.submit(open_interactive,app,pid,destination.get(),approved)
        def finish():
            if not future.done():
                root.after(100,finish)
                return
            try:
                future.result()
            except Exception as exc:
                status.set(str(exc))
                submit.configure(state="normal")
                root.protocol("WM_DELETE_WINDOW",root.destroy)
            else:
                root.destroy()
        root.after(100,finish)
    submit=ttk.Button(container,text="Open in browser",command=start)
    submit.pack(fill="x")
    if not people:
        submit.configure(state="disabled")
    chooser.focus_set()
    try:
        root.mainloop()
    finally:
        worker.shutdown(wait=False)
