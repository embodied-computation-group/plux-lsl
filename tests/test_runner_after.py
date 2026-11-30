"""Session Runner: a step's "after" program (the post-task ratings), opened by Done before the next step:
protocol validation, run modes, counterbalancing, the session log, the Done flow and its physio recording,
--check, and the shipped protocols. No window is opened."""
import datetime
import json
import types

import pytest

import handoff
import session_runner as sr
from session_runner import ProtocolError

WHO = {"initials": "JD", "participant": "0007", "session": "1"}
PY = "C:\\cannabodies\\plux-lsl\\.venv\\Scripts\\pythonw.exe"
CWD = "C:\\cannabodies\\plux-lsl"


def after(label="after-hrd", **kw):
    base = {"command": [PY, "vas_ratings.py", "--participant", "{participant}", "--session", "{session}",
                        "--set", "post-task", "--label", label], "cwd": CWD,
            "physio": {"recording": "Post-task ratings HRD", "control": "while_running", "wait_for_stream": "VAS"}}
    base.update(kw)
    return base


def step(sid, **kw):
    base = {"id": sid, "title": sid.upper(), "instructions": "Do it.", "prompts": [], "launch": None}
    base.update(kw)
    return base


def task(sid, **kw):
    return step(sid, launch={"command": ["x.exe", "--participant", "{participant}"]}, **kw)


def protocol(tmp_path, steps, **top):
    raw = {"name": "Test", "log_dir": str(tmp_path / "logs"), "steps": steps}
    raw.update(top)
    p = sr.validate_protocol(raw, tmp_path)
    p["file"] = "test.json"
    return p


def problems_of(tmp_path, steps, **top):
    with pytest.raises(ProtocolError) as e:
        protocol(tmp_path, steps, **top)
    return str(e.value)


# ---- protocol validation

def test_after_is_kept_cleaned_with_a_default_title(tmp_path):
    p = protocol(tmp_path, [task("hrd", after=after()), task("effort")])
    hrd, effort = p["steps"]
    assert hrd["after"] == {"title": "Post-task ratings", "command": after()["command"], "cwd": CWD,
                            "physio": {"recording": "Post-task ratings HRD", "control": "while_running",
                                       "wait_for_stream": "VAS"}}
    assert effort["after"] is None
    titled = protocol(tmp_path, [task("hrd", after={"title": "Mood ratings", "command": ["x.exe"]})])
    assert titled["steps"][0]["after"] == {"title": "Mood ratings", "command": ["x.exe"], "cwd": None,
                                           "physio": None}
    assert sr.after_launch(titled["steps"][0]["after"]) == {"command": ["x.exe"]}
    assert sr.after_launch(hrd["after"]) == {"command": after()["command"], "cwd": CWD}


def test_after_errors(tmp_path):
    text = problems_of(tmp_path, [
        task("a", after=["x.exe"]),
        task("b", after={"command": ["x.exe"], "returns": "started"}),
        task("c", after={"cwd": CWD}),
        task("d", after={"command": "x.exe --participant {participant}"}),
        task("e", after={"command": ["x.exe", "{participant_id}"]}),
        task("f", after={"command": ["x.exe"], "cwd": 3}),
        task("g", after={"command": ["x.exe"], "title": " "}),
        task("h", after={"command": ["x.exe"], "physio": {"recording": "Toaster"}}),
        task("i", after={"command": ["x.exe"], "physio": {"recording": "HRD"}}),
        task("j", after={"command": ["x.exe"], "physio": {"recording": "Rest - peak", "control": "start"}}),
        step("k", kind="info", after={"command": ["x.exe"]}),
    ])
    for expected in ('step 1 (a): "after" must be {"command": [...]',
                     "step 2 (b): \"after\" must be",
                     'step 3 (c): "after" needs "command"',
                     'step 4 (d): after "command" must be a list of strings',
                     "step 5 (e): unknown {participant_id} in after",
                     'step 6 (f): after "cwd" must be a folder path',
                     'step 7 (g): after "title" must be a short text',
                     'step 8 (h): after "physio" must be',
                     'step 9 (i): after "physio" control must be "while_running"',
                     'step 10 (j): after "physio" control must be "while_running"',
                     'step 11 (k): "after" works only on a task step'):
        assert expected in text, expected


def test_after_is_not_a_step_level_typo_any_more(tmp_path):
    assert "unknown setting 'afer'" in problems_of(tmp_path, [task("a", afer=after())])


