"""Single Windows workspace for persistent Chrome identities."""
import ctypes
import json
import time
import tkinter as tk
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from tkinter import simpledialog, ttk, messagebox
from urllib.parse import urlsplit

from .core import spawn_self
from .sidebar import _instance
from .windowhost import WindowHost, owner
from .layout import tab_fingerprint,load_layout,match
from . import native_tabs
from .tabstrip import TabStrip

BG = "#171a20"
PANEL = "#242830"
FG = "#edf0f7"
MUTED = "#adb6c7"
COLORS = ["#ab9ce9","#edaaa8","#a0c6af","#95beea","#efc18d"]


def button(parent, text, command, bg=PANEL, fg=FG):
    return tk.Button(parent,text=text,command=command,bg=bg,fg=fg,activebackground="#48515f",
                     activeforeground="white",relief="flat",bd=0,padx=9,pady=5,
                     font=("Segoe UI",10),cursor="hand2",highlightthickness=0)


class Workbench:
    def __init__(self,root,app):
        self.root,self.app = root,app
        self.people,self.remember = {},{}
        self.order = []
        self.layout_path = app.root/"workbench-layout.json"
        self.saved = load_layout(self.layout_path)
        # Older versions unconditionally started manual browsing in agent mode.
        self.modes = {w["id"]:bool(w.get("control") and self.saved.get("explicit_modes"))
                      for w in self.saved["windows"]}
        self.native_cache = {}
        self.manual_sessions = {}
        self.restore = sorted(self.modes,key=lambda p:p==self.saved.get("active"))
        self.restoring = bool(self.restore)
        self.stopping = False
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.job = None
        self.refresh_at = 0
        self.closed = False
        self.closing = False
        self.pending = deque()
        self.signature = None
        self.text = tk.StringVar(value="Select a persona in the sidebar")
        self.query = tk.StringVar()
        root.title("SIELENT BROWSER · Workspaces")
        root.geometry("1220x800")
        root.minsize(720,440)
        root.configure(background=BG)
        root.protocol("WM_DELETE_WINDOW",self.close)
        top = tk.Frame(root,bg=BG)
        top.pack(fill="x")
        mark=tk.Canvas(top,width=32,height=36,bg=BG,highlightthickness=0)
        mark.pack(side="left",padx=(12,1))
        for x,y in ((5,11),(8,18)):
            mark.create_polygon(x,y+5,x+4,y,x+20,y-1,x+16,y+4,fill="#a9dfca",outline="")
        tk.Label(top,text="SIELENT",bg=BG,fg=FG,font=("Segoe UI Semibold",12),
                 padx=6,pady=9).pack(side="left")
        button(top,"＋",self.add_tab).pack(side="right",padx=4)
        button(top,"›",lambda:self.canvas.xview_scroll(4,"units")).pack(side="right")
        button(top,"‹",lambda:self.canvas.xview_scroll(-4,"units")).pack(side="right")
        self.canvas = TabStrip(top,self.choose,self.reorder,self.close_tab)
        self.canvas.pack(side="left",fill="x",expand=True)
        self.canvas.bind_all("<Shift-MouseWheel>",self.scroll_tabs,add="+")
        body = tk.PanedWindow(root,orient="horizontal",bg=BG,sashwidth=4,bd=0)
        body.pack(fill="both",expand=True)
        rail = tk.Frame(body,bg=PANEL,width=240)
        body.add(rail,minsize=155,width=245,stretch="never")
        tk.Label(rail,text="Workspaces",bg=PANEL,fg=FG,anchor="w",padx=13,
                 font=("Segoe UI Semibold",15),pady=10).pack(fill="x")
        row = tk.Frame(rail,bg=PANEL)
        row.pack(fill="x",padx=8)
        tk.Label(row,text="General Browsing",bg=PANEL,fg=FG,font=("Segoe UI Semibold",10)).pack(side="left")
        button(row,"＋ Persona",self.add_persona).pack(side="right")
        search = tk.Entry(rail,textvariable=self.query,bg=BG,fg=FG,insertbackground=FG,
                          relief="flat",font=("Segoe UI",10))
        tk.Label(rail,text="Search personas and tabs",bg=PANEL,fg=MUTED,anchor="w",padx=12).pack(fill="x")
        search.pack(fill="x",padx=11,pady=(4,12),ipady=5)
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("Work.Treeview",background=PANEL,fieldbackground=PANEL,foreground=FG,
                        rowheight=28,borderwidth=0,font=("Segoe UI",10))
        style.map("Work.Treeview",background=[("selected","#454e5d")],foreground=[("selected","white")])
        tree_area=tk.Frame(rail,bg=PANEL)
        tree_area.pack(fill="both",expand=True,padx=(4,0))
        self.tree = ttk.Treeview(tree_area,show="tree",style="Work.Treeview",selectmode="browse")
        scroll=ttk.Scrollbar(tree_area,orient="vertical",command=self.tree.yview)
        scroll.pack(side="right",fill="y")
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(fill="both",expand=True)
        self.tree.bind("<ButtonRelease-1>",self.tree_click)
        self.tree.bind("<Return>",lambda _: self.select_row(self.tree.focus()))
        self.query.trace_add("write",lambda *_: self.render(True))
        button(rail,"Google in a standard window",self.open_google,bg="#244e42",fg="#ddf8ea").pack(fill="x",padx=8,pady=4)
        button(rail,"Dashboard",lambda:spawn_self(app.root,"dashboard")).pack(fill="x",padx=8,pady=8)
        button(rail,"Keyboard shortcuts    F1",self.help,fg=MUTED).pack(fill="x",padx=8)
        self.surface = tk.Frame(body,bg="#111419")
        body.add(self.surface,stretch="always")
        self.welcome = tk.Frame(self.surface,bg="#111419")
        art=tk.Canvas(self.welcome,width=130,height=76,bg="#111419",highlightthickness=0)
        art.pack()
        for x,y,c in ((36,7,"#ad9cdd"),(25,16,"#94b6e1"),(14,25,"#a2cdb8")):
            art.create_rectangle(x,y,x+78,y+43,fill="#242a32",outline=c,width=2)
            art.create_line(x+1,y+10,x+77,y+10,fill=c)
            art.create_line(x+9,y+5,x+28,y+5,fill=c,width=2)
        tk.Label(self.welcome,text="Select a persona to browse",font=("Segoe UI Semibold",18),
                 bg="#111419",fg=FG,pady=10).pack()
        button(self.welcome,"＋  New persona",self.add_persona,bg="#244e42",fg="#ddf8ea").pack()
        self.welcome.place(relx=.5,rely=.5,anchor="center")
        self.host = WindowHost(self.surface)
        tk.Label(root,textvariable=self.text,bg=BG,fg=MUTED,anchor="w",padx=10,pady=3).pack(fill="x")
        self.signal = app.root/"workspace-selection.json"
        self.last_signal = self.signal.stat().st_mtime_ns if self.signal.exists() else 0
        # Windows virtual-key codes keep shortcuts working in Hebrew and Russian layouts.
        self.shortcuts={84:self.add_tab,87:self.close_selected,70:search.focus_set}
        root.bind_class("WorkspaceKeys","<Control-KeyPress>",self.shortcut)
        root.bind("<F1>",lambda _:self.help())
        def install_keys(widget):
            widget.bindtags(("WorkspaceKeys",*widget.bindtags()))
            for child in widget.winfo_children():
                install_keys(child)
        install_keys(root)
        root.after(30,self.tick)

    def shortcut(self,event):
        if event.keycode==9:
            self.cycle(-1 if event.state&1 else 1)
            return "break"
        if event.keycode in self.shortcuts:
            self.shortcuts[event.keycode]()
            return "break"

    def help(self):
        messagebox.showinfo("SIELENT · Keyboard shortcuts",
            "Tab bar or sidebar\nCtrl+T  ·  New tab in the active persona\nCtrl+W  ·  Close the selected tab\n"
            "Ctrl+Tab / Ctrl+Shift+Tab  ·  Switch tabs\nCtrl+F  ·  Search the sidebar\n"
            "Drag  ·  Reorder the tab bar\nMiddle-click  ·  Close a tab\n\n"
            "In Chrome\nCtrl+L  ·  Type an address or search\nAlt+← / Alt+→  ·  History\n"
            "Ctrl+Shift+T  ·  Reopen a closed tab",parent=self.root)

    def reorder(self,order):
        self.order=order
        self.render(True)
        self.persist()

    def cycle(self,step):
        if self.order:
            current=(self.host.active,self.remember.get(self.host.active))
            index=self.order.index(current) if current in self.order else -1
            self.choose(*self.order[(index+step)%len(self.order)])

    def close_selected(self):
        pid=self.host.active
        if self.remember.get(pid):
            self.close_tab(pid,self.remember[pid])

    def close_tab(self,pid,tab):
        if self.job:
            self.pending.append(("close",pid,tab))
            return
        if pid not in self.people:
            return
        frame=self.host.frames.get(pid)
        manual=not self.people[pid]["control"]
        if manual and frame and self.host.active!=pid and self.host.owned(frame):
            self.host.select(pid)
        def work():
            if manual:
                if not frame or owner(frame.hwnd)!=frame.pid:
                    raise RuntimeError("The persona window closed")
                native_tabs.close_tab(frame.hwnd,frame.pid,tab)
                self.native_cache.pop(pid,None)
            else:
                self.app.browser.close_tab(pid,tab)
            return self.read()
        self.submit(work,self.update)

    def persist(self):
        if self.restoring or self.stopping:
            return
        windows=[{"id":pid,"control":self.people[pid]["control"]} for pid,f in self.host.frames.items()
                 if self.host.owned(f) and pid in self.people]
        tabs={(pid,t["id"]):t for pid,p in self.people.items() for t in p["tabs"]}
        records=[{"persona":pid,"id":tab,"url":tab_fingerprint(tabs[pid,tab]),
                  "selected":self.remember.get(pid)==tab} for pid,tab in self.order if (pid,tab) in tabs]
        layout={"version":1,"explicit_modes":True,"windows":windows,"active":self.host.active,"tabs":records}
        if layout!=self.saved:
            self.app.browser._save(self.layout_path,layout)
            self.saved=layout

    def scroll_tabs(self,event):
        self.canvas.xview_scroll(-1 if event.delta>0 else 1,"units")

    def tree_click(self,event):
        if "indicator" not in self.tree.identify_element(event.x,event.y):
            self.select_row(self.tree.identify_row(event.y))

    def select_row(self,row):
        if row:
            pid,_,tab = row.partition("/")
            self.choose(pid,tab or None)

    def open_google(self):
        selected=self.tree.selection()
        pid=selected[0].split("/",1)[0] if selected else self.host.active
        spawn_self(self.app.root,"google",*(("--persona",pid) if pid else ()))

    def read(self,native_ready=None):
        people=self.app.state(browser_only=True)["personas"]
        pid=self.host.active
        for p in people:
            if p["id"]==pid and p["running"] and p["control"]:
                p["visible_tab"]=self.app.browser.visible_tab(pid,p["tabs"],self.remember.get(pid))
            if p["running"] and not p["control"]:
                key=p["id"]
                frame=self.host.frames.get(key)
                if frame and owner(frame.hwnd)==frame.pid:
                    cached=self.native_cache.get(key)
                    if (key==pid and key!=native_ready) or not cached or cached[0]!=frame.hwnd:
                        try:
                            tabs=native_tabs.list_tabs(frame.hwnd,frame.pid)
                            self.native_cache[key]=(frame.hwnd,tabs)
                        except (OSError,RuntimeError) as exc:
                            p["browser_error"]=str(exc)
                    cached=self.native_cache.get(key)
                    if cached and cached[0]==frame.hwnd:
                        p["tabs"]=cached[1]
                        p["visible_tab"]=next((t["id"] for t in cached[1] if t["selected"]),None)
        return people

    def update(self,people):
        self.people = {p["id"]:p for p in people}
        for p in people:
            if p.get("visible_tab"):
                self.remember[p["id"]]=p["visible_tab"]
        if self.restoring:
            restored=match(self.saved["tabs"],self.people)
            self.order=list(restored.values())
        if self.host.active and (not self.people.get(self.host.active,{}).get("running")
                                 or not self.host.owned(self.host.frames[self.host.active])):
            self.host.active=None
            remaining=next((key for key,frame in reversed(self.host.frames.items())
                            if self.people.get(key,{}).get("running") and self.host.owned(frame)),None)
            if remaining and not self.closing:
                self.host.select(remaining)
                self.text.set(self.people[remaining]["name"])
            else:
                self.welcome.place(relx=.5,rely=.5,anchor="center")
        self.render()
        self.persist()

    def render(self,force=False):
        needle = self.query.get().strip().casefold()
        pairs = {(p["id"],t["id"]):(p,t) for p in self.people.values() for t in p["tabs"]}
        self.order = [pair for pair in self.order if pair in pairs]
        self.order.extend(pair for pair in pairs if pair not in self.order)
        signature = (tuple((pid,p["name"],p["color"],p["running"],p["control"]) for pid,p in self.people.items()),
                     tuple((key,pairs[key][1]["title"],pairs[key][1]["url"]) for key in self.order),
                     self.host.active, tuple(self.remember.items()),needle)
        if not force and signature == self.signature:
            return
        self.signature = signature
        collapsed = {i for i in self.tree.get_children() if not self.tree.item(i,"open")}
        scroll=self.tree.yview()[0] if self.tree.get_children() else 0
        self.tree.delete(*self.tree.get_children())
        active = self.host.active
        for pid,p in self.people.items():
            matches = [(t["id"],t["title"] or t["url"]) for t in p["tabs"] if
                       not needle or needle in (p["name"]+" "+t["title"]+" "+t["url"]).casefold()]
            if needle and not matches and needle not in p["name"].casefold():
                continue
            self.tree.tag_configure(pid,foreground=p["color"])
            self.tree.insert("","end",pid,text="●  "+p["name"],tags=(pid,),open=pid not in collapsed)
            for tab,title in matches:
                self.tree.insert(pid,"end",pid+"/"+tab,text=title or "New tab")
        entries=[]
        for pid,tab in self.order:
            p,t = pairs[pid,tab]
            title = t["title"] or urlsplit(t["url"]).hostname or "New tab"
            selected = pid==active and tab==self.remember.get(pid)
            entries.append(((pid,tab),title,p["color"]))
            if selected and self.tree.exists(pid+"/"+tab):
                self.tree.selection_set(pid+"/"+tab)
        self.canvas.render(entries,(active,self.remember.get(active)))
        self.tree.yview_moveto(scroll)

    def submit(self,work,done):
        if self.job:
            return False
        self.job = (self.executor.submit(work),done)
        return True

    def tick(self):
        if self.closed:
            return
        if self.job and self.job[0].done():
            future,done = self.job
            self.job = None
            try:
                done(future.result())
            except Exception as exc:
                self.text.set(str(exc))
        if self.closed:
            return
        if self.closing and not self.job:
            self.close()
        if self.closing:
            if not self.closed:
                self.root.after(70,self.tick)
            return
        if not self.job and self.restoring:
            if self.restore:
                self.choose(self.restore.pop(0))
            else:
                self.restoring=False
                self.persist()
        if not self.job and self.pending:
            action,pid,tab=self.pending.popleft()
            if action=="close":
                self.close_tab(pid,tab)
            else:
                self.choose(pid,tab,create=action=="create")
        if not self.job and self.signal.exists():
            try:
                stamp = self.signal.stat().st_mtime_ns
                if stamp != self.last_signal:
                    data = json.loads(self.signal.read_text(encoding="utf-8"))
                    self.last_signal = stamp
                    self.choose(data["persona_id"],data["tab_id"])
            except (OSError,ValueError,KeyError):
                pass
        if not self.job and time.monotonic() >= self.refresh_at:
            self.refresh_at = time.monotonic()+2
            self.submit(self.read,self.update)
        self.root.after(70,self.tick)

    def choose(self,pid,tab=None,create=False):
        if self.job:
            if not create and self.pending and self.pending[-1][0]=="select":
                self.pending.pop()
            self.pending.append(("create" if create else "select",pid,tab))
            return
        rt = self.app.browser
        known = self.host.frames.get(pid)
        mounted = known if known and self.host.owned(known) else None
        # Chromium can show a hidden native frame during tab selection. Make
        # the chosen persona visible first so two accounts never overlap.
        if mounted and self.host.active!=pid:
            self.host.select(pid)
        preferred = self.remember.get(pid)
        saved_records=[t for t in self.saved["tabs"] if t["persona"]==pid] if self.restoring else []
        self.text.set("Opening the selected persona…")
        def prepare():
            self.app.db.require_persona(pid)
            st = rt.status(pid)
            was_running = st["running"]
            if tab and not st["running"]:
                raise RuntimeError("The tab has closed. Select a tab from the refreshed list.")
            if not st["running"]:
                st = rt.launch(pid,control=self.modes.get(pid,False) if self.restoring else False)
                if not st["control"]:
                    self.manual_sessions[pid]=st["pid"]
            if (not st["control"] and was_running and not mounted
                    and self.manual_sessions.get(pid)!=st["pid"]):
                # A separate human sign-in window belongs to its operator.
                rt.launch(pid,control=False)
                return None,st["pid"],None,self.read()
            frames = []
            for _ in range(40):
                frames = [w for w in rt.windows(pid) if not w.get("hosted")]
                if mounted or frames:
                    break
                time.sleep(.075)
            # A popup or second native window must never be mistaken for a requested tab.
            if mounted and (frames or owner(mounted.hwnd)!=st["pid"]):
                raise RuntimeError("This persona has an additional window. Finish there or close it, then return.")
            if mounted:
                hwnd = mounted.hwnd
            elif len(frames)==1:
                hwnd = frames[0]["id"]
            else:
                raise RuntimeError("The persona needs one main Chrome window. Check its open windows.")
            target = None
            if st["control"]:
                ts = rt.tabs(pid)
                ids = [t["id"] for t in ts]
                if tab and tab not in ids:
                    raise RuntimeError("The selected tab is no longer open.")
                if create:
                    target = rt.open_new_tab(pid)["id"]
                else:
                    target = tab or (preferred if preferred in ids else None)
                    selected=next((r for r in saved_records if r.get("selected")),None)
                    if not target and selected:
                        until=time.monotonic()+4
                        while True:
                            restored=match(saved_records,{pid:{"tabs":ts}})
                            pair=restored.get((pid,selected["id"]))
                            if pair or time.monotonic()>=until:
                                target=pair[1] if pair else None
                                break
                            time.sleep(.12)
                            ts=rt.tabs(pid)
                    if not target and len(ids)==1:
                        target = ids[0]
                if target:
                    rt.focus_tab(pid,target)
            if not st["control"]:
                acted=None
                if create:
                    acted=native_tabs.new_tab(hwnd,st["pid"])
                elif tab:
                    acted=native_tabs.select_tab(hwnd,st["pid"],tab)
                # A new Chrome frame can appear before its accessibility provider.
                # Mount it even if the tab strip is still loading. tick() retries.
                try:
                    ts=native_tabs.list_tabs(hwnd,st["pid"])
                except native_tabs.NativeTabError:
                    old_hwnd,old_tabs=self.native_cache.get(pid,(None,[]))
                    ts=list(old_tabs) if old_hwnd==hwnd else []
                    if acted:
                        ts=[dict(t,selected=False) for t in ts if t["id"]!=acted["id"]]
                        ts.append(acted)
                # Chrome restores its selected native tab by session. A title
                # can change or be duplicated, so never select a tab by title.
                target=next((t["id"] for t in ts if t["selected"]),None)
                self.native_cache[pid]=(hwnd,ts)
            people=self.read(native_ready=pid if not st["control"] else None)
            if not st["control"]:
                for p in people:
                    if p["id"]==pid:
                        p["tabs"]=ts
                        p["visible_tab"]=target
            return hwnd,st["pid"],target,people
        def display(value):
            hwnd,browser_pid,target,people = value
            if hwnd is None:
                self.update(people)
                self.text.set(self.people[pid]["name"]+" · Standard browser window")
                return
            self.host.mount(pid,hwnd,browser_pid)
            self.welcome.place_forget()
            self.remember[pid] = target
            self.update(people)
            mode="Agent control" if self.people[pid]["control"] else "Manual browsing"
            self.text.set("●  "+self.people[pid]["name"]+"   ·   "+mode)
        self.submit(prepare,display)

    def add_persona(self):
        name = simpledialog.askstring("SIELENT","Name for the new persona",parent=self.root)
        if name and name.strip():
            color = COLORS[len(self.people)%len(COLORS)]
            result = self.app.act({"action":"persona.create","name":name,"color":color})
            self.choose(result["id"])

    def add_tab(self):
        if self.host.active:
            self.choose(self.host.active,create=True)
        elif not self.people:
            self.add_persona()
        else:
            self.text.set("Select a persona before opening a tab")

    def close(self):
        self.closing=True
        self.pending.clear()
        if self.job or self.stopping:
            return
        def finish(errors):
            self.host.release()
            self.closed=True
            self.executor.shutdown(wait=False,cancel_futures=True)
            if errors:
                messagebox.showwarning("SIELENT","Chrome needs you to finish closing the persona window.\n"+"\n".join(errors),parent=self.root)
            self.root.destroy()
        def shutdown(people):
            self.update(people)
            owned=[(pid,f.pid) for pid,f in self.host.frames.items() if self.host.owned(f)]
            self.stopping=True
            def stop_browsers():
                def stop_one(item):
                    pid,process_id=item
                    try:
                        if self.app.browser.status(pid)["pid"]==process_id:
                            self.app.browser.stop(pid,expected_pid=process_id)
                    except Exception as exc:
                        return str(exc)
                    return None
                with ThreadPoolExecutor(max_workers=min(4,max(1,len(owned)))) as group:
                    return [error for error in group.map(stop_one,owned) if error]
            self.submit(stop_browsers,finish)
        self.text.set("Saving the workspace and closing Chrome windows…")
        self.submit(self.read,shutdown)


def run_workbench(app):
    with _instance(app.root/"workbench") as requested:
        if requested is None:
            return
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        root = tk.Tk()
        wb = Workbench(root,app)
        def activate():
            if requested():
                root.deiconify()
                root.lift()
            root.after(300,activate)
        activate()
        try:
            root.mainloop()
        finally:
            if not wb.closed:
                wb.close()
