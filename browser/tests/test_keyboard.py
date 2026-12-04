"""Headed keyboard regression. Owns only a temporary Tk host and a disposable Chrome."""
import ctypes
from ctypes import wintypes as w
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote, urlsplit


class _Keyboard(ctypes.Structure):
    _fields_ = [("vk", w.WORD), ("scan", w.WORD), ("flags", w.DWORD),
                ("time", w.DWORD), ("extra", ctypes.c_size_t)]


class _Mouse(ctypes.Structure):
    _fields_ = [("x", w.LONG), ("y", w.LONG), ("data", w.DWORD),
                ("flags", w.DWORD), ("time", w.DWORD), ("extra", ctypes.c_size_t)]


class _Payload(ctypes.Union):
    _fields_ = [("keyboard", _Keyboard), ("mouse", _Mouse)]


class _Input(ctypes.Structure):
    _fields_ = [("kind", w.DWORD), ("payload", _Payload)]


class _GuiInfo(ctypes.Structure):
    _fields_ = [("size", w.DWORD), ("flags", w.DWORD), ("active", w.HWND), ("focus", w.HWND),
                ("capture", w.HWND), ("menu", w.HWND), ("move", w.HWND), ("caret", w.HWND),
                ("caret_rect", w.RECT)]


def _key(vk=0, char=0, up=False):
    flags = (4 if char else 0) | (2 if up else 0)
    scan = char or ctypes.windll.user32.MapVirtualKeyW(vk, 0)
    return _Input(1, _Payload(keyboard=_Keyboard(vk, scan, flags, 0, 0)))


def _text(value):
    return [_key(char=ord(c), up=up) for c in value for up in (False, True)]


@unittest.skipUnless(sys.platform == "win32" and os.environ.get("SIELENT_TEST_WINDOW") == "1",
                     "requires an interactive Windows desktop")