# ---- run modes, demo, counterbalancing

def test_tutorials_only_drops_the_after_program_short_test_keeps_it(tmp_path):
    p = protocol(tmp_path, [task("hrd", after=after(), variants={"tutorial_only": ["--tutorial-only"]})])
    assert sr.steps_for_mode(p, "tutorial_only")["steps"][0]["after"] is None
    assert p["steps"][0]["after"] is not None                       # the loaded protocol is unchanged
    assert sr.steps_for_mode(p, "test")["steps"][0]["after"] == p["steps"][0]["after"]
    assert sr.steps_for_mode(p, "real")["steps"][0]["after"] == p["steps"][0]["after"]


def test_demo_opens_notepad_after_done_too(tmp_path):
    raw = {"name": "T", "log_dir": str(tmp_path / "logs"), "steps": [task("hrd", after=after())]}
    (tmp_path / "t.json").write_text(json.dumps(raw), encoding="utf-8")
    p = sr.load_protocol("t", folder=tmp_path, root=tmp_path, demo=True)
    a = p["steps"][0]["after"]
    assert sr.after_launch(a) == {"command": ["notepad.exe"]}
    assert a["physio"]["recording"] == "Post-task ratings HRD" and a["title"] == "Post-task ratings"


def test_after_follows_its_step_through_counterbalancing(tmp_path):
    p = protocol(tmp_path, [task("hrd", after=after("after-hrd")), step("mid", kind="info"),
                            task("rrst", after=after("after-rrst"))],
                 counterbalance={"steps": ["hrd", "rrst"], "rule": "participant_parity"})
    q = sr.apply_counterbalance(p, *sr.counterbalance_order(p["counterbalance"], dict(WHO, participant="0008")))
    assert [s["id"] for s in q["steps"]] == ["rrst", "mid", "hrd"]
    assert [s["after"]["command"][-1] if s["after"] else None for s in q["steps"]] == ["after-rrst", None,
                                                                                       "after-hrd"]


# ---- pure helpers: the primary button and the step screen's lines

T = datetime.datetime(2026, 12, 1, 10, 0, 0)


def test_after_phase():
    assert sr.after_phase(None) is None
    assert sr.after_phase({"code": None, "error": None}) == "running"
    assert sr.after_phase({"code": 0, "error": None}) == "ok"
    assert sr.after_phase({"code": 1, "error": None}) == "failed"
    assert sr.after_phase({"code": None, "error": "Cannot find x"}) == "failed"


def test_primary_button_after_done():
    s = {"kind": "task"}
    done = {"status": sr.DONE}
    assert sr.primary_action(s, done, None) is None                     # as before: nothing left to press
    assert sr.primary_action(s, done, None, after="running") is None    # the ratings are on screen
    assert sr.primary_action(s, done, None, after="ok") is None
    assert sr.primary_action(s, done, None, after="failed") == "done"   # Done opens them again
    assert sr.primary_action(s, {"status": sr.STARTED}, None, after="failed") == "done"   # not after: as before
    assert sr.primary_action(s, {"status": sr.PROBLEM}, None, after="failed") == "start"


def test_after_text():
    p = {"started": T, "ended": None, "code": None, "error": None}
    assert sr.after_text(p, "Post-task ratings") == (
        "Post-task ratings running\u2026 (opened at 10:00). The next step opens when they close.", sr.AMBER)
    p.update(code=0, ended=T + datetime.timedelta(minutes=2))
    assert sr.after_text(p, "Post-task ratings") == ("Post-task ratings finished at 10:02.", sr.GREEN)
    p.update(code=1)
    text, colour = sr.after_text(p, "Post-task ratings")
    assert colour == sr.RED and text.startswith("Post-task ratings did NOT finish (exit code 1, at 10:02)")
    assert "Post-task ratings again" in text and "Next to go on without them" in text
    p.update(code=None, ended=None, error="Cannot find the program x.exe.")
    text, colour = sr.after_text(p, "Post-task ratings")
    assert colour == sr.RED and text.startswith("Post-task ratings could not be opened: Cannot find the program")
    assert sr.AFTER_AGAIN.format(title="Post-task ratings") == "Post-task ratings again"


