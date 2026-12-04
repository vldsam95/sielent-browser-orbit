"""Native companion window for switching personas and their Chrome tabs."""
from __future__ import annotations

import hashlib
import os
import sys
from contextlib import contextmanager
from queue import Empty, Queue
from threading import Event, Thread
import tkinter as tk
from tkinter import ttk


@contextmanager
def _instance(directory):
    """Yield a nonblocking activation check, or None if a window was notified."""
    key = hashlib.sha256(os.fsencode(os.path.normcase(str(directory)))).hexdigest()[:32]
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateEventW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)
        kernel.CreateEventW.restype = wintypes.HANDLE
        kernel.SetEvent.argtypes = (wintypes.HANDLE,)
        kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        ctypes.set_last_error(0)
        handle = kernel.CreateEventW(None, False, False, "Local\\Sielent.Sidebar." + key)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
                if not kernel.SetEvent(handle):
                    raise ctypes.WinError(ctypes.get_last_error())
                yield None
            else:
                yield lambda: kernel.WaitForSingleObject(handle, 0) == 0
        finally:
            kernel.CloseHandle(handle)
    elif sys.platform.startswith("linux"):
        import errno
        import socket

        # Linux abstract sockets disappear on close, including an unclean exit.
        address = "\0sielent-sidebar-" + str(os.getuid()) + "-" + key
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.setblocking(False)
            try:
                sock.bind(address)
            except OSError as exc:
                if exc.errno != errno.EADDRINUSE:
                    raise
                sock.sendto(b"activate", address)
                yield None
            else:
                def requested():
                    try:
                        return sock.recv(32) == b"activate"
                    except BlockingIOError:
                        return False
                yield requested
    else:
        yield lambda: False


def _worker(workspace, jobs, results, stopped):
    # Only the GUI thread touches Tk. Serial execution also keeps refreshes and
    # browser actions in the order in which the operator requested them.
    while not stopped.is_set():
        job = jobs.get()
        if job is None or stopped.is_set():
            return
        kind, payload = job
        try:
            result = workspace.state(browser_only=True) if kind == "state" else workspace.act(payload)
        except Exception as exc:
            results.put((kind, None, str(exc) or type(exc).__name__))
        else:
            results.put((kind, result, ""))


