"""What the apps do before their slow imports: one copy per Windows user, and a window at once.

The first start of the Physio Recorder as a new Windows user can take more than a minute (imports,
matplotlib's font cache, .pyc files) with nothing on screen; a research assistant who double-clicked
three times got three recorders racing on the same files. So, before the slow imports:

- single_instance(): a named mutex in the Local\\ namespace (this Windows logon session). The first copy
  holds it until its process ends (also after a crash: Windows releases it). A second launch brings the
  open window to the front, or, if there is none yet (the first copy is still starting) or Windows does
  not allow it, shows "The Physio Recorder is already open: look for it on the taskbar.", and exits 0.
  If the check cannot be made (not Windows, a failed call) the app starts as before.
- set_icon(): the app's window icon (icons/*.png); a missing file is never an error.
- StartingWindow: a small "... is starting" window shown at once. preload() imports the slow modules in
  a thread while the window keeps drawing; take_root() then hands the same Tk root to the app (the apps
  create Tk variables without a master, so there must be one Tk root). If Tk fails, the app starts as
  before, without it.

physio_app.py calls begin() at the top of the file, before its own imports; session_runner.py starts
quickly and only calls single_instance(). The Windows calls are in WinApi, so tests can stub them.
"""

import collections
import ctypes
import importlib
import sys
import threading
from pathlib import Path

ERROR_ACCESS_DENIED = 5       # the mutex exists but was made under another security context
ERROR_ALREADY_EXISTS = 183
SW_RESTORE = 9
MB_ICONINFORMATION = 0x40
MB_SETFOREGROUND = 0x10000
TK_WINDOW_CLASS = "TkTopLevel"   # Tk's top-level window class on Windows (tk86t.dll)

ICONS = Path(__file__).resolve().parent / "icons"

App = collections.namedtuple("App", "name mutex title icon")   # shown name, mutex name, window title, icon
RECORDER = App("Physio Recorder", "Local\\plux-lsl-physio-recorder", "Physio Recorder",
               ICONS / "physio_recorder.png")
RUNNER = App("Session Runner", "Local\\plux-lsl-session-runner", "Session Runner", ICONS / "session_runner.png")
RUNNER_DEMO = RUNNER._replace(mutex="Local\\plux-lsl-session-runner-demo", title="Session Runner (DEMO)")

_held = []   # mutex handles this process holds until it exits


class WinApi:
    """The few Windows calls single_instance() needs (ctypes; own function objects, so the argument types
    set here do not change ctypes.windll for the rest of the app)."""

    def __init__(self):
        from ctypes import wintypes
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        create = self.kernel32.CreateMutexW
        create.argtypes, create.restype = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR], wintypes.HANDLE
        find = self.user32.FindWindowW
        find.argtypes, find.restype = [wintypes.LPCWSTR, wintypes.LPCWSTR], wintypes.HWND
        for fn in (self.user32.IsIconic, self.user32.SetForegroundWindow):
            fn.argtypes, fn.restype = [wintypes.HWND], wintypes.BOOL
        self.user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        self.user32.ShowWindow.restype = wintypes.BOOL
        self.user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
        self.user32.MessageBoxW.restype = ctypes.c_int

    def create_mutex(self, name):
        """(handle or None, last error)."""
        ctypes.set_last_error(0)
        handle = self.kernel32.CreateMutexW(None, False, name)
        return handle, ctypes.get_last_error()

    def find_window(self, title):
        return self.user32.FindWindowW(TK_WINDOW_CLASS, title) or None

    def bring_to_front(self, hwnd):
        if self.user32.IsIconic(hwnd):
            self.user32.ShowWindow(hwnd, SW_RESTORE)
        return bool(self.user32.SetForegroundWindow(hwnd))

    def message(self, title, text):
        self.user32.MessageBoxW(None, text, title, MB_ICONINFORMATION | MB_SETFOREGROUND)