def test_step_screen_says_what_done_opens(tmp_path):
    p = protocol(tmp_path, [task("hrd", after=after()), task("effort"),
                            task("x", after={"command": ["x.exe"]})])
    hrd, effort, x = p["steps"]
    assert sr.after_note(hrd) == ("Done then opens the Post-task ratings for the participant; the next step opens "
                                  "when they close. The Physio Recorder records them as Post-task ratings HRD.")
    assert sr.after_note(effort) is None
    assert sr.after_note(x).endswith("when they close.")
    assert sr.after_note(hrd, demo=True).startswith("Real session: Done then opens")


# ---- the session log

class Clock:
    def __init__(self):
        self.t = T

    def __call__(self):
        self.t += datetime.timedelta(minutes=1)
        return self.t


def test_after_attempts_are_logged_like_attempts(tmp_path):
    p = protocol(tmp_path, [task("hrd", after=after()), task("effort")])
    s = sr.Session(p, WHO, now=Clock())
    assert s.step("hrd")["after"] == [] and "after" not in s.step("effort")
    s.start("hrd")
    s.done("hrd")
    assert s.after_start("hrd") == 1
    s.after_exited("hrd", 1, 1)
    assert s.after_start("hrd") == 2
    s.after_launch_failed("hrd", 2, "Cannot find the program x.exe.")
    assert s.after_start("hrd") == 3
    s.after_exited("hrd", 3, 0)
    attempts = s.step("hrd")["after"]
    assert [(a["n"], a["exit_code"], a.get("error")) for a in attempts] == [
        (1, 1, None), (2, None, "Cannot find the program x.exe."), (3, 0, None)]
    assert all(a["started"] and a["ended"] for a in attempts)
    text = s.txt_path.read_text(encoding="utf-8")
    assert "AFTER    [hrd] Post-task ratings attempt 1 opened" in text
    assert "EXIT     [hrd] Post-task ratings attempt 1: exited with code 1" in text
    assert "NOLAUNCH [hrd] Post-task ratings attempt 2 could not be opened: Cannot find the program x.exe." in text
    assert "EXIT     [hrd] Post-task ratings attempt 3: exited with code 0" in text
    assert json.loads(s.json_path.read_text(encoding="utf-8"))["steps"][0]["after"] == attempts
    assert s.step("hrd")["status"] == sr.DONE and len(s.step("hrd")["attempts"]) == 1   # the task's own attempt


def test_end_summary_notes_post_task_ratings_that_did_not_finish(tmp_path):
    p = protocol(tmp_path, [task("hrd", after=after()), task("rrst", after=after("after-rrst")), task("x")])
    s = sr.Session(p, WHO, now=Clock())
    for sid in ("hrd", "rrst", "x"):
        s.start(sid)
        s.done(sid)
    s.after_exited("hrd", s.after_start("hrd"), 0)
    s.after_exited("rrst", s.after_start("rrst"), 1)
    notes = {row[0]: row[5] for row in s.summary()}
    assert notes == {"HRD": "", "RRST": "Post-task ratings not finished (exit code 1)", "X": ""}
    s.after_start("rrst")
    assert {row[0]: row[5] for row in s.summary()}["RRST"] == "Post-task ratings still running"


# ---- the Done flow (the App's step logic without a window)

class FakeProc:
    def __init__(self):
        self.code = None

    def poll(self):
        return self.code


class SyncThread:
    """threading.Thread stand-in: the stream lookup runs at once (the VAS stream is online)."""

    def __init__(self, target, args=(), daemon=None):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


def fake_app(tmp_path, monkeypatch, steps, mode="real"):
    now = [T]
    monkeypatch.setattr(sr, "clock", lambda: now[0])
    monkeypatch.setattr(sr.threading, "Thread", SyncThread)
    monkeypatch.setattr(sr, "find_stream", lambda name, timeout: True)
    p = sr.steps_for_mode(protocol(tmp_path, steps), mode)
    s = sr.Session(p, WHO, now=lambda: now[0], mode=mode)
    app = types.SimpleNamespace(protocol=p, session=s, index=0, mode=mode, args=types.SimpleNamespace(demo=False),
                                procs={}, afters={}, open_runs={}, advanced=[], errors=[], launched=[],
                                root=types.SimpleNamespace(bell=lambda: None),
                                body=types.SimpleNamespace(focus_set=lambda: None))
    app.link = handoff.RunnerLink(s.session_id, "0007", "1", path=tmp_path / "runner.json", now=lambda: now[0])
    app.values = lambda: sr.token_values(s.who)
    app.update_step_buttons = lambda: None
    app.update_live_lines = lambda: None
    app.on_step_screen = lambda: True
    app.advance = lambda: app.advanced.append(p["steps"][app.index]["id"])
    app.proc_exited = lambda sid, proc: None
    app.error = lambda title, message: app.errors.append((title, message))
    app.ask_line = lambda title, prompt: "a note"
    for name in ("step_done", "start_after", "poll_procs", "start_physio_run", "stop_open_runs", "after_exited",
                 "step_problem", "step_skip", "current_after"):
        setattr(app, name, getattr(sr.App, name).__get__(app))
    procs = []

    def start_launch(launch, values, extra=()):
        app.launched.append(sr.filled_launch(launch, values, extra))
        procs.append(FakeProc())
        return procs[-1]

    monkeypatch.setattr(sr, "start_launch", start_launch)
    monkeypatch.setattr("tkinter.messagebox.showerror", lambda *a, **k: app.errors.append(a))
    return app, now, procs


