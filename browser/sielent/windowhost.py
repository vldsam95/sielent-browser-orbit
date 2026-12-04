"""Mount verified persona browser windows into the Windows workspace."""
import ctypes
from ctypes import wintypes as w
from dataclasses import dataclass

u = ctypes.WinDLL("user32", use_last_error=True)


def api(name, result, *args):
    fn = getattr(u, name)
    fn.restype, fn.argtypes = result, args
    return fn


get_parent = api("GetParent", w.HWND, w.HWND)
get_style = api("GetWindowLongW", w.LONG, w.HWND, ctypes.c_int)
set_style = api("SetWindowLongW", w.LONG, w.HWND, ctypes.c_int, w.LONG)
position = api("SetWindowPos", w.BOOL, w.HWND, w.HWND, ctypes.c_int, ctypes.c_int,
               ctypes.c_int, ctypes.c_int, w.UINT)
show = api("ShowWindow", w.BOOL, w.HWND, ctypes.c_int)
get_rect = api("GetWindowRect", w.BOOL, w.HWND, ctypes.POINTER(w.RECT))
get_pid = api("GetWindowThreadProcessId", w.DWORD, w.HWND, ctypes.POINTER(w.DWORD))
is_zoomed = api("IsZoomed", w.BOOL, w.HWND)
is_iconic = api("IsIconic", w.BOOL, w.HWND)
is_visible = api("IsWindowVisible", w.BOOL, w.HWND)
set_prop = api("SetPropW",w.BOOL,w.HWND,w.LPCWSTR,w.HANDLE)
remove_prop = api("RemovePropW",w.HANDLE,w.HWND,w.LPCWSTR)
foreground = api("GetForegroundWindow", w.HWND)
ancestor = api("GetAncestor", w.HWND, w.HWND, w.UINT)
activate = api("SetForegroundWindow", w.BOOL, w.HWND)
set_owner = api("SetWindowLongPtrW", ctypes.c_ssize_t, w.HWND, ctypes.c_int, ctypes.c_ssize_t)
get_owner = api("GetWindow", w.HWND, w.HWND, w.UINT)
to_screen = api("ClientToScreen", w.BOOL, w.HWND, ctypes.POINTER(w.POINT))
client_rect = api("GetClientRect", w.BOOL, w.HWND, ctypes.POINTER(w.RECT))
MARKER = "Sielent.Workspace.ChromeFrame"


def owner(hwnd):
    value = w.DWORD()
    get_pid(hwnd,ctypes.byref(value))
    return value.value


@dataclass
class Frame:
    hwnd: int
    pid: int
    original: int
    original_ex: int
    rect: w.RECT
    maximized: bool


class WindowHost:
    def __init__(self, surface):
        self.surface = surface
        self.frames = {}
        self.active = None
        self.track_timer = None
        self.root = surface.winfo_toplevel()
        self.root.bind("<Configure>", self._configured, add="+")

    def _configured(self,event):
        if event.widget in (self.root,self.surface):
            self.resize()

    def wrapper(self):
        return ancestor(self.surface.winfo_id(), 2)  # GA_ROOT, native Tk top-level

    def owned(self, frame):
        return owner(frame.hwnd) == frame.pid and get_owner(frame.hwnd, 4) == self.wrapper()

    def mount(self, persona, hwnd, pid):
        if persona in self.frames and self.owned(self.frames[persona]):
            return self.select(persona)
        if owner(hwnd) != pid or get_parent(hwnd):
            raise RuntimeError("The selected browser window is no longer available.")
        maximized = bool(is_zoomed(hwnd))
        if maximized:
            show(hwnd,9)
        rect = w.RECT()
        get_rect(hwnd,ctypes.byref(rect))
        original = get_style(hwnd,-16)
        original_ex = get_style(hwnd,-20)
        # Chromium routes accelerators and IME via a native active top-level.
        # An owned popup stays above the workspace, moves with our viewport
        # and follows minimization while retaining normal keyboard activation.
        set_style(hwnd,-16,(original & ~0x40CF0000) | 0x80000000)
        ctypes.set_last_error(0)
        set_owner(hwnd,-8,self.wrapper())  # GWLP_HWNDPARENT sets the owner for a popup
        if get_owner(hwnd,4) != self.wrapper():
            err = ctypes.get_last_error()
            set_style(hwnd,-16,original)
            raise OSError(err,"Windows could not place this browser inside the workspace")
        set_style(hwnd,-20,original_ex & ~0x40000)  # an owned pane shares the workspace taskbar entry
        self.frames[persona] = Frame(hwnd,pid,original,original_ex,rect,maximized)
        set_prop(hwnd,MARKER,pid)
        self.select(persona)
        if self.track_timer is None:
            self._track()

    def select(self, persona):
        f = self.frames[persona]
        if not self.owned(f):
            raise RuntimeError("The browser window closed.")
        before = foreground()
        may_activate = before == self.wrapper() or any(
            other.hwnd == before and self.owned(other) for other in self.frames.values())
        # Hide the previous account before exposing the new one.
        for key, other in self.frames.items():
            if key != persona and self.owned(other):
                show(other.hwnd,0)
        self.active = persona
        self.resize()
        if may_activate and not is_iconic(self.wrapper()) and is_visible(self.wrapper()):
            activate(f.hwnd)

    def _track(self):
        # Native Chrome can move itself when dragging its tab strip. Reconcile
        # just the visible pane, including after a monitor or DPI change.
        self.resize()
        self.track_timer = self.surface.after(250, self._track)

    def resize(self):
        f = self.frames.get(self.active)
        if f and self.owned(f):
            if is_iconic(self.wrapper()) or not is_visible(self.wrapper()):
                if is_visible(f.hwnd):
                    show(f.hwnd,0)
                return
            surface = self.surface.winfo_id()
            pt, rect, actual = w.POINT(), w.RECT(), w.RECT()
            if to_screen(surface,ctypes.byref(pt)) and client_rect(surface,ctypes.byref(rect)):
                get_rect(f.hwnd,ctypes.byref(actual))
                width, height = max(1,rect.right),max(1,rect.bottom)
                if ((actual.left,actual.top,actual.right,actual.bottom) !=
                        (pt.x,pt.y,pt.x+width,pt.y+height)):
                    position(f.hwnd,0,pt.x,pt.y,width,height,0x0034)
                if not is_visible(f.hwnd):
                    show(f.hwnd,8)  # SW_SHOWNA avoids stealing focus from a modal or the sidebar.

    def release(self):
        if self.track_timer is not None:
            self.surface.after_cancel(self.track_timer)
            self.track_timer = None
        for f in self.frames.values():
            if self.owned(f):
                show(f.hwnd,0)
                remove_prop(f.hwnd,MARKER)
                set_owner(f.hwnd,-8,0)
                set_style(f.hwnd,-16,f.original)
                set_style(f.hwnd,-20,f.original_ex)
                r = f.rect
                position(f.hwnd,0,r.left,r.top,r.right-r.left,r.bottom-r.top,0x0034)
                show(f.hwnd,3 if f.maximized else 8)
        self.frames.clear()
        self.active = None
