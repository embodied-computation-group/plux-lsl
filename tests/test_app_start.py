"""app_start.py: one copy per Windows user, and a window at once while the slow imports run.

No real window is opened and no app is started: Tk and the Windows calls are stubbed. The one real
Windows call tested is a named mutex in this test process (no window)."""
import os
import sys
import threading
import types

import pytest

import app_start
import session_runner


class FakeApi:
    """Stands in for app_start.WinApi: records what a launch did."""

    def __init__(self, handle=11, error=0, windows=None, front=True, raises=False):
        self.handle, self.error, self.windows, self.front, self.raises = handle, error, windows or {}, front, raises
        self.mutexes, self.fronted, self.messages = [], [], []

    def create_mutex(self, name):
        if self.raises:
            raise OSError("no kernel32")
        self.mutexes.append(name)
        return self.handle, self.error

    def find_window(self, title):
        return self.windows.get(title)

    def bring_to_front(self, hwnd):
        self.fronted.append(hwnd)
        return self.front

    def message(self, title, text):
        self.messages.append((title, text))


# ---------------------------------------------------------------- single instance

def test_first_launch_holds_the_mutex_for_the_life_of_the_process(monkeypatch):
    monkeypatch.setattr(app_start, "_held", [])
    api = FakeApi(handle=42)
    assert app_start.single_instance(app_start.RECORDER, api=api) is True
    assert api.mutexes == ["Local\\plux-lsl-physio-recorder"] and app_start._held == [42]
    assert not api.fronted and not api.messages


def test_second_launch_brings_the_open_window_to_the_front_and_says_nothing():
    api = FakeApi(error=app_start.ERROR_ALREADY_EXISTS, windows={"Physio Recorder": 7})
    assert app_start.single_instance(app_start.RECORDER, api=api) is False
    assert api.fronted == [7] and not api.messages


def test_second_launch_while_the_first_is_still_starting_shows_a_message():
    api = FakeApi(error=app_start.ERROR_ALREADY_EXISTS)          # no main window yet
    assert app_start.single_instance(app_start.RECORDER, api=api) is False
    assert api.messages == [("Physio Recorder",
                             "The Physio Recorder is already open: look for it on the taskbar.")]


def test_window_that_will_not_come_to_the_front_falls_back_to_the_message():
    api = FakeApi(error=app_start.ERROR_ALREADY_EXISTS, windows={"Physio Recorder": 7}, front=False)
    assert app_start.single_instance(app_start.RECORDER, api=api) is False
    assert api.fronted == [7] and len(api.messages) == 1


def test_mutex_owned_by_another_security_context_counts_as_running():
    api = FakeApi(handle=None, error=app_start.ERROR_ACCESS_DENIED)
    assert app_start.single_instance(app_start.RECORDER, api=api) is False
    assert len(api.messages) == 1


def test_a_check_that_cannot_be_made_never_blocks_a_start(monkeypatch):
    assert app_start.single_instance(app_start.RECORDER, api=FakeApi(handle=None, error=8)) is True
    assert app_start.single_instance(app_start.RECORDER, api=FakeApi(raises=True)) is True
    monkeypatch.setattr(app_start, "windows_api", lambda: None)   # not Windows
    assert app_start.single_instance(app_start.RECORDER) is True


def test_a_failing_message_still_stops_the_second_copy():
    api = FakeApi(error=app_start.ERROR_ALREADY_EXISTS)
    api.message = lambda title, text: 1 / 0
    assert app_start.single_instance(app_start.RECORDER, api=api) is False


def test_each_app_has_its_own_local_mutex_and_its_real_window_title():
    apps = (app_start.RECORDER, app_start.RUNNER, app_start.RUNNER_DEMO)
    names = [a.mutex for a in apps]
    assert len(set(names)) == 3
    for name in names:   # Local\ = this Windows logon session; no further backslash allowed in the name
        assert name.startswith("Local\\") and "\\" not in name[len("Local\\"):] and len(name) < 260
    assert app_start.RECORDER.title == session_runner.PHYSIO_TITLE == "Physio Recorder"
    assert app_start.RUNNER.title == "Session Runner" and app_start.RUNNER_DEMO.title == "Session Runner (DEMO)"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows named mutex")
