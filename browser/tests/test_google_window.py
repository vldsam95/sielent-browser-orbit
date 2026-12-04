import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path

import psutil

from sielent.browser import BrowserError
from sielent.core import Workspace
from sielent.google_window import open_interactive


@unittest.skipUnless(sys.platform=="win32" and os.environ.get("SIELENT_TEST_WINDOW")=="1",
                     "requires a Windows desktop and installed Chrome")
class InteractiveWindowTests(unittest.TestCase):
    def test_handoff_preserves_account_and_disables_agent_connection(self):
        visited=threading.Event()
        class Page(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type","text/html")
                if self.path=="/setup":
                    self.send_header("Set-Cookie","test_account=one; Path=/; Max-Age=3600; HttpOnly")
                elif self.path=="/manual" and "test_account=one" in self.headers.get("Cookie",""):
                    visited.set()
                self.end_headers()
                self.wfile.write(b"<title>Persona handoff test</title>")
            def log_message(self,*args):
                pass
        site=ThreadingHTTPServer(("127.0.0.1",0),Page)
        threading.Thread(target=site.serve_forever,daemon=True).start()
        self.addCleanup(site.server_close)
        self.addCleanup(site.shutdown)
        base=f"http://127.0.0.1:{site.server_port}"
        with tempfile.TemporaryDirectory() as folder:
            app=Workspace(Path(folder))
            pid=app.act({"action":"persona.create","name":"Manual test"})["id"]
            try:
                managed=app.browser.launch(pid,base+"/setup",control=True)
                deadline=time.monotonic()+12
                while time.monotonic()<deadline and not any(t["title"]=="Persona handoff test" for t in app.browser.tabs(pid)):
                    time.sleep(.1)
                with self.assertRaises(BrowserError):
                    open_interactive(app,pid,base+"/manual")
                self.assertEqual(app.browser.status(pid)["pid"],managed["pid"])
                plain=open_interactive(app,pid,base+"/manual",managed["pid"])
                self.assertTrue(visited.wait(12))
                self.assertFalse(plain["control"])
                self.assertNotEqual(plain["pid"],managed["pid"])
                args=psutil.Process(plain["pid"]).cmdline()
                self.assertFalse(any(a.startswith("--remote-debugging") for a in args))
                self.assertIn("--user-data-dir="+str(Path(folder)/"profiles"/pid),args)
                self.assertFalse((Path(folder)/"profiles"/pid/"DevToolsActivePort").exists())
                windows=app.browser.windows(pid)
                self.assertTrue(windows)
                self.assertTrue(all(not w.get("hosted") for w in windows))
                self.assertEqual(open_interactive(app,pid,base+"/again")["pid"],plain["pid"])
            finally:
                app.browser.stop(pid)
