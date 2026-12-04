"""Loopback-only desktop service. The bearer is local to an OS user and data directory."""
from __future__ import annotations

import hmac
import json
import os
import secrets
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import psutil

from .browser import BrowserError
from .store import Invalid


STATIC = Path(__file__).resolve().parent / "static"
MIME = {".html":"text/html; charset=utf-8", ".css":"text/css; charset=utf-8",
        ".js":"text/javascript; charset=utf-8", ".woff2":"font/woff2", ".ico":"image/x-icon",
        ".svg":"image/svg+xml", ".png":"image/png", ".txt":"text/plain; charset=utf-8"}


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False
    request_queue_size = 32


class Handler(BaseHTTPRequestHandler):
    server_version = "Sielent"

    def setup(self):
        super().setup()
        self.connection.settimeout(12)

    def log_message(self, *_):
        pass

    def respond(self, status, body, mime="application/json; charset=utf-8"):
        if not isinstance(body, bytes):
            body = json.dumps(body,ensure_ascii=False,allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type",mime)
        self.send_header("Content-Length",str(len(body)))
        self.send_header("Cache-Control","no-store")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("X-Frame-Options","DENY")
        self.send_header("Content-Security-Policy","default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "img-src 'self' data:; connect-src 'self'; font-src 'self'; frame-ancestors 'none'; "
                         "base-uri 'none'; form-action 'none'")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (ConnectionError,TimeoutError):
            pass

    def allowed(self):
        endpoint = self.server.endpoint
        if self.headers.get("Host") != endpoint.removeprefix("http://") or self.headers.get("Origin",endpoint) != endpoint:
            self.respond(403,{"error":"Unexpected host or origin"})
            return False
        return True

    def auth(self):
        value = self.headers.get("Authorization","")
        if not hmac.compare_digest(value.encode(),"Bearer ".encode()+self.server.token.encode()):
            self.respond(401,{"error":"Open the dashboard through the SIELENT launcher to establish a session"})
            return False
        return True

    def do_GET(self):
        if not self.allowed():
            return
        route = urlsplit(self.path).path
        if route.startswith("/api/"):
            if not self.auth():
                return
            if route == "/api/state":
                try:
                    self.respond(200,self.server.app.state())
                except Exception as exc:
                    self.respond(500,{"error":str(exc)})
            else:
                self.respond(404,{"error":"Unknown route"})
            return
        name = "index.html" if route == "/" else route.removeprefix("/")
        if not name or any(c in name for c in "/\\:%") or name.startswith("."):
            self.respond(404,{"error":"File not found"})
            return
        path = STATIC / name
        if path.suffix not in MIME or not path.is_file():
            self.respond(404,{"error":"File not found"})
            return
        self.respond(200,path.read_bytes(),MIME[path.suffix])

    def do_POST(self):
        if not self.allowed() or not self.auth():
            return
        if self.path != "/api/action":
            self.respond(404,{"error":"Unknown route"})
            return
        if self.headers.get_content_type() != "application/json":
            self.respond(415,{"error":"Send application/json"})
            return
        try:
            size = int(self.headers.get("Content-Length","0"))
            if not 0 < size <= 2_000_000:
                raise Invalid("Invalid request size")
            data = json.loads(self.rfile.read(size))
            self.respond(200,{"ok":True,"result":self.server.app.act(data)})
        except (ValueError,TypeError,KeyError,BrowserError) as exc:
            self.respond(400,{"error":str(exc)})
        except Exception as exc:
            self.respond(500,{"error":str(exc)})


@contextmanager
def startup_lock(root):
    from .browser import _profile_lock
    with _profile_lock(root/"desktop-start.lock"):
        yield


def current(root):
    try:
        desc = json.loads((root/"desktop.json").read_text(encoding="utf-8"))
        proc = psutil.Process(desc["pid"])
        if abs(proc.create_time()-desc["process_start"]) < 0.05:
            return desc
    except (OSError, ValueError, KeyError, psutil.Error):
        pass
    return None


def open_dashboard(app, desc):
    engine = app.browser.engine()
    return subprocess.Popen([engine["path"],f"--user-data-dir={app.root/'dashboard-profile'}",
                             "--no-first-run","--no-default-browser-check","--disable-background-mode",
                             "--class=SielentBrowser","--window-size=1340,890",
                             "--app="+desc["url"]+"/#"+desc["token"]],
                            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)


def serve(app, desktop):
    desc_file = app.root/"desktop.json"
    with startup_lock(app.root):
        desc = current(app.root)
        if desc:
            if desktop:
                open_dashboard(app,desc)
            elif sys.stdout:
                print(desc["url"],flush=True)
            return
        # Reuse the origin so Chrome keeps the operator's language preference.
        port_file = app.root/"desktop-port"
        try:
            port = int(port_file.read_text(encoding="ascii"))
            if not 1024 <= port <= 65535:
                raise ValueError
            httpd = Server(("127.0.0.1",port),Handler)
        except (ValueError,OSError):
            httpd = Server(("127.0.0.1",0),Handler)
        port_file.write_text(str(httpd.server_port),encoding="ascii")
        httpd.endpoint = "http://127.0.0.1:"+str(httpd.server_port)
        httpd.app, httpd.token = app, secrets.token_urlsafe(32)
        proc = psutil.Process()
        desc = {"url":httpd.endpoint,"token":httpd.token,"pid":proc.pid,"process_start":proc.create_time()}
        temp = desc_file.with_suffix(".new")
        fd = os.open(temp, os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
        with os.fdopen(fd,"w",encoding="utf-8") as f:
            json.dump(desc,f)
        os.replace(temp,desc_file)
    try:
        if desktop:
            gui = open_dashboard(app,desc)
            def watch():
                gui.wait()
                # Chrome can hand off to an existing profile after a manager restart.
                # Follow only the dashboard profile, never any persona window.
                from .browser import _scan_browser
                while _scan_browser(app.root/"dashboard-profile") is not None:
                    time.sleep(2)
                httpd.shutdown()
            threading.Thread(target=watch,daemon=True).start()
        else:
            print(httpd.endpoint,flush=True)
        httpd.serve_forever(poll_interval=.4)
    finally:
        httpd.server_close()
        if current(app.root) == desc:
            desc_file.unlink(missing_ok=True)
