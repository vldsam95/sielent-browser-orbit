"""Cold-start compatibility for the Windows human browsing workspace."""
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import psutil


@unittest.skipUnless(sys.platform=="win32" and os.environ.get("SIELENT_TEST_WINDOW")=="1",
                     "requires a Windows desktop and installed Chrome")
class ManualWorkspaceTests(unittest.TestCase):
    def test_migrate_restore_switch_and_edit_native_tabs(self):
        import tkinter as tk
        from sielent.core import Workspace
        from sielent.workbench import Workbench
        from sielent.windowhost import get_owner

        class Page(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type","text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(f"<title>Workspace fixture {self.path}</title><input>".encode())
            def log_message(self,*args):
                pass
        site=ThreadingHTTPServer(("127.0.0.1",0),Page)
        threading.Thread(target=site.serve_forever,daemon=True).start()
        self.addCleanup(site.server_close)
        self.addCleanup(site.shutdown)
        base=f"http://127.0.0.1:{site.server_port}"
        with tempfile.TemporaryDirectory() as folder:
            app=Workspace(folder)
            people=[app.act({"action":"persona.create","name":n})["id"] for n in ("one","two")]
            a,b=people
            root=None
            wb=None
            def wait(predicate,timeout=35):
                until=time.monotonic()+timeout
                while time.monotonic()<until:
                    root.update()
                    if predicate():
                        return
                    time.sleep(.045)
                self.fail("Native workspace did not settle: "+wb.text.get())
            def begin():
                nonlocal root,wb
                root=tk.Tk()
                wb=Workbench(root,app)
                root.geometry("820x560+2900+30")
            def stop():
                wb.close()
                wait(lambda:wb.closed,60)
            def tabs(pid):
                return wb.people.get(pid,{}).get("tabs",[])
            def settled(pid):
                return wb.host.active==pid and not wb.restoring and wb.job is None
            try:
                # Seed native Chrome's own session without creating extra tabs at restore.
                for i,pid in enumerate(people):
                    for suffix in ("/home","/work"):
                        end=time.monotonic()+12
                        app.browser.launch(pid,base+f"/{i}"+suffix,control=False)
                        while time.monotonic()<end and not any(suffix in w["title"] for w in app.browser.windows(pid)):
                            time.sleep(.08)
                    app.browser.stop(pid)
                # Version 1.2 marked every restored persona controlled, even for human use.
                app.browser._save(Path(folder)/"workbench-layout.json",{
                    "version":1,"active":b,"windows":[{"id":p,"control":True} for p in people],"tabs":[]})
                begin()
                wait(lambda:settled(b) and all(len(tabs(pid))==2 for pid in people))
                for pid in people:
                    st=app.browser.status(pid)
                    self.assertFalse(st["control"])
                    self.assertFalse(any(arg.startswith("--remote-debugging") for arg in psutil.Process(st["pid"]).cmdline()))
                    self.assertEqual(get_owner(wb.host.frames[pid].hwnd,4),wb.host.wrapper())
                tab=next(t for t in tabs(a) if "/home" in t["title"])
                wb.choose(a,tab["id"])
                wait(lambda:settled(a) and wb.remember.get(a)==tab["id"])
                original={t["id"] for t in tabs(a)}
                wb.add_tab()
                wb.add_tab()
                wait(lambda:settled(a) and len(tabs(a))==4)
                added={t["id"] for t in tabs(a)}-original
                self.assertEqual(len(added),2)
                self.assertTrue(added.isdisjoint(t["id"] for t in tabs(b)))
                for opened in added:
                    wb.close_tab(a,opened)
                wait(lambda:settled(a) and len(tabs(a))==2)
                self.assertEqual(len(tabs(b)),2)
                stop()
                self.assertTrue(all(not app.browser.status(pid)["running"] for pid in people))
                begin()
                wait(lambda:settled(a) and all(len(tabs(pid))==2 for pid in people))
                for i,pid in enumerate(people):
                    self.assertTrue(all(any(f"/{i}"+s in t["title"] for t in tabs(pid)) for s in ("/home","/work")))
            finally:
                if wb and not wb.closed:
                    stop()
                for pid in people:
                    app.browser.stop(pid)