def two_steps():
    return [task("hrd", after=after(), variants={"test": ["--test-trials", "5"], "tutorial_only": ["-t"]}),
            task("next", variants={"tutorial_only": ["-t"]})]


def runner_file(tmp_path):
    return handoff.read_json(tmp_path / "runner.json")


def test_done_marks_the_task_done_then_opens_the_ratings_and_advances_when_they_close(tmp_path, monkeypatch):
    app, now, procs = fake_app(tmp_path, monkeypatch, two_steps())
    app.session.start("hrd")
    app.step_done()
    assert app.session.step("hrd")["status"] == sr.DONE          # the task's Done time is the task's end
    assert app.advanced == []                                     # not yet: the ratings are on screen
    assert app.launched == [{"command": [PY, "vas_ratings.py", "--participant", "0007", "--session", "1",
                                         "--set", "post-task", "--label", "after-hrd"], "cwd": CWD}]
    assert sr.after_phase(app.current_after("hrd")) == "running"
    # the recording starts as soon as the VAS stream is online, under its own run id and recording type
    app.poll_procs()
    data = runner_file(tmp_path)
    assert data["run"] == {"id": "hrd-after-1", "step": "hrd", "recording": "Post-task ratings HRD",
                           "requested": data["run"]["requested"]}
    assert app.open_runs == {"hrd:after": "hrd-after-1"}
    now[0] += datetime.timedelta(minutes=2)
    procs[0].code = 0
    app.poll_procs()
    assert app.advanced == ["hrd"]                                # exit code 0: on to the next step
    assert runner_file(tmp_path)["stop"] == []                    # the recording stops RUN_MARGIN_S later
    now[0] += datetime.timedelta(seconds=sr.RUN_MARGIN_S)
    app.poll_procs()
    assert runner_file(tmp_path)["stop"] == ["hrd-after-1"] and app.open_runs == {}
    text = app.session.txt_path.read_text(encoding="utf-8")
    lines = [line.split("  ", 1)[1] for line in text.splitlines()]
    order = [next(i for i, line in enumerate(lines) if line.startswith(prefix)) for prefix in (
        "DONE     [hrd]", "AFTER    [hrd] Post-task ratings attempt 1 opened",
        "PHYSIO   [hrd] asked the Physio Recorder to start Post-task ratings HRD (run hrd-after-1)",
        "EXIT     [hrd] Post-task ratings attempt 1: exited with code 0",
        "PHYSIO   [hrd] asked the Physio Recorder to stop the recording hrd-after-1")]
    assert order == sorted(order)
    assert app.errors == []


def test_ratings_quit_or_failed_stay_on_the_step_and_done_opens_them_again(tmp_path, monkeypatch):
    app, now, procs = fake_app(tmp_path, monkeypatch, two_steps())
    app.session.start("hrd")
    app.step_done()
    app.poll_procs()
    procs[0].code = 1
    app.poll_procs()
    assert app.advanced == [] and len(app.errors) == 1             # a message box says so; the step stays
    assert "Post-task ratings did NOT finish (exit code 1" in app.errors[0][1]
    assert sr.after_phase(app.current_after("hrd")) == "failed"
    assert sr.primary_action(app.protocol["steps"][0], app.session.step("hrd"), None, after="failed") == "done"
    now[0] += datetime.timedelta(seconds=sr.RUN_MARGIN_S)
    app.poll_procs()
    assert runner_file(tmp_path)["stop"] == ["hrd-after-1"]       # its recording is stopped all the same
    app.step_done()                                                # "Post-task ratings again"
    assert len(app.launched) == 2 and app.session.step("hrd")["status"] == sr.DONE
    assert [e["event"] for e in app.session.events].count("DONE") == 1   # the task is not done twice
    app.poll_procs()
    assert runner_file(tmp_path)["run"]["id"] == "hrd-after-2"
    procs[1].code = 0
    app.poll_procs()
    assert app.advanced == ["hrd"]
    assert [a["exit_code"] for a in app.session.step("hrd")["after"]] == [1, 0]