def test_real_named_mutex_reports_the_second_open_in_the_same_session():
    api = app_start.WinApi()
    name = f"Local\\plux-lsl-test-{os.getpid()}-{threading.get_ident()}"
    first, error1 = api.create_mutex(name)
    second, error2 = api.create_mutex(name)
    assert first and error1 == 0
    assert second and error2 == app_start.ERROR_ALREADY_EXISTS
    assert api.find_window("plux-lsl test: no window has this title") is None


# ---------------------------------------------------------------- starting window

class FakeWidget:
    def __init__(self, log, kind, **kw):
        self.log, self.kind, self.kw = log, kind, kw
        log.append((kind, "created", kw.get("text")))

    def pack(self, **kw):
        self.log.append((self.kind, "pack"))

    def destroy(self):
        self.log.append((self.kind, "destroy"))


class FakeRoot(FakeWidget):
    def __init__(self, log, fail_update=False):
        super().__init__(log, "root")
        self.fail_update, self.updates, self.closers = fail_update, 0, {}

    def title(self, text):
        self.log.append(("root", "title", text))

    def protocol(self, name, fn):
        self.closers[name] = fn

    def update_idletasks(self):
        pass

    def update(self):
        if self.fail_update:
            raise RuntimeError("tcl gone")
        self.updates += 1

    def winfo_reqwidth(self):
        return 300

    def winfo_reqheight(self):
        return 80

    def winfo_screenwidth(self):
        return 1366

    def winfo_screenheight(self):
        return 768

    def geometry(self, spec):
        self.log.append(("root", "geometry", spec))

    def iconphoto(self, default, image):
        self.log.append(("root", "iconphoto", default, image.file))


class FakeTk:
    def __init__(self, fail=False, fail_update=False):
        self.log, self.fail, self.fail_update, self.roots = [], fail, fail_update, []

    def Tk(self):  # noqa: N802
        if self.fail:
            raise RuntimeError("no display")
        root = FakeRoot(self.log, self.fail_update)
        self.roots.append(root)
        return root

    def Label(self, master, **kw):  # noqa: N802
        return FakeWidget(self.log, "label", **kw)

    def PhotoImage(self, master=None, file=None):  # noqa: N802
        if not os.path.exists(file):
            raise RuntimeError(f"could not open {file}")   # as tkinter.TclError
        return types.SimpleNamespace(file=file)


def test_starting_window_shows_at_once_and_becomes_the_apps_root():
    tk = FakeTk()
    win = app_start.StartingWindow(app_start.RECORDER, tk=tk)
    root = tk.roots[0]
    assert ("root", "title", "Physio Recorder - starting") in tk.log   # not the app's title: the runner
    assert root.updates >= 1                                           # looks for that one
    text = next(e[2] for e in tk.log if e[:2] == ("label", "created"))
    assert text.startswith("Physio Recorder is starting") and "first start can take a minute" in text
    assert ("root", "geometry", f"+{(1366 - 300) // 2}+{(768 - 80) // 3}") in tk.log
    assert ("root", "iconphoto", True, str(app_start.RECORDER.icon)) in tk.log
    root.closers["WM_DELETE_WINDOW"]()   # closing it while starting does nothing
    assert win.take_root() is root and tk.log[-1] == ("label", "destroy")
    assert win.take_root() is None       # handed over once


def test_no_starting_window_when_tk_fails_and_the_app_starts_as_before():
    win = app_start.StartingWindow(app_start.RECORDER, tk=FakeTk(fail=True))
    assert win.root is None and win.take_root() is None
    win.preload(["json"])                # does nothing, raises nothing

    tk = FakeTk(fail_update=True)        # created, but cannot draw: thrown away
    win = app_start.StartingWindow(app_start.RECORDER, tk=tk)
    assert win.root is None and ("root", "destroy") in tk.log


def test_preload_imports_in_a_thread_while_the_window_keeps_drawing(monkeypatch):
    tk = FakeTk()
    win = app_start.StartingWindow(app_start.RECORDER, tk=tk)
    gate, seen = threading.Event(), []

    def slow_import(name):
        seen.append((name, threading.current_thread() is threading.main_thread()))
        gate.wait(5)
        if name == "broken":
            raise ImportError("broken")   # left for the app's own import statement to raise

    def update():
        tk.roots[0].updates += 1
        if tk.roots[0].updates > 3:
            gate.set()

    monkeypatch.setattr(app_start.importlib, "import_module", slow_import)
    tk.roots[0].update = update
    win.preload(["numpy", "broken", "never"], poll_s=0.001)
    assert seen == [("numpy", False), ("broken", False)]
    assert tk.roots[0].updates > 3


