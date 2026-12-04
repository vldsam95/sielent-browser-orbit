"""Windows tab-strip actions for a Chromium window bound to an owned profile.

Callers must resolve the HWND and PID from BrowserRuntime, never from an API
client. The helper validates their association again at the window boundary.
Native IDs are meaningful only within the current browser window lifetime.
"""
import json
import os
from pathlib import Path
import re
import subprocess

_HELPER = Path(__file__).resolve().parent / "native" / "SielentTabs.exe"
_ID = re.compile(r"native:\d+:-?\d+(?:\.-?\d+){0,31}\Z")


class NativeTabError(RuntimeError):
    """The browser did not expose the requested native frame operation."""


def _run(action, hwnd, pid, tab_id=None):
    if os.name != "nt":
        raise NativeTabError("Native Chromium tab strips require Windows.")
    if not (type(hwnd) is int and hwnd > 0 and type(pid) is int and pid > 0):
        raise NativeTabError("A verified Chromium window and process are required.")
    if not _HELPER.is_file():
        raise NativeTabError("Build the native adapter using packaging/build-native.ps1.")
    args = [str(_HELPER), action, str(hwnd), str(pid)]
    if tab_id is not None:
        if not isinstance(tab_id, str) or not _ID.fullmatch(tab_id) or not tab_id.startswith(f"native:{hwnd}:"):
            raise NativeTabError("Invalid tab for this Chromium window.")
        args.append(tab_id)
    try:
        result = subprocess.run(
            args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            encoding="utf-8", errors="replace", timeout=7, creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired as exc:
        raise NativeTabError("The Chromium tab strip did not respond in time.") from exc
    except OSError as exc:
        raise NativeTabError(f"Cannot start the Windows tab adapter: {exc}") from exc
    if result.returncode != 0:
        raise NativeTabError(result.stderr.strip() or "Chromium tab operation failed.")
    try:
        return json.loads(result.stdout)
    except ValueError as exc:
        raise NativeTabError("Invalid response from the Windows tab adapter.") from exc


def list_tabs(hwnd: int, pid: int) -> list[dict]:
    return _run("list", hwnd, pid)


def select_tab(hwnd: int, pid: int, tab_id: str) -> dict:
    return _run("select", hwnd, pid, tab_id)


def close_tab(hwnd: int, pid: int, tab_id: str) -> dict:
    return _run("close", hwnd, pid, tab_id)


def new_tab(hwnd: int, pid: int) -> dict:
    return _run("new", hwnd, pid)