class Sidebar:
    def __init__(self, root, workspace):
        self.root = root
        self.jobs, self.results = Queue(), Queue()
        self.stopped = Event()
        self.people = []
        self.loaded = self.refresh_pending = self.action_pending = False
        self.action_message = ""
        self.rows = {}
        self.icons = {}
        self.filtering = False
        self.unfiltered_view = None
        self.timers = {}
        self.last_state_error = ""
        self.hint = ""

        root.title("SIELENT BROWSER · Sidebar")
        root.geometry(f"340x{min(690, max(360, root.winfo_screenheight() - 140))}+12+52")
        root.minsize(275, 310)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(2, weight=1)
        self.pinned = tk.BooleanVar(root, value=True)
        self.search = tk.StringVar(root)
        self.status = tk.StringVar(root, value="Loading workspace…")
        self.count = tk.StringVar(root)

        style = ttk.Style(root)
        style.configure("Sielent.Treeview", rowheight=27)
        header = ttk.Frame(root, padding=(12, 10, 8, 4))
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(1, weight=1)
        ttk.Label(header, text="Personas", font="TkHeadingFont").grid(row=0, column=0)
        ttk.Label(header, textvariable=self.count).grid(row=0, column=1, sticky="w", padx=5)
        ttk.Checkbutton(header, text="Pin on top", variable=self.pinned,
                        command=self._set_pin).grid(row=0, column=2)

        filters = ttk.Frame(root, padding=(12, 4, 12, 8))
        filters.grid(row=1, column=0, sticky="ew")
        filters.columnconfigure(1, weight=1)
        ttk.Label(filters, text="Search").grid(row=0, column=0, sticky="w", padx=(0, 7))
        self.search_box = ttk.Entry(filters, textvariable=self.search)
        self.search_box.grid(row=0, column=1, sticky="ew")

        panel = ttk.Frame(root, padding=(8, 0, 6, 0))
        panel.grid(row=2, column=0, sticky="nsew")
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(panel, columns=("kind",), selectmode="browse",
                                 style="Sielent.Treeview")
        self.tree.heading("#0", text="Persona / tab", anchor="w")
        self.tree.heading("kind", text="State", anchor="w")
        self.tree.column("#0", width=215, minwidth=120)
        self.tree.column("kind", width=72, minwidth=64, stretch=False)
        self.tree.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(panel, command=self.tree.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.tag_configure("saved", foreground="#486577")

        footer = ttk.Frame(root, padding=(12, 8, 12, 10))
        footer.grid(row=3, column=0, sticky="ew")
        footer.columnconfigure(0, weight=1)
        self.status_label = ttk.Label(footer, textvariable=self.status, wraplength=250)
        self.status_label.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        footer.bind("<Configure>", lambda e: self.status_label.configure(wraplength=max(120, e.width - 26)))
        ttk.Label(footer, text="Enter to open · Ctrl+F to search").grid(row=1, column=0, sticky="w")
        ttk.Button(footer, text="Refresh", width=8, command=self.refresh).grid(row=1, column=1)

        self.search.trace_add("write", lambda *_: self._later("filter", 70, self._render))
        self.search_box.bind("<Down>", self._from_search)
        self.search_box.bind("<Return>", self._from_search)
        self.search_box.bind("<Escape>", lambda _: self.search.set(""))
        root.bind("<Control-f>", self._focus_search)
        root.bind("<F5>", lambda _: self.refresh())
        self.tree.bind("<Return>", self._activate_selection)
        self.tree.bind("<space>", self._activate_selection)
        self.tree.bind("<ButtonRelease-1>", self._click)
        self._set_pin()
        Thread(target=_worker, args=(workspace, self.jobs, self.results, self.stopped),
               name="sielent-sidebar-io", daemon=True).start()
        self.refresh()
        self._later("results", 60, self._poll)

    def _later(self, key, delay, callback):
        timer = self.timers.pop(key, None)
        if timer:
            self.root.after_cancel(timer)
        if not self.stopped.is_set():
            def invoke():
                self.timers.pop(key, None)
                callback()
            self.timers[key] = self.root.after(delay, invoke)

    def _set_pin(self):
        try:
            self.root.attributes("-topmost", self.pinned.get())
        except tk.TclError:
            self.pinned.set(False)
            self._message("This window manager could not pin the sidebar.", error=True)

    def _message(self, message, error=False):
        self.status.set(message)
        self.status_label.configure(foreground="#a32b28" if error else "")

    def refresh(self):
        if not self.refresh_pending and not self.stopped.is_set():
            self.refresh_pending = True
            self.jobs.put(("state", None))

    def _poll(self):
        while True:
            try:
                kind, result, error = self.results.get_nowait()
            except Empty:
                break
            if kind == "state":
                self.refresh_pending = False
                self._later("refresh", 4000, self.refresh)
                if error:
                    self.last_state_error = error
                    self._message("Refresh failed. " + error, error=True)
                    continue
                self.people = result["personas"]
                hint = ("Select a persona or tab." if self.people else
                        "Create your first persona in the dashboard.")
                if not self.loaded or self.last_state_error or self.status.get() == self.hint:
                    self._message(hint)
                self.hint = hint
                self.loaded, self.last_state_error = True, ""
                self._render()
            else:
                self.action_pending = False
                self._message(error or self.action_message, error=bool(error))
                self.refresh()
        self._later("results", 80, self._poll)

    def _dot(self, color):
        if color not in self.icons:
            icon = tk.PhotoImage(master=self.root, width=12, height=12)
            for y, inset in enumerate((4, 2, 1, 1, 0, 0, 0, 0, 1, 1, 2, 4)):
                icon.put(color, to=(inset, y, 12 - inset, y + 1))
            self.icons[color] = icon
        return self.icons[color]

    def _view(self):
        return ({row for row in self.tree.get_children() if self.tree.item(row, "open")},
                self.tree.selection(), self.tree.focus(), self.tree.yview()[0])

    def _render(self):
        tree = self.tree
        needle = self.search.get().strip().casefold()
        opened, selection, focus, scroll = self._view()
        previous = set(self.rows)
        if needle and not self.filtering:
            self.unfiltered_view = opened, selection, focus, scroll
        if not needle and self.filtering:
            opened, selection, focus, scroll = self.unfiltered_view
        changed_filter = bool(needle) != self.filtering
        self.filtering = bool(needle)
        rows = {}
        visible = 0
        for p in self.people:
            pid = p["id"]
            parent = "persona:" + pid
            children = []
            match_persona = needle in p["name"].casefold()
            for kind, key in (("tab", "tabs"), ("saved", "saved_tabs")):
                for item in p.get(key, ()):
                    title = item.get("title") or item["url"] or "Untitled tab"
                    if match_persona or needle in (title + " " + item["url"]).casefold():
                        children.append((kind, item, title))
            if not match_persona and not children:
                continue
            running = p.get("running", False)
            state = "Closed"
            if running:
                state = f"Live · {len(p.get('tabs', []))}" if p.get("control") else "Manual"
            if p.get("browser_error"):
                state = "Check"
            rows[parent] = ("", p["name"], state, p, None)
            visible += 1
            for kind, item, title in children:
                rows[f"{parent}/{kind}:{item['id']}"] = (
                    parent, title, "Open tab" if kind == "tab" else "Saved link", p, item)
        # Keep widgets for unchanged rows so polling never resets a selection,
        # an expanded branch or the scroll position during keyboard navigation.
        for row in previous.difference(rows):
            if tree.exists(row):
                tree.delete(row)
        positions = {}
        for row, data in rows.items():
            parent, label, state, persona, _ = data
            index = positions.get(parent, 0)
            positions[parent] = index + 1
            options = {"text": label, "values": (state,)}
            if not parent:
                options["image"] = self._dot(persona.get("color") or "#5266ba")
            elif state == "Saved link":
                options["tags"] = ("saved",)
            if row not in previous or not tree.exists(row):
                tree.insert(parent, index, iid=row, **options)
                if not parent:
                    tree.item(row, open=bool(needle) or row in opened or persona.get("running", False))
            else:
                old = self.rows[row]
                if old[1:3] != data[1:3] or old[3].get("color") != persona.get("color"):
                    tree.item(row, **options)
                if tree.index(row) != index:
                    tree.move(row, parent, index)
            if changed_filter and not parent:
                tree.item(row, open=bool(needle) or row in opened)
        self.rows = rows
        self.count.set(f"{visible} / {len(self.people)}" if needle else str(len(self.people)))
        if selection and tree.exists(selection[0]) and tree.selection() != selection:
            tree.selection_set(selection[0])
        if focus and tree.exists(focus) and tree.focus() != focus:
            tree.focus(focus)
        if rows and (previous != set(rows) or changed_filter):
            tree.yview_moveto(0 if changed_filter and needle else scroll)

    def _focus_search(self, _event):
        self.search_box.focus_set()
        self.search_box.selection_range(0, tk.END)
        return "break"

    def _from_search(self, _event):
        self._render()
        roots = self.tree.get_children()
        if roots:
            row = roots[0]
            self.tree.selection_set(row)
            self.tree.focus(row)
            self.tree.focus_set()
            self.tree.see(row)
        return "break"

    def _activate_selection(self, _event):
        selected = self.tree.selection()
        if selected:
            self._activate(selected[0])
        return "break"

    def _click(self, event):
        if self.tree.identify_region(event.x, event.y) not in ("tree", "cell"):
            return
        if "indicator" in self.tree.identify_element(event.x, event.y):
            return
        self._activate(self.tree.identify_row(event.y))

    def _activate(self, row):
        if self.action_pending or row not in self.rows:
            return
        parent, title, state, p, item = self.rows[row]
        control = bool(p.get("control")) if p.get("running") else True
        action = {"persona_id": p["id"]}
        if not parent:
            self.tree.item(row, open=True)
            action.update(action="browser.launch", control=control)
        elif state == "Open tab":
            action.update(action="tab.focus", tab_id=item["id"])
        else:
            # Workspace rechecks the live process when opening a URL, including
            # the case where a manual browser opened since the last refresh.
            action.update(action="tab.open", url=item["url"])
        self.action_message = f"Opened {title}."
        self.action_pending = True
        self._message(f"Opening {title}…")
        self.jobs.put(("action", action))

    def close(self):
        self.stopped.set()
        self.jobs.put(None)
        for timer in self.timers.values():
            self.root.after_cancel(timer)
        self.timers.clear()
        self.root.destroy()

    def watch_activation(self, requested):
        if requested():
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()
        self._later("instance", 300, lambda: self.watch_activation(requested))


def run_sidebar(app):
    with _instance(app.root) as requested:
        if requested is not None:
            root = tk.Tk()
            sidebar = Sidebar(root, app)
            sidebar.watch_activation(requested)
            root.mainloop()