def test_done_again_while_the_ratings_run_does_nothing(tmp_path, monkeypatch):
    app, now, procs = fake_app(tmp_path, monkeypatch, two_steps())
    app.session.start("hrd")
    app.step_done()
    app.step_done()
    assert len(app.launched) == 1 and len(app.session.step("hrd")["after"]) == 1


def test_ratings_that_cannot_be_opened_stay_on_the_step(tmp_path, monkeypatch):
    app, now, procs = fake_app(tmp_path, monkeypatch, two_steps())

    def refuse(launch, values, extra=()):
        raise OSError("Cannot find the program C:\\cannabodies\\plux-lsl\\.venv\\Scripts\\pythonw.exe.")

    monkeypatch.setattr(sr, "start_launch", refuse)
    app.session.start("hrd")
    app.step_done()
    assert app.advanced == [] and app.session.step("hrd")["status"] == sr.DONE
    assert sr.after_phase(app.current_after("hrd")) == "failed"
    assert app.errors and "could not be opened" in app.errors[0][1]
    assert "NOLAUNCH [hrd] Post-task ratings attempt 1 could not be opened: Cannot find the program" in \
        app.session.txt_path.read_text(encoding="utf-8")
    app.poll_procs()                                               # nothing to poll, nothing recorded
    assert runner_file(tmp_path) is None


def test_ratings_closing_after_the_ra_moved_on_do_not_move_the_screen(tmp_path, monkeypatch):
    app, now, procs = fake_app(tmp_path, monkeypatch, two_steps())
    app.session.start("hrd")
    app.step_done()
    app.index = 1                                                  # Next, or the step list
    procs[0].code = 0
    app.poll_procs()
    assert app.advanced == []


def test_rrst_launcher_returns_then_done_opens_the_ratings(tmp_path, monkeypatch):
    steps = [step("rrst", launch={"command": ["powershell.exe", "-File", "x.ps1"], "returns": "started"},
                  physio={"recording": "RRST", "control": "task"},
                  after=after("after-rrst", physio={"recording": "Post-task ratings RRST",
                                                    "control": "while_running", "wait_for_stream": "VAS"})),
             task("next")]
    app, now, procs = fake_app(tmp_path, monkeypatch, steps)
    n = app.session.start("rrst")
    launcher = FakeProc()
    app.procs["rrst"] = {"proc": launcher, "attempt": n, "returns": "started", "code": None, "started": now[0],
                         "ended": None}
    launcher.code = 0                                              # Start-RRST.ps1 has started MATLAB
    app.poll_procs()
    assert app.launched == [] and app.advanced == []               # the runner cannot see RRST end
    app.step_done()                                                # the RA's Done is the trigger
    assert app.launched[0]["command"][-2:] == ["--label", "after-rrst"]
    app.poll_procs()
    assert runner_file(tmp_path)["run"]["recording"] == "Post-task ratings RRST"
    procs[0].code = 0
    app.poll_procs()
    assert app.advanced == ["rrst"]


def test_short_test_runs_the_ratings_unchanged(tmp_path, monkeypatch):
    app, now, procs = fake_app(tmp_path, monkeypatch, two_steps(), mode="test")
    app.session.start("hrd")
    app.step_done()
    assert app.launched[0]["command"][-4:] == ["--set", "post-task", "--label", "after-hrd"]   # no test variant


def test_tutorials_only_done_moves_on_at_once(tmp_path, monkeypatch):
    app, now, procs = fake_app(tmp_path, monkeypatch, two_steps(), mode="tutorial_only")
    app.session.start("hrd")
    app.step_done()
    assert app.launched == [] and app.advanced == ["hrd"]
    assert "AFTER" not in app.session.txt_path.read_text(encoding="utf-8")


