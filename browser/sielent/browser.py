"""Local browser lifecycle and per-persona Chrome DevTools controls."""
from __future__ import annotations

import base64
from contextlib import contextmanager
import ctypes
import http.client
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from urllib.parse import urlsplit
from uuid import uuid4

import psutil
import websocket


class BrowserError(RuntimeError):
    pass


def validate_url(value: str) -> str:
    if value == "about:blank":
        return value
    try:
        parts = urlsplit(value)
        if (parts.scheme in {"http", "https"} and parts.hostname
                and not any(ord(char) < 32 for char in value)
                and not value.startswith("-")):
            return value
    except (TypeError, ValueError):
        pass
    raise BrowserError("Enter an http:// or https:// URL, or about:blank.")


def _version(path):
    if sys.platform == "win32":
        from ctypes import wintypes
        lib = ctypes.WinDLL("version", use_last_error=True)
        size = lib.GetFileVersionInfoSizeW(str(path), None)
        if size:
            data = ctypes.create_string_buffer(size)
            block = ctypes.POINTER(wintypes.DWORD)()
            length = wintypes.UINT()
            if (lib.GetFileVersionInfoW(str(path), 0, size, data)
                    and lib.VerQueryValueW(data, "\\", ctypes.byref(block), ctypes.byref(length))
                    and length.value >= 16 and block[0] == 0xFEEF04BD):
                return ".".join(map(str, (block[2] >> 16, block[2] & 65535,
                                          block[3] >> 16, block[3] & 65535)))
    else:
        try:
            result = subprocess.run([str(path), "--version"], capture_output=True,
                                    text=True, timeout=4, check=False)
            match = re.search(r"\d+(?:\.\d+){2,3}", result.stdout)
            if match:
                return match.group()
        except (OSError, subprocess.TimeoutExpired):
            pass
    return ""


def _find_engine(preferred=None):
    paths = []
    if sys.platform == "win32":
        for name, subpath in [("Google Chrome", "Google/Chrome/Application/chrome.exe"),
                              ("Microsoft Edge", "Microsoft/Edge/Application/msedge.exe")]:
            for key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
                if os.environ.get(key):
                    paths.append((name, Path(os.environ[key]) / subpath))
    elif sys.platform == "darwin":
        paths = [(name, Path("/Applications") / f"{name}.app/Contents/MacOS/{name}")
                 for name in ("Google Chrome", "Microsoft Edge", "Chromium")]
    else:
        for name, program in [("Google Chrome", "google-chrome-stable"),
                              ("Google Chrome", "google-chrome"),
                              ("Microsoft Edge", "microsoft-edge-stable"),
                              ("Chromium", "chromium"), ("Chromium", "chromium-browser")]:
            executable = shutil.which(program)
            if executable:
                paths.append((name, Path(executable)))
    for name, path in paths:
        if (preferred is None or name == preferred) and path.is_file():
            return {"name": name, "path": str(path), "version": _version(path)}
    if preferred:
        raise BrowserError(f"This persona was created with {preferred}. Install that browser to reopen it.")
    raise BrowserError("Install Google Chrome or Microsoft Edge stable, then reopen SIELENT.")