class KeyboardTests(unittest.TestCase):
    def test_page_and_address_bar_after_mount_and_tab_switch(self):
        import tkinter as tk
        from sielent.browser import BrowserRuntime
        from sielent.windowhost import WindowHost, api, position, to_screen, client_rect, is_visible

        manual_navigation = threading.Event()

        class Page(BaseHTTPRequestHandler):
            def do_GET(self):
                if unquote(urlsplit(self.path).path) == "/manual-שלום-abc":
                    manual_navigation.set()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(b"<title>Disposable keyboard fixture</title>"
                                 b"<input autofocus aria-label='Fixture' onclick='this.dataset.clicked=Number(this.dataset.clicked||0)+1' "
                                 b"style='position:fixed;inset:0;width:100%;height:100%'>")

            def log_message(self, *_):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Page)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}"
        foreground = api("GetForegroundWindow", w.HWND)
        ancestor = api("GetAncestor", w.HWND, w.HWND, w.UINT)
        child = api("IsChild", w.BOOL, w.HWND, w.HWND)
        at_point = api("WindowFromPoint", w.HWND, w.POINT)
        cursor = api("SetCursorPos", w.BOOL, ctypes.c_int, ctypes.c_int)
        get_rect = api("GetWindowRect", w.BOOL, w.HWND, ctypes.POINTER(w.RECT))
        get_info = api("GetGUIThreadInfo", w.BOOL, w.DWORD, ctypes.POINTER(_GuiInfo))
        send_input = api("SendInput", w.UINT, w.UINT, ctypes.POINTER(_Input), ctypes.c_int)
        api("SetProcessDpiAwarenessContext", w.BOOL, ctypes.c_void_p)(ctypes.c_void_p(-4))
        with tempfile.TemporaryDirectory(prefix="sielent-keys-") as directory, ThreadPoolExecutor(1) as pool:
            runtime = BrowserRuntime(directory)
            root = tk.Tk()
            root.title("Disposable SIELENT keyboard fixture")
            root.geometry("850x615+35+35")
            sidebar = tk.Entry(root)
            sidebar.pack(fill="x")
            surface = tk.Frame(root)
            surface.pack(fill="both", expand=True)
            host = WindowHost(surface)
            root.update()
            wrapper = ancestor(root.winfo_id(), 2)

            def wait(check, seconds=8):
                until = time.monotonic() + seconds
                while time.monotonic() < until:
                    root.update()
                    value = check()
                    if value:
                        return value
                    time.sleep(.025)
                self.fail("Timed out waiting for fixture state")

            def run(fn):
                future = pool.submit(fn)
                wait(future.done, 35)
                return future.result()

            def native_focus():
                info = _GuiInfo(size=ctypes.sizeof(_GuiInfo))
                self.assertTrue(get_info(0, ctypes.byref(info)))
                return info.focus

            def belongs(hwnd, parent):
                return hwnd == parent or (hwnd and child(parent, hwnd))

            def send(events):
                # Verify both the desktop foreground AND its focus destination
                # before emitting real keyboard input. Never type into other apps.
                self.assertIn(foreground(), {frame, wrapper}, "Another application has the desktop")
                self.assertTrue(belongs(native_focus(), frame), "Native keyboard focus left the fixture Chrome frame")
                items = (_Input * len(events))(*events)
                self.assertEqual(send_input(len(items), items, ctypes.sizeof(_Input)), len(items))

            def click_field(tab):
                clicked = "Number(document.querySelector('input')?.dataset.clicked||0)"
                before = value(tab, clicked)
                rect = w.RECT()
                self.assertTrue(get_rect(frame, ctypes.byref(rect)))
                point = w.POINT((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2)
                wait(lambda: belongs(at_point(point), frame))
                self.assertTrue(cursor(point.x, point.y))
                events = (_Input * 2)(*[_Input(0, _Payload(mouse=_Mouse(flags=f))) for f in (2, 4)])
                self.assertEqual(send_input(2, events, ctypes.sizeof(_Input)), 2)
                wait(lambda: belongs(native_focus(), frame))
                wait(lambda: value(tab, clicked) > before)

            def value(tab, expression="document.querySelector('input')?.value"):
                def read():
                    with runtime._channel("keys") as link:
                        link.attach(tab)
                        return link.call("Runtime.evaluate", {"expression": expression,
                                                              "returnByValue": True})["result"].get("value")
                return run(read)

            def selected_path(tab):
                for target in run(lambda: runtime.tabs("keys")):
                    if target["id"] == tab:
                        return unquote(urlsplit(target["url"]).path)

            def enter_address(path):
                send([_key(0x11), _key(0x4C), _key(0x4C, up=True), _key(0x11, up=True)])
                send(_text(base + path))
                send([_key(0x0D), _key(0x0D, up=True)])

            def tracks_surface():
                top_left, client, actual = w.POINT(), w.RECT(), w.RECT()
                to_screen(surface.winfo_id(), ctypes.byref(top_left))
                client_rect(surface.winfo_id(), ctypes.byref(client))
                get_rect(frame, ctypes.byref(actual))
                return ((actual.left, actual.top, actual.right, actual.bottom) ==
                        (top_left.x, top_left.y, top_left.x + client.right, top_left.y + client.bottom))

            try:
                state = run(lambda: runtime.launch("keys", base + "/first", control=True))
                frame = wait(lambda: next((v["id"] for v in run(lambda: runtime.windows("keys"))), None))
                first = wait(lambda: next((v["id"] for v in run(lambda:runtime.tabs("keys"))
                                           if v["title"] == "Disposable keyboard fixture"), None))
                # Baseline: identical real key events and the same page before mounting.
                position(frame, -1, 100, 100, 850, 600, 0x0040)
                api("SetForegroundWindow", w.BOOL, w.HWND)(frame)
                click_field(first)
                position(frame, -2, 0, 0, 0, 0, 0x0013)
                send(_text("native"))
                wait(lambda: value(first) == "native")
                enter_address("/baseline")
                wait(lambda: selected_path(first) == "/baseline")
                wait(lambda: value(first) == "")
                click_field(first)
                send(_text("native"))
                wait(lambda: value(first) == "native")
                host.mount("keys", frame, state["pid"])
                root.lift()
                root.update()
                # A workspace selection starts with focus on a different HWND.
                sidebar.focus_force()
                wait(lambda: belongs(native_focus(), wrapper) and not belongs(native_focus(), frame))
                host.select("keys")
                wait(lambda: belongs(native_focus(), frame))
                click_field(first)
                send(_text(" English שלום"))
                wait(lambda: value(first) == "native English שלום")
                second = run(lambda: runtime.open_tab("keys", base + "/second"))["id"]
                run(lambda: runtime.focus_tab("keys", second))
                host.select("keys")
                click_field(second)
                send(_text("טאב second"))
                wait(lambda: value(second) == "טאב second")
                run(lambda: runtime.focus_tab("keys", first))
                sidebar.focus_force()
                root.update()
                host.select("keys")
                wait(lambda: belongs(native_focus(), frame))
                path = "/address-שלום-latin"
                enter_address(path)
                wait(lambda: selected_path(first) == path)
                self.assertEqual(value(second), "טאב second")

                # The default interactive mode accepts exactly the same keyboard
                # path without exposing a debugger. The HTTP server is the witness.
                agent_frame = frame
                manual = run(lambda: runtime.launch("standard", base + "/manual-start", control=False))
                self.assertFalse(manual["control"])
                frame = wait(lambda: next((v["id"] for v in run(lambda:runtime.windows("standard"))), None))
                host.mount("standard", frame, manual["pid"])
                root.lift()
                sidebar.focus_force()
                root.update()
                host.select("standard")
                wait(lambda: belongs(native_focus(), frame))
                enter_address("/manual-שלום-abc")
                wait(manual_navigation.is_set)
                self.assertFalse(is_visible(agent_frame))
                self.assertTrue(any(v["id"] == agent_frame and v["hosted"]
                                    for v in run(lambda: runtime.windows("keys"))))
                root.geometry("710x490+115+100")
                wait(tracks_surface)
                root.iconify()
                wait(lambda: not is_visible(frame))
                root.deiconify()
                wait(lambda: is_visible(frame) and tracks_surface())
                self.assertFalse(is_visible(agent_frame))

                # A workspace dialog must appear above the owned Chrome pane.
                sidebar.focus_force()
                modal = tk.Toplevel(root)
                modal.transient(root)
                modal.geometry("230x90+270+270")
                modal.grab_set()
                modal.lift()
                modal.focus_force()
                wait(lambda: belongs(at_point(w.POINT(320, 315)), ancestor(modal.winfo_id(), 2)))
                modal.destroy()
                host.select("keys")
                wait(lambda: is_visible(agent_frame) and not is_visible(frame))
            finally:
                host.release()
                run(lambda: runtime.stop("keys"))
                run(lambda: runtime.stop("standard"))
                root.destroy()