def test_problem_and_skip_open_no_ratings(tmp_path, monkeypatch):
    app, now, procs = fake_app(tmp_path, monkeypatch, two_steps())
    app.session.start("hrd")
    app.step_problem()
    assert app.launched == [] and app.session.step("hrd")["status"] == sr.PROBLEM
    app.step_skip()
    assert app.launched == [] and app.advanced == ["hrd"]
    assert app.session.step("hrd")["after"] == []


def test_another_physio_steps_start_stops_a_ratings_recording_still_open(tmp_path, monkeypatch):
    app, now, procs = fake_app(tmp_path, monkeypatch, two_steps())
    app.session.start("hrd")
    app.step_done()
    app.poll_procs()
    app.stop_open_runs()                                          # what Start on a physio step does
    assert runner_file(tmp_path)["stop"] == ["hrd-after-1"] and app.open_runs == {}
    assert "PHYSIO   [hrd] asked the Physio Recorder to stop the recording hrd-after-1" in \
        app.session.txt_path.read_text(encoding="utf-8")


# ---- --check

def test_check_lists_the_after_programs(tmp_path, capsys):
    exe = tmp_path / "pythonw.exe"
    exe.write_text("x")
    (tmp_path / "vas_ratings.py").write_text("x")
    good = {"command": [str(exe), "vas_ratings.py", "--set", "post-task"], "cwd": str(tmp_path),
            "physio": {"recording": "Post-task ratings HRD", "control": "while_running", "wait_for_stream": "VAS"}}
    raw = {"name": "T", "log_dir": str(tmp_path / "logs"),
           "steps": [step("hrd", launch={"command": [str(exe)]}, after=good)]}
    path = tmp_path / "t.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    assert sr.main(["--check", str(path)]) == 0
    out = capsys.readouterr().out
    assert (f"  ok    hrd (after Done): {exe} vas_ratings.py --set post-task  (in {tmp_path})  "
            "[Physio Recorder: Post-task ratings HRD, while_running]") in out
    raw["steps"][0]["after"] = dict(good, command=[str(exe), "missing.py"])
    path.write_text(json.dumps(raw), encoding="utf-8")
    assert sr.main(["--check", str(path)]) == 1
    out = capsys.readouterr().out
    assert "  TODO  hrd (after Done): " in out and "Cannot find " + str(tmp_path / "missing.py") in out
    assert "1 launch target(s) to fill in or fix." in out


# ---- the shipped protocols

def shipped_after(sid):
    return {"title": "Post-task ratings",
            "command": [PY, "vas_ratings.py", "--participant", "{participant}", "--session", "{session}",
                        "--set", "post-task", "--label", f"after-{sid}"], "cwd": CWD,
            "physio": {"recording": f"Post-task ratings {sid.upper()}", "control": "while_running",
                       "wait_for_stream": "VAS"}}


@pytest.mark.parametrize("name", ["full-battery", "hrd-rrst", "physio-hrd-rrst", "rrst-only"])
def test_every_shipped_protocol_rates_after_hrd_and_rrst(name):
    p = sr.load_protocol(name)
    for s in p["steps"]:
        if s["id"] in ("hrd", "rrst"):
            assert s["after"] == shipped_after(s["id"]), (name, s["id"])
            assert "post-task ratings" in s["more"].lower(), (name, s["id"])
        else:
            assert s["after"] is None, (name, s["id"])
    assert "rrst" in {s["id"] for s in p["steps"]}


def test_shipped_post_task_ratings_follow_the_counterbalanced_task():
    p = sr.load_protocol("full-battery")
    plan, who, _ = sr.session_plan(p, ("JD", "0008", "1"), "real")
    by_place = [(s["id"], s["at"], s["after"]["command"][-1]) for s in plan["steps"] if s["after"]]
    assert by_place == [("rrst", "after effort", "after-rrst"), ("hrd", "after task A", "after-hrd")]
    plan, who, _ = sr.session_plan(p, ("JD", "0008", "0"), "tutorial_only")
    assert all(s["after"] is None for s in plan["steps"])


def test_shipped_check_lists_the_after_programs(capsys):
    sr.main(["--check", "hrd-rrst"])
    out = capsys.readouterr().out
    assert out.count("hrd (after Done): ") == 1 and out.count("rrst (after Done): ") == 1
    assert "--label after-rrst  (in C:\\cannabodies\\plux-lsl)  [Physio Recorder: Post-task ratings RRST, " \
           "while_running]" in out