def windows_api():
    """WinApi on Windows, else None."""
    return WinApi() if sys.platform == "win32" else None


def single_instance(app, api=None):
    """True: start (the only copy, or the check cannot be made). False: another copy of app is open; its
    window was brought to the front or a message said so, and the caller exits 0."""
    try:
        api = api or windows_api()
        if api is None:
            return True
        handle, error = api.create_mutex(app.mutex)
    except Exception:  # noqa: BLE001  (never block a start because the check failed)
        return True
    if handle:
        _held.append(handle)
        if error != ERROR_ALREADY_EXISTS:
            return True
    elif error != ERROR_ACCESS_DENIED:
        return True
    try:
        hwnd = api.find_window(app.title)
        if hwnd and api.bring_to_front(hwnd):
            return False
        api.message(app.name, f"The {app.name} is already open: look for it on the taskbar.")
    except Exception:  # noqa: BLE001
        pass
    return False


def set_icon(root, app, tk=None):
    """The app's icon on root and on every later window of the app. True if set; a missing or unreadable
    file only leaves Tk's own icon."""
    try:
        if tk is None:
            import tkinter as tk
        root.iconphoto(True, tk.PhotoImage(master=root, file=str(app.icon)))
        return True
    except Exception:  # noqa: BLE001
        return False


class StartingWindow:
    """A small window shown at once; root is None if Tk could not show it."""

    def __init__(self, app, tk=None):
        self.root = self._label = None
        try:
            if tk is None:
                import tkinter as tk
            root = tk.Tk()
        except Exception:  # noqa: BLE001
            return
        try:
            # Not the app's own title: the Session Runner's device check looks for that one.
            root.title(f"{app.name} - starting")
            root.protocol("WM_DELETE_WINDOW", lambda: None)   # closing it would leave the app no window
            set_icon(root, app, tk=tk)
            label = tk.Label(root, text=f"{app.name} is starting...\n\n(the first start can take a minute)",
                             font=("Segoe UI", 12), padx=40, pady=25)
            label.pack()
            root.update_idletasks()
            w, h = root.winfo_reqwidth(), root.winfo_reqheight()
            root.geometry(f"+{(root.winfo_screenwidth() - w) // 2}+{(root.winfo_screenheight() - h) // 3}")
            root.update()
            self.root, self._label = root, label
        except Exception:  # noqa: BLE001
            _destroy(root)

    def preload(self, modules, poll_s=0.05):
        """Import modules in a thread while the window keeps drawing. An import error stops the preload
        and is otherwise ignored: the app's own import statement raises it again, as without this."""
        if self.root is None:
            return

        def work():
            for name in modules:
                try:
                    importlib.import_module(name)
                except Exception:  # noqa: BLE001
                    return

        thread = threading.Thread(target=work, name="preload", daemon=True)
        thread.start()
        while thread.is_alive():
            try:
                self.root.update()
            except Exception:  # noqa: BLE001  (window broken: wait without it; take_root() then gives None)
                _destroy(self.root)
                self.root = None
                thread.join()
                return
            thread.join(poll_s)

    def take_root(self):
        """The Tk root, for the app's main window (once), or None: then the app creates its own."""
        root, self.root = self.root, None
        if root is None:
            return None
        try:
            self._label.destroy()
            return root
        except Exception:  # noqa: BLE001
            _destroy(root)
            return None


def _destroy(root):
    try:
        root.destroy()
    except Exception:  # noqa: BLE001
        pass


def _dpi_aware():
    """As the apps do before their first window (it only works before one)."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass


def begin(app, preload=(), api=None, tk=None, dpi=_dpi_aware):
    """Exit 0 if another copy of app is open; else show the starting window, preload the slow modules and
    return the StartingWindow."""
    if not single_instance(app, api=api):
        sys.exit(0)
    dpi()
    window = StartingWindow(app, tk=tk)
    window.preload(preload)
    return window
