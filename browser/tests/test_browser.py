"""Opt-in live tests. Set SIELENT_TEST_CHROMIUM=1 to launch disposable headless profiles."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from sielent.browser import BrowserError, BrowserRuntime, validate_url


class BrowserInputTests(unittest.TestCase):
    def test_browser_family_remains_pinned(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            chrome = {"name": "Google Chrome", "path": "test-chrome", "version": "1"}
            edge = {"name": "Microsoft Edge", "path": "test-edge", "version": "1"}
            browser = BrowserRuntime(directory)
            with patch.object(browser, "engine", return_value=edge):
                self.assertEqual(browser._launch_args(directory, False)[0], "test-edge")
            with (patch.object(browser, "engine", return_value=chrome),
                  patch("sielent.browser._find_engine", return_value=edge) as lookup):
                self.assertEqual(browser._launch_args(directory, True)[0], "test-edge")
                lookup.assert_called_once_with("Microsoft Edge")

    def test_reject_unsafe_target(self):
        for value in ("file:///etc/passwd", "javascript:alert(1)", "--no-sandbox", "invalid"):
            with self.subTest(value=value), self.assertRaises(BrowserError):
                validate_url(value)

    def test_status_does_not_create_a_profile(self):
        with tempfile.TemporaryDirectory() as folder:
            browser = BrowserRuntime(folder)
            self.assertFalse(browser.status("valid-01")["running"])
            self.assertEqual(list(Path(folder).iterdir()), [])
            for value in ("../unsafe", "CON", "COM1", "a/b"):
                with self.assertRaises(BrowserError):
                    browser.status(value)


class _Page(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        if self.path == "/set":
            self.send_header("Set-Cookie", "sample=A; Path=/; Max-Age=3600; HttpOnly; SameSite=Lax")
        self.end_headers()
        marker = "SAMPLE A" if "sample=A" in self.headers.get("Cookie", "") else "EMPTY"
        self.wfile.write(f"<title>{marker}</title><form action='/posted'><label>Entry "
                         f"<input name='entry'></label></form>"
                         f"<h1>{marker}</h1>".encode())

    def log_message(self, *_):
        pass


class _Headless(BrowserRuntime):
    def _launch_args(self, directory, control):
        return super()._launch_args(directory, control) + ["--headless=new", "--window-size=900,600"]


@unittest.skipUnless(os.environ.get("SIELENT_TEST_CHROMIUM") == "1", "requires a local browser")
class BrowserLiveTests(unittest.TestCase):
    def wait_for(self, check):
        for _ in range(100):
            result = check()
            if result:
                return result
            time.sleep(0.08)
        self.fail("Browser page did not reach the expected state.")

    def test_session_isolation_browser_control_and_restore(self):
        with tempfile.TemporaryDirectory() as folder:
            server = ThreadingHTTPServer(("127.0.0.1", 0), _Page)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            base = f"http://127.0.0.1:{server.server_port}"
            browser = _Headless(folder)
            try:
                browser.launch("alpha", base + "/set", control=True)
                self.wait_for(lambda: any(t["url"] == base + "/set" and t["title"] == "EMPTY"
                                          for t in browser.tabs("alpha")))
                tab = browser.open_tab("alpha", base + "/read")["id"]
                self.wait_for(lambda: any(t["id"] == tab and t["title"] == "SAMPLE A"
                                          for t in browser.tabs("alpha")))
                browser.launch("beta", base + "/read", control=True)
                self.wait_for(lambda: any(t["url"] == base + "/read" and t["title"] == "EMPTY"
                                          for t in browser.tabs("beta")))
                browser.focus_tab("alpha", tab)
                tree = browser.snapshot("alpha", tab)
                self.assertTrue(any(n["name"] == "SAMPLE A" for n in tree))
                entry = next(n for n in tree if n["role"] == "textbox")
                pic = Path(folder) / "test.png"
                browser.screenshot("alpha", tab, pic)
                self.assertEqual(pic.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
                browser.click("alpha", tab, 90, 16)
                browser.click_node("alpha", tab, entry["backend_id"])
                browser.type_text("alpha", tab, "local test")
                browser.press_key("alpha", tab, "Enter")
                self.wait_for(lambda: any(t["id"] == tab and "entry=local+test" in t["url"]
                                          for t in browser.tabs("alpha")))
                browser.scroll("alpha", tab, 20, 20, 0, 100)
                browser.navigate("alpha", tab, base + "/updated")
                self.wait_for(lambda: any(t["id"] == tab and t["url"] == base + "/updated"
                                          for t in browser.tabs("alpha")))
                temp = browser.open_tab("alpha", "about:blank")["id"]
                browser.close_tab("alpha", temp)
                self.wait_for(lambda: all(t["id"] != temp for t in browser.tabs("alpha")))
                self.assertFalse(browser.stop("alpha")["running"])
                self.assertTrue(browser.status("beta")["running"])
                browser.launch("alpha", base + "/extra", control=True)
                self.wait_for(lambda: any(t["url"] == base + "/updated"
                                          for t in browser.tabs("alpha")))
                self.wait_for(lambda: any(t["url"] == base + "/extra"
                                          for t in browser.tabs("alpha")))
                # Fetch again after relaunch so a cached title cannot mask lost cookies.
                tab = browser.open_tab("alpha", base + "/fresh")["id"]
                self.wait_for(lambda: any(t["id"] == tab and t["title"] == "SAMPLE A"
                                          for t in browser.tabs("alpha")))
            finally:
                try:
                    for persona_id in ("alpha", "beta"):
                        if browser.status(persona_id)["running"]:
                            browser.stop(persona_id)
                finally:
                    server.shutdown()
                    server.server_close()
                    worker.join()


if __name__ == "__main__":
    unittest.main()