def test_begin_exits_a_second_copy_before_any_window(monkeypatch):
    tk = FakeTk()
    api = FakeApi(error=app_start.ERROR_ALREADY_EXISTS, windows={"Physio Recorder": 7})
    with pytest.raises(SystemExit) as e:
        app_start.begin(app_start.RECORDER, ["json"], api=api, tk=tk, dpi=lambda: None)
    assert e.value.code == 0 and not tk.roots and api.fronted == [7]


def test_begin_first_copy_sets_dpi_then_shows_the_window_and_preloads(monkeypatch):
    order = []
    tk = FakeTk()
    real_tk = tk.Tk
    tk.Tk = lambda: order.append("window") or real_tk()
    monkeypatch.setattr(app_start, "_held", [])
    monkeypatch.setattr(app_start.importlib, "import_module", lambda name: order.append(name))
    win = app_start.begin(app_start.RECORDER, ["numpy"], api=FakeApi(), tk=tk, dpi=lambda: order.append("dpi"))
    assert order == ["dpi", "window", "numpy"] and win.take_root() is tk.roots[0]


def test_window_icons_exist_and_a_missing_one_never_stops_the_app(tmp_path):
    for app in (app_start.RECORDER, app_start.RUNNER, app_start.RUNNER_DEMO):
        assert app.icon.is_file() and app.icon.suffix == ".png" and app.icon.parent.name == "icons"
    assert app_start.RECORDER.icon.name == "physio_recorder.png"
    assert app_start.RUNNER.icon.name == app_start.RUNNER_DEMO.icon.name == "session_runner.png"
    tk = FakeTk()
    root = tk.Tk()
    assert app_start.set_icon(root, app_start.RUNNER, tk=tk) is True
    assert tk.log[-1] == ("root", "iconphoto", True, str(app_start.RUNNER.icon))   # True: also later windows
    missing = app_start.RUNNER._replace(icon=tmp_path / "gone.png")
    assert app_start.set_icon(root, missing, tk=tk) is False
    win = app_start.StartingWindow(missing, tk=FakeTk())   # the starting window shows without it
    assert win.root is not None


# ---------------------------------------------------------------- wiring in the apps

def test_physio_app_runs_the_guard_before_its_slow_imports():
    src = open(os.path.join(os.path.dirname(app_start.__file__), "physio_app.py"), encoding="utf-8").read()
    guard = src.index("app_start.begin(app_start.RECORDER")
    for slow in ("import tkinter", "from matplotlib", "from pylsl", "from check_xdf", "from monitor"):
        assert guard < src.index(slow), slow
    assert src.index('if __name__ == "__main__":') < guard
    assert "app_start.set_icon(root, app_start.RECORDER)" in src[src.index("def main("):]


def test_session_runner_sets_its_icon_on_its_window():
    src = open(os.path.join(os.path.dirname(app_start.__file__), "session_runner.py"), encoding="utf-8").read()
    main = src[src.index("def main("):]
    assert main.index("root = tk.Tk()") < main.index(
        "app_start.set_icon(root, app_start.RUNNER_DEMO if args.demo else app_start.RUNNER)")


def test_session_runner_second_copy_exits_without_a_window(monkeypatch):
    seen = []
    monkeypatch.setattr(app_start, "single_instance", lambda app: seen.append(app) or False)
    monkeypatch.setitem(sys.modules, "tkinter", None)   # any window would fail the test
    assert session_runner.main([]) == 0
    assert session_runner.main(["--demo"]) == 0
    assert seen == [app_start.RUNNER, app_start.RUNNER_DEMO]


def test_session_runner_check_needs_no_guard(monkeypatch):
    monkeypatch.setattr(app_start, "single_instance", lambda app: 1 / 0)
    monkeypatch.setattr(session_runner, "check_cli", lambda name: 0)
    assert session_runner.main(["--check", "full-battery"]) == 0
