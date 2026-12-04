"""Opt-in headed test for native tab selection across two isolated identities."""
import os
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


@unittest.skipUnless(sys.platform=="win32" and os.environ.get("SIELENT_TEST_WINDOW")=="1",
                     "requires an interactive Windows desktop")
class WorkbenchTests(unittest.TestCase):
    def test_visible_tab_isolation_and_repeated_selection(self):
        import tkinter as tk
        import ctypes
        from sielent.core import Workspace
        from sielent.workbench import Workbench
        from ctypes import wintypes
        from sielent.windowhost import get_owner,get_rect,client_rect,to_screen,foreground,api
        top_at=api("WindowFromPoint",wintypes.HWND,wintypes.POINT)
        top_root=api("GetAncestor",wintypes.HWND,wintypes.HWND,wintypes.UINT)
        class Page(BaseHTTPRequestHandler):
            def do_GET(self):
                cookie = self.headers.get("Cookie","")
                self.send_response(200)
                if self.path.startswith("/set/"):
                    self.send_header("Set-Cookie","who="+self.path[5:]+"; Path=/; HttpOnly; Max-Age=3600")
                self.send_header("Content-Type","text/html")
                self.end_headers()
                color = "#a33044" if "who=one" in cookie else "#2975ab" if "who=two" in cookie else "#cacaca"
                self.wfile.write(f"<title>{cookie}</title><body style='background:{color}'>{cookie}</body>".encode())
            def log_message(self,*args):
                pass
        server = ThreadingHTTPServer(("127.0.0.1",0),Page)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = "http://127.0.0.1:"+str(server.server_port)
        with tempfile.TemporaryDirectory() as raw:
            app = Workspace(Path(raw))
            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
            root = tk.Tk()
            wb = Workbench(root,app)
            # Native Chrome treats a top-level entirely off-screen as occluded.
            root.geometry("900x630+45+60")
            pool = ThreadPoolExecutor(max_workers=1)
            ids,tabs = [],[]
            def wait(predicate,timeout=24):
                until = time.monotonic()+timeout
                while time.monotonic()<until:
                    root.update()
                    if predicate():
                        return
                    time.sleep(.035)
                self.fail("Native workspace timeout: "+wb.text.get())
            def io(work):
                future = pool.submit(work)
                wait(future.done)
                return future.result()
            def title_reached(pid, title):
                return any(t["title"]==title for t in io(lambda: app.browser.tabs(pid)))
            def select_from_workspace():
                # Model the physical click that gives a user permission to
                # switch the foreground window. Background SetFocus/lift alone
                # cannot transfer foreground rights from another process.
                root.attributes("-topmost", True)
                root.update()
                point=wintypes.POINT(root.winfo_rootx()+18,root.winfo_rooty()+16)
                try:
                    wait(lambda: top_root(top_at(point),2) == wb.host.wrapper())
                    self.assertTrue(ctypes.windll.user32.SetCursorPos(point.x,point.y))
                    self.assertEqual(top_root(top_at(point),2),wb.host.wrapper())
                    ctypes.windll.user32.mouse_event(2,0,0,0,0)
                    ctypes.windll.user32.mouse_event(4,0,0,0,0)
                    wait(lambda: foreground() == wb.host.wrapper())
                finally:
                    root.attributes("-topmost", False)
            try:
                for label in ("one","two"):
                    pid = app.act({"action":"persona.create","name":label})["id"]
                    ids.append(pid)
                    io(lambda: app.browser.launch(pid,url+"/set/"+label,control=True))
                    # Navigate only after the first response has committed its cookie.
                    wait(lambda: any(t["url"].endswith("/set/"+label) and t["title"] for t in io(lambda: app.browser.tabs(pid))))
                    target = io(lambda:app.browser.open_tab(pid,url+"/page"))["id"]
                    wait(lambda: title_reached(pid,"who="+label))
                    io(lambda:app.browser.navigate(pid,target,url+"/article?edition="+label+"#notes"))
                    wait(lambda:any(t["id"]==target and t["url"].endswith("#notes") for t in io(lambda:app.browser.tabs(pid))))
                    tabs.append(target)
                before = [len(io(lambda:app.browser.tabs(pid))) for pid in ids]
                for i in (0,1,0,0,1):
                    wait(lambda: wb.job is None)
                    # A user selects a tab from the workspace, so it must be
                    # foreground before checking Chrome's real occlusion state.
                    select_from_workspace()
                    wb.choose(ids[i],tabs[i])
                    wait(lambda: wb.job is None and wb.host.active==ids[i])
                    f = wb.host.frames[ids[i]]
                    self.assertEqual(get_owner(f.hwnd,4),wb.host.wrapper())
                    origin,bounds,view=wintypes.POINT(),wintypes.RECT(),wintypes.RECT()
                    self.assertTrue(to_screen(wb.surface.winfo_id(),ctypes.byref(origin)))
                    self.assertTrue(client_rect(wb.surface.winfo_id(),ctypes.byref(view)))
                    self.assertTrue(get_rect(f.hwnd,ctypes.byref(bounds)))
                    self.assertEqual((bounds.left,bounds.top,bounds.right-bounds.left,bounds.bottom-bounds.top),
                                     (origin.x,origin.y,view.right,view.bottom))
                    self.assertTrue(ctypes.windll.user32.IsWindowVisible(f.hwnd))
                    self.assertIn(f.hwnd,[w["id"] for w in io(lambda:app.browser.windows(ids[i]))])
                    def visible_page():
                        with app.browser._channel(ids[i]) as link:
                            link.attach(tabs[i])
                            value = link.call("Runtime.evaluate",{"expression":"[document.visibilityState, document.title]","returnByValue":True})
                            return value["result"]["value"]
                    point=wintypes.POINT((bounds.left+bounds.right)//2,(bounds.top+bounds.bottom)//2)
                    wait(lambda: foreground()==f.hwnd and top_root(top_at(point),2)==f.hwnd)
                    wait(lambda:io(visible_page)==["visible","who="+("one","two")[i]])
                    if ids[1-i] in wb.host.frames:
                        self.assertFalse(ctypes.windll.user32.IsWindowVisible(wb.host.frames[ids[1-i]].hwnd))
                self.assertEqual([len(io(lambda:app.browser.tabs(pid))) for pid in ids],before)
                # Drag the second tab through the real widget's mouse bindings.
                wb.root.update_idletasks()
                key=wb.order[1]
                widget=wb.canvas.items[key][0]
                widget.event_generate("<ButtonPress-1>",x=12,y=10)
                widget.event_generate("<B1-Motion>",x=-150,y=10)
                widget.event_generate("<ButtonRelease-1>",x=-150,y=10)
                self.assertEqual(wb.order[0],key)
                wb.tree.focus_force()
                wait(lambda:root.focus_get()==wb.tree)
                wb.tree.event_generate("<KeyPress>",keycode=84,state=4,when="tail")
                wait(lambda:len(io(lambda:app.browser.tabs(ids[1])))==before[1]+1 and wb.job is None)
                wait(lambda: any(t["url"].startswith("chrome://newtab") for t in io(lambda:app.browser.tabs(ids[1]))))
                wb.tree.focus_force()
                wait(lambda:root.focus_get()==wb.tree)
                wb.tree.event_generate("<KeyPress>",keycode=87,state=4,when="tail")
                wait(lambda:len(io(lambda:app.browser.tabs(ids[1])))==before[1] and wb.job is None)
                # A tab change inside native Chrome must survive a cold start too.
                io(lambda:app.browser.focus_tab(ids[1],tabs[1]))
                wait(lambda:wb.job is None)
                wb.update(io(wb.read))
                def ordered_urls():
                    return [(p,next(t["url"] for t in wb.people[p]["tabs"] if t["id"]==k)) for p,k in wb.order]
                sequence=ordered_urls()
                wb.close()
                wait(lambda:wb.closed,45)
                self.assertFalse(any(app.browser.status(p)["running"] for p in ids))
                app=Workspace(Path(raw))
                root=tk.Tk()
                wb=Workbench(root,app)
                root.geometry("900x630+45+60")
                wait(lambda:not wb.restoring and wb.job is None and wb.host.active==ids[1])
                self.assertEqual(ordered_urls(),sequence)
                self.assertEqual([len(io(lambda:app.browser.tabs(pid))) for pid in ids],before)
                for i,pid in enumerate(ids):
                    article=url+"/article?edition="+("one","two")[i]+"#notes"
                    target=next(t["id"] for t in wb.people[pid]["tabs"] if t["url"]==article)
                    def check_history():
                        with app.browser._channel(pid) as link:
                            link.attach(target)
                            history=link.call("Page.getNavigationHistory")
                            return [e["url"] for e in history["entries"][:history["currentIndex"]+1]]
                    self.assertEqual(io(check_history)[-2:],[url+"/page",article])
                    check=url+"/check?cold="+("one","two")[i]
                    io(lambda:app.browser.navigate(pid,target,check))
                    wait(lambda:any(t["id"]==target and t["url"]==check and t["title"]=="who="+("one","two")[i]
                                    for t in io(lambda:app.browser.tabs(pid))))
            finally:
                if not wb.closed:
                    wait(lambda: wb.job is None)
                    wb.close()
                    wait(lambda:wb.closed,45)
                pool.shutdown()
                for pid in ids:
                    app.browser.stop(pid)