@contextmanager
def _profile_lock(path):
    """Serialize commands across unrelated dashboard and CLI processes."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with path.open("a+b") as handle:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            until = time.monotonic() + 20
            while True:
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if time.monotonic() >= until:
                        raise BrowserError("Another command is updating this browser.") from exc
                    time.sleep(0.08)
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _owned_browser(process, directory):
    # Match Chrome's main process, never a renderer child or another user's Chrome.
    args = process.cmdline()
    prefix = "--user-data-dir="
    return (not any(arg.startswith("--type=") for arg in args)
            and any(arg.startswith(prefix)
                    and os.path.normcase(os.path.abspath(arg[len(prefix):]))
                    == os.path.normcase(str(directory)) for arg in args))


def _scan_browser(directory):
    for proc in psutil.process_iter(["name"]):
        if (proc.info["name"] or "").lower() not in {
                "chrome", "chrome.exe", "chromium", "msedge", "msedge.exe",
                "google chrome", "microsoft edge"}:
            continue
        try:
            if _owned_browser(proc, directory):
                return proc
        except (psutil.Error, OSError):
            continue
    return None


def _windows(pid):
    """Return native bindings so agents can distinguish identical window titles."""
    if sys.platform != "win32":
        return []
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    windows = []
    @callback_type
    def embedded(hwnd, _):
        process = wintypes.DWORD()
        handle = wintypes.HWND(hwnd)
        user32.GetWindowThreadProcessId(handle,ctypes.byref(process))
        if process.value == pid and user32.GetPropW(handle,"Sielent.Workspace.ChromeFrame") == pid:
            title = ctypes.create_unicode_buffer(user32.GetWindowTextLengthW(handle)+1)
            user32.GetWindowTextW(handle,title,len(title))
            windows.append({"id":hwnd,"pid":pid,"title":title.value,"hosted":True})
        return True

    @callback_type
    def collect(hwnd, _):
        owner = wintypes.DWORD()
        hwnd = wintypes.HWND(hwnd)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value != pid:
            cls = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(hwnd,cls,len(cls))
            if cls.value=="TkTopLevel":
                user32.EnumChildWindows(hwnd,embedded,0)
        hosted = owner.value == pid and user32.GetPropW(hwnd,"Sielent.Workspace.ChromeFrame") == pid
        if owner.value == pid and (hosted or user32.IsWindowVisible(hwnd)):
            cls = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cls, len(cls))
            if cls.value.startswith("Chrome_WidgetWin_"):
                title = ctypes.create_unicode_buffer(user32.GetWindowTextLengthW(hwnd) + 1)
                user32.GetWindowTextW(hwnd, title, len(title))
                windows.append({"id": hwnd.value, "pid": pid, "title": title.value,
                                "hosted": hosted})
        return True

    user32.EnumWindows(collect, 0)
    return windows


def _window_action(pid, action):
    """Act only on visible browser frame windows of the verified process."""
    windows = _windows(pid)
    if not windows:
        return False
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    if action == "close":
        for window in windows:
            user32.PostMessageW(wintypes.HWND(window["id"]), 0x0010, 0, 0)  # WM_CLOSE
    else:
        hwnd = wintypes.HWND(windows[0]["id"])
        if user32.IsIconic(hwnd):
            user32.ShowWindowAsync(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
    return bool(windows)


class BrowserRuntime:
    def __init__(self, data_dir):
        self.root = Path(data_dir).resolve()
        self._engine_info = None
        self._children = {}

    def engine(self):
        if self._engine_info is None:
            self._engine_info = _find_engine()
        return self._engine_info.copy()

    def _paths(self, persona_id):
        if (not isinstance(persona_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", persona_id)
                or persona_id.upper() in {"CON", "AUX", "NUL", "PRN"}
                or re.fullmatch(r"(?:LPT|COM)[1-9]", persona_id.upper())):
            raise BrowserError("Invalid persona ID.")
        return (self.root / "profiles" / persona_id,
                self.root / "runtime" / f"{persona_id}.json")

    @staticmethod
    def _save(path, record):
        temp = path.with_name(f"{path.name}.{uuid4().hex}.tmp")
        try:
            temp.write_text(json.dumps(record), encoding="utf-8")
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)

    def _process(self, directory, meta, *, recover=False):
        try:
            record = json.loads(meta.read_text(encoding="utf-8"))
            proc = psutil.Process(record["pid"])
            if (abs(proc.create_time() - record["started"]) < 0.01
                    and proc.status() != psutil.STATUS_ZOMBIE and _owned_browser(proc, directory)):
                return proc, bool(record["control"])
        except (OSError, ValueError, KeyError, TypeError, psutil.Error):
            pass
        if recover and directory.exists():
            proc = _scan_browser(directory)
            if proc:
                control = "--remote-debugging-port=0" in proc.cmdline()
                self._save(meta, {"pid": proc.pid, "started": proc.create_time(), "control": control})
                return proc, control
        return None, False

    def status(self, persona_id):
        directory, meta = self._paths(persona_id)
        proc, control = self._process(directory, meta)
        for pid, child in self._children.copy().items():
            if child.poll() is not None:
                self._children.pop(pid, None)
        return {"running": proc is not None, "control": control, "pid": proc.pid if proc else None}

    def windows(self, persona_id):
        directory, meta = self._paths(persona_id)
        proc, _ = self._process(directory, meta)
        return _windows(proc.pid) if proc else []

    def _launch_args(self, directory, control):
        # A Chrome and an Edge profile can use different storage/encryption
        # formats. A newly installed browser must not silently take one over.
        marker = directory / "SielentEngine"
        info = self.engine()
        if marker.exists():
            name = marker.read_text(encoding="utf-8").strip()
            if name != info["name"]:
                info = _find_engine(name)
        else:
            marker.write_text(info["name"], encoding="utf-8")
        args = [info["path"], f"--user-data-dir={directory}", "--no-first-run",
                "--no-default-browser-check", "--disable-background-mode", "--restore-last-session"]
        if control:
            args.extend(["--remote-debugging-address=127.0.0.1", "--remote-debugging-port=0"])
        return args

    def _spawn(self, args):
        options = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                   "stderr": subprocess.DEVNULL, "close_fds": True}
        if os.name == "nt":
            options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
        else:
            options["start_new_session"] = True
        try:
            proc = subprocess.Popen(args, **options)
            self._children[proc.pid] = proc
            return proc
        except OSError as exc:
            raise BrowserError(f"Could not start the browser: {exc}") from exc

    def launch(self, persona_id, url=None, control=False):
        if url is not None:
            validate_url(url)
        directory, meta = self._paths(persona_id)
        with _profile_lock(meta.with_suffix(".lock")):
            proc, active_control = self._process(directory, meta, recover=True)
            if proc:
                if control != active_control:
                    mode = "agent control" if control else "standard browsing"
                    raise BrowserError(f"Close this persona's browser, then reopen it for {mode}.")
                if url and active_control:
                    self.open_tab(persona_id, url)
                elif url:
                    self._spawn([proc.exe(), f"--user-data-dir={directory}", url])
                elif not _window_action(proc.pid, "focus") and active_control:
                    tabs = self.tabs(persona_id)
                    if tabs:
                        self.focus_tab(persona_id, tabs[0]["id"])
                return self.status(persona_id)
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            if directory.is_symlink() or directory.resolve() != directory:
                raise BrowserError("The persona data directory points outside its assigned location.")
            # After a crash Chrome can leave yesterday's port and target UUID on disk.
            (directory / "DevToolsActivePort").unlink(missing_ok=True)
            args = self._launch_args(directory, control)
            if url:
                args.append(url)
            child = self._spawn(args)
            deadline = time.monotonic() + 15
            proc = None
            while time.monotonic() < deadline:
                try:
                    if child.poll() is None:
                        candidate = psutil.Process(child.pid)
                        if _owned_browser(candidate, directory):
                            proc = candidate
                    else:
                        proc = _scan_browser(directory)
                        if not proc:
                            raise BrowserError(f"Browser exited during startup (code {child.returncode}).")
                    if proc and (not control or self._endpoint(directory, required=False)):
                        break
                except (psutil.Error, OSError):
                    pass
                time.sleep(0.08)
            if proc:
                self._save(meta, {"pid": proc.pid, "started": proc.create_time(), "control": bool(control)})
            if not proc or (control and not self._endpoint(directory, required=False)):
                raise BrowserError("Browser did not finish starting. Check its window and browser policies.")
            return self.status(persona_id)

    @staticmethod
    def _endpoint(directory, required=True):
        try:
            port, target = (directory / "DevToolsActivePort").read_text(encoding="ascii").splitlines()[:2]
            if not re.fullmatch(r"/devtools/browser/[a-fA-F0-9-]{36}", target):
                raise ValueError("Invalid endpoint")
            port = int(port)
            if not 1 <= port <= 65535:
                raise ValueError("Invalid port")
            # This direct HTTP connection bypasses all proxy settings. Only accept
            # an active browser advertising the exact GUID recorded for this profile.
            addr = f"127.0.0.1:{port}"
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
            try:
                conn.request("GET", "/json/version")
                version = json.loads(conn.getresponse().read(32768))
            finally:
                conn.close()
            uri = f"ws://{addr}{target}"
            if version.get("webSocketDebuggerUrl") == uri:
                return uri
        except (OSError, ValueError, http.client.HTTPException):
            pass
        if required:
            raise BrowserError("The browser control endpoint is unavailable. Reopen the persona with agent control.")
        return None

    @contextmanager
    def _channel(self, persona_id):
        directory, meta = self._paths(persona_id)
        proc, control = self._process(directory, meta)
        if not proc or not control:
            raise BrowserError("Open this persona with agent control first.")
        uri = self._endpoint(directory)
        try:
            sock = websocket.create_connection(uri, timeout=6, suppress_origin=True,
                                               http_no_proxy=["127.0.0.1", "localhost"])
            try:
                yield _Channel(sock)
            finally:
                sock.close(timeout=0.2)
        except (OSError, websocket.WebSocketException) as exc:
            raise BrowserError(f"Browser connection ended: {exc}") from exc

    @staticmethod
    def _tab(info):
        return {"id": info["targetId"], "url": info.get("url", ""), "title": info.get("title", "")}

    def tabs(self, persona_id):
        with self._channel(persona_id) as link:
            infos = link.call("Target.getTargets")["targetInfos"]
        return [self._tab(info) for info in infos if info["type"] == "page"
                and not info.get("subtype") and not info.get("url", "").startswith("devtools:")]

    def open_tab(self, persona_id, url):
        return self._open_target(persona_id,validate_url(url))

    def visible_tab(self,persona_id,tabs,preferred=None):
        """Ask Chromium which target is visible, including native Ctrl+Tab changes."""
        if len(tabs)==1:
            return tabs[0]["id"]
        for tab in sorted(tabs,key=lambda t:t["id"]!=preferred):
            try:
                with self._channel(persona_id) as link:
                    link.attach(tab["id"])
                    frame=link.call("Page.getFrameTree")["frameTree"]["frame"]["id"]
                    world=link.call("Page.createIsolatedWorld",{"frameId":frame,"worldName":"SielentWorkspace"})
                    response=link.call("Runtime.evaluate",{"expression":"document.visibilityState",
                                       "contextId":world["executionContextId"],"returnByValue":True})
                    if response["result"].get("value")=="visible":
                        return tab["id"]
            except BrowserError:
                continue  # Tab may close or navigate during inspection.
        return None

    def open_new_tab(self, persona_id):
        directory,_=self._paths(persona_id)
        edge=(directory/"SielentEngine").read_text(encoding="utf-8").strip()=="Microsoft Edge"
        return self._open_target(persona_id,"edge://newtab/" if edge else "chrome://newtab/")

    def _open_target(self, persona_id, url):
        with self._channel(persona_id) as link:
            target = link.call("Target.createTarget", {"url": url})["targetId"]
            return self._tab(link.call("Target.getTargetInfo", {"targetId": target})["targetInfo"])

    def focus_tab(self, persona_id, tab_id):
        with self._channel(persona_id) as link:
            # A persona can have several top-level windows. Restore the one
            # containing this target before activating its tab.
            try:
                window = link.call("Browser.getWindowForTarget", {"targetId": tab_id})
                if window["bounds"].get("windowState") == "minimized":
                    link.call("Browser.setWindowBounds", {"windowId": window["windowId"],
                                                          "bounds": {"windowState": "normal"}})
            except BrowserError:
                pass  # Some headless or embedded targets have no window.
            link.call("Target.activateTarget", {"targetId": tab_id})
        return {"id": tab_id}

    def close_tab(self, persona_id, tab_id):
        with self._channel(persona_id) as link:
            link.call("Target.closeTarget", {"targetId": tab_id})
        return {"id": tab_id}

    def navigate(self, persona_id, tab_id, url):
        url = validate_url(url)
        with self._channel(persona_id) as link:
            link.attach(tab_id)
            result = link.call("Page.navigate", {"url": url})
            if result.get("errorText"):
                raise BrowserError(result["errorText"])
        return {"id": tab_id, "url": url}

    def snapshot(self, persona_id, tab_id):
        with self._channel(persona_id) as link:
            link.attach(tab_id)
            tree = link.call("Accessibility.getFullAXTree")["nodes"]
        result = []
        for node in tree:
            if node.get("ignored"):
                continue
            result.append({"id": node["nodeId"], "role": node.get("role", {}).get("value", ""),
                           "name": node.get("name", {}).get("value", ""),
                           "backend_id": node.get("backendDOMNodeId"),
                           "children": node.get("childIds", [])})
        return result

    def screenshot(self, persona_id, tab_id, path):
        with self._channel(persona_id) as link:
            link.attach(tab_id)
            encoded = link.call("Page.captureScreenshot", {"format": "png", "fromSurface": True})["data"]
        dest = Path(path).expanduser().resolve()
        dest.write_bytes(base64.b64decode(encoded, validate=True))
        return {"id": tab_id, "path": str(dest)}

    def click(self, persona_id, tab_id, x, y):
        try:
            x, y = float(x), float(y)
            if min(x, y) < 0 or not all(map(math.isfinite, (x, y))):
                raise ValueError
        except (TypeError, ValueError) as exc:
            raise BrowserError("Click coordinates must be finite positive numbers or zero.") from exc
        with self._channel(persona_id) as link:
            link.attach(tab_id)
            self._click_at(link, x, y)
        return {"id": tab_id}

    @staticmethod
    def _click_at(link, x, y):
        for event in ("mousePressed", "mouseReleased"):
            link.call("Input.dispatchMouseEvent", {"type": event, "button": "left",
                                                   "clickCount": 1, "x": x, "y": y})

    def click_node(self, persona_id, tab_id, backend_id):
        with self._channel(persona_id) as link:
            link.attach(tab_id)
            target = {"backendNodeId": int(backend_id)}
            link.call("DOM.scrollIntoViewIfNeeded", target)
            quads = link.call("DOM.getContentQuads", target)["quads"]
            if not quads:
                raise BrowserError("The element has no clickable region. Refresh the snapshot.")
            quad = quads[0]
            self._click_at(link, sum(quad[::2]) / 4, sum(quad[1::2]) / 4)
        return {"id": tab_id}

    def scroll(self, persona_id, tab_id, x, y, dx, dy):
        coords = {"x": float(x), "y": float(y), "deltaX": float(dx), "deltaY": float(dy)}
        if not all(map(math.isfinite, coords.values())) or min(coords["x"], coords["y"]) < 0:
            raise BrowserError("Use finite scroll distances and nonnegative viewport coordinates.")
        with self._channel(persona_id) as link:
            link.attach(tab_id)
            link.call("Input.dispatchMouseEvent", {"type": "mouseWheel", **coords})
        return {"id": tab_id}

    def press_key(self, persona_id, tab_id, key):
        named = {"Enter": 13, "Tab": 9, "Escape": 27, "Backspace": 8, "Delete": 46,
                 "ArrowLeft": 37, "ArrowUp": 38, "ArrowRight": 39, "ArrowDown": 40,
                 "Home": 36, "End": 35, "PageUp": 33, "PageDown": 34, "Space": 32}
        modifier_bits = {"Alt": 1, "Ctrl": 2, "Control": 2, "Meta": 4, "Shift": 8}
        *mods, key = key.split("+")
        bits = 0
        for mod in mods:
            if mod not in modifier_bits:
                raise BrowserError(f"Unsupported key modifier: {mod}")
            bits |= modifier_bits[mod]
        if key in named:
            code, vk = key, named[key]
        elif len(key) == 1 and key.isascii() and key.isalnum():
            code = "Key" + key.upper() if key.isalpha() else "Digit" + key
            vk = ord(key.upper())
        else:
            raise BrowserError(f"Unsupported key: {key}")
        params = {"key": " " if key == "Space" else key, "code": code, "modifiers": bits,
                  "windowsVirtualKeyCode": vk}
        with self._channel(persona_id) as link:
            link.attach(tab_id)
            if not bits and (key in {"Space", "Enter"} or len(key) == 1):
                char = {"Space": " ", "Enter": "\r"}.get(key, key)
                link.call("Input.dispatchKeyEvent", {"type": "keyDown", "text": char, **params})
            else:
                link.call("Input.dispatchKeyEvent", {"type": "rawKeyDown", **params})
            link.call("Input.dispatchKeyEvent", {"type": "keyUp", **params})
        return {"id": tab_id}

    def type_text(self, persona_id, tab_id, text):
        with self._channel(persona_id) as link:
            link.attach(tab_id)
            link.call("Input.insertText", {"text": text})
        return {"id": tab_id}

    def stop(self, persona_id, *, expected_pid=None):
        directory, meta = self._paths(persona_id)
        with _profile_lock(meta.with_suffix(".lock")):
            proc, control = self._process(directory, meta, recover=True)
            if not proc:
                return self.status(persona_id)
            if expected_pid is not None and proc.pid != expected_pid:
                raise BrowserError("The browser session changed. Select the persona again.")
            if control:
                with self._channel(persona_id) as link:
                    try:
                        link.call("Browser.close")
                    except websocket.WebSocketConnectionClosedException:
                        pass  # Some builds close the socket before sending the reply.
            elif os.name == "nt":
                if not _window_action(proc.pid, "close"):
                    raise BrowserError("Close this persona from the browser's Exit menu.")
            else:
                proc.terminate()  # Chromium handles SIGTERM via its orderly shutdown path.
            try:
                # Several busy profiles can flush their session databases at once.
                # Allow an orderly exit before reporting an outstanding window.
                proc.wait(timeout=30)
            except psutil.TimeoutExpired as exc:
                raise BrowserError("Browser is still open. Check its windows for a close confirmation.") from exc
            return self.status(persona_id)


class _Channel:
    def __init__(self, sock):
        self.sock = sock
        self.sequence = 0
        self.session = None

    def attach(self, tab_id):
        self.session = self.call("Target.attachToTarget", {"targetId": tab_id, "flatten": True})["sessionId"]

    def call(self, method, params=None):
        self.sequence += 1
        msg = {"id": self.sequence, "method": method, "params": params or {}}
        if self.session:
            msg["sessionId"] = self.session
        self.sock.send(json.dumps(msg))
        until = time.monotonic() + 8
        while time.monotonic() < until:
            payload = self.sock.recv()
            if not payload:
                raise websocket.WebSocketConnectionClosedException("Browser closed the connection")
            response = json.loads(payload)
            if response.get("id") == self.sequence:
                if "error" in response:
                    raise BrowserError(response["error"].get("message", "Browser command failed."))
                return response.get("result", {})
        raise BrowserError(f"Browser timed out during {method}.")
