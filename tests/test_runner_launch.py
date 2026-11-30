"""Session Runner: values passed to the tasks, URL launches, counterbalancing, checklist steps and time zero,
the Physio Recorder hand-off from the runner's side, and the full-battery protocol."""
import datetime
import json
import types

import pytest

import handoff
import session_runner as sr
from session_runner import ProtocolError

WHO = {"initials": "JD", "participant": "0007", "session": "1"}
VALUES = sr.token_values(WHO, "english")


def step(sid, **kw):
    base = {"id": sid, "title": sid.upper(), "instructions": "Do it.", "prompts": [], "launch": None}
    base.update(kw)
    return base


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


class Clock:
    def __init__(self):
        self.t = datetime.datetime(2026, 12, 1, 9, 0, 0)

    def __call__(self):
        self.t += datetime.timedelta(minutes=1)
        return self.t


# ---- substitution

def test_every_token_is_replaced_in_commands_cwd_and_paths():
    assert VALUES == {"participant": "0007", "session": "1", "initials": "JD", "ra": "JD", "language": "english"}
    launch = {"command": ["C:/x/python.exe", "task.py", "--participant", "{participant}", "--session={session}",
                          "--ra", "{ra}", "--lang", "{language}"], "cwd": "C:/data/{participant}"}
    out = sr.filled_launch(launch, VALUES)
    assert out["command"] == ["C:/x/python.exe", "task.py", "--participant", "0007", "--session=1", "--ra", "JD",
                              "--lang", "english"]
    assert out["cwd"] == "C:/data/0007"
    assert launch["command"][3] == "{participant}"   # the protocol itself is not changed
    assert sr.filled_launch({"open": "C:/tasks/{participant}.bat"}, VALUES) == {"open": "C:/tasks/0007.bat"}
    assert sr.fill("{initials}/{ra}", WHO) == "JD/JD"   # {ra} is the RA's initials


def test_a_web_address_gets_url_encoded_values():
    url = "https://example.org/pvt?participant={participant}&session={session}&ra={ra}"
    out = sr.filled_launch({"open": url}, dict(VALUES, ra="A&B C"))["open"]
    assert out == "https://example.org/pvt?participant=0007&session=1&ra=A%26B%20C"
    assert sr.is_url(url) and sr.is_url("HTTP://x") and not sr.is_url("C:/x.url") and not sr.is_url("Task.url")


def test_unknown_token_in_a_launch_is_a_protocol_error(tmp_path):
    text = problems_of(tmp_path, [step("a", launch={"command": ["x.exe", "--id", "{participant_id}"]})])
    assert "unknown {participant_id} in launch" in text


def test_command_launch_returns_the_process_with_the_values(monkeypatch, tmp_path):
    exe = tmp_path / "python.exe"
    exe.write_text("x")
    (tmp_path / "task.py").write_text("x")
    seen = {}

    def popen(cmd, cwd=None, creationflags=0):
        seen.update(cmd=cmd, cwd=cwd)
        return "PROC"

    monkeypatch.setattr(sr.subprocess, "Popen", popen)
    launch = {"command": [str(exe), "task.py", "--participant", "{participant}"], "cwd": str(tmp_path)}
    assert sr.start_launch(launch, VALUES) == "PROC"
    assert seen == {"cmd": [str(exe), "task.py", "--participant", "0007"], "cwd": str(tmp_path)}


def test_url_launch_opens_the_browser_with_the_filled_address(monkeypatch):
    opened = []
    monkeypatch.setattr(sr.os, "startfile", opened.append, raising=False)
    assert sr.launch_problem({"open": "https://example.org/t?p={participant}"}) is None   # no file to find
    assert sr.start_launch({"open": "https://example.org/t?p={participant}&s={session}"}, VALUES) is None
    assert opened == ["https://example.org/t?p=0007&s=1"]


def test_missing_script_is_found_relative_to_cwd(tmp_path):
    exe = tmp_path / "python.exe"
    exe.write_text("x")
    launch = {"command": [str(exe), "hrd_launcher.py", "--participant", "{participant}"], "cwd": str(tmp_path)}
    assert "Cannot find " + str(tmp_path / "hrd_launcher.py") in sr.launch_problem(launch)
    (tmp_path / "hrd_launcher.py").write_text("x")
    assert sr.launch_problem(launch) is None
    ps = {"command": [str(exe), "-File", str(tmp_path / "launchers" / "Start-RRST.ps1"), "-Participant", "{participant}"]}
    assert "Start-RRST.ps1" in sr.launch_problem(ps)


def test_pending_launch_is_a_warning_in_check_not_a_failure(tmp_path, capsys):
    pvt = step("pvt1", launch={"open": "https://FILL IN/pvt?participant={participant}", "pending": "address not known"})
    path = tmp_path / "p.json"
    path.write_text(json.dumps({"name": "Test", "log_dir": str(tmp_path / "logs"),
                                "steps": [step("q", kind="info"), pvt]}), encoding="utf-8")
    assert sr.main(["--check", str(path)]) == 0
    out = capsys.readouterr().out
    assert "WARN  pvt1: https://FILL IN/pvt?participant={participant}" in out
    assert "pending in the protocol: address not known" in out
    assert "ok    q: nothing to open (checklist)" in out
    assert out.rstrip().endswith("Everything is set up.")
    assert "cannot be opened from here yet (address not known)" in sr.launch_problem(pvt["launch"])
    # without "pending", the same placeholder is a TODO (exit code 1), as before
    pvt["launch"] = {"open": "https://FILL IN/pvt"}
    path.write_text(json.dumps({"name": "Test", "log_dir": str(tmp_path / "logs"), "steps": [pvt]}), encoding="utf-8")
    assert sr.main(["--check", str(path)]) == 1
    assert "TODO  pvt1" in capsys.readouterr().out


def test_launch_settings_are_checked(tmp_path):
    text = problems_of(tmp_path, [step("a", launch={"command": ["x.exe"], "returns": "sometimes", "pending": ""}),
                                  step("b", launch={"command": ["x.exe"], "colour": "red"})])
    assert 'launch "returns" must be' in text and 'launch "pending" must say why' in text
    assert "step 2 (b): launch must be null" in text


def test_proc_text_for_a_task_and_a_launcher():
    t = datetime.datetime(2026, 12, 1, 10, 0)
    p = {"started": t, "ended": None, "code": None, "returns": "end"}
    assert sr.proc_text(p) == ("Task running (opened at 10:00).", sr.AMBER)
    p.update(code=0, ended=t)
    assert sr.proc_text(p)[0].startswith("Task closed at 10:00 (exit code 0)")
    p.update(code=1)
    assert "ERROR (exit code 1" in sr.proc_text(p)[0] and sr.proc_text(p)[1] == sr.RED
    p.update(returns="started", code=0)
    assert sr.proc_text(p)[0].startswith("The launcher started the task at 10:00")
    p.update(code=1)
    assert "REFUSED to start the task (exit code 1" in sr.proc_text(p)[0]


# ---- counterbalancing

CB = {"steps": ["hrd", "rrst"], "rule": "participant_parity"}


def cb_protocol(tmp_path, rule="participant_parity"):
    steps = [step("q", kind="info", at="+10 min"), step("hrd", at="+80 min"), step("mid", kind="info", at="+110 min"),
             step("rrst", at="+125 min")]
    return protocol(tmp_path, steps, counterbalance={"steps": ["hrd", "rrst"], "rule": rule})


@pytest.mark.parametrize("participant,order", [("0007", ["hrd", "rrst"]), ("0008", ["rrst", "hrd"]),
                                               ("0010", ["rrst", "hrd"]), ("pilot3", ["hrd", "rrst"])])
def test_participant_parity(participant, order):
    got, reason = sr.counterbalance_order(CB, dict(WHO, participant=participant))
    assert got == order and reason == f"participant {participant} is {'odd' if order[0] == 'hrd' else 'even'}"


def test_session_parity_and_ask():
    assert sr.counterbalance_order(dict(CB, rule="session_parity"), dict(WHO, session="2"))[0] == ["rrst", "hrd"]
    assert sr.counterbalance_order(dict(CB, rule="session_parity"), dict(WHO, session="3"))[0] == ["hrd", "rrst"]
    ask = dict(CB, rule="ask")
    assert sr.counterbalance_order(ask, WHO, 0) == (["hrd", "rrst"], "picked by the RA")
    assert sr.counterbalance_order(ask, WHO, 1)[0] == ["rrst", "hrd"]
    with pytest.raises(ValueError, match="pick which task comes first"):
        sr.counterbalance_order(ask, WHO, -1)
    with pytest.raises(ValueError, match="end in a digit"):
        sr.counterbalance_order(CB, dict(WHO, participant="pilotA"))


def test_swapped_tasks_keep_each_places_time_and_the_order_is_logged(tmp_path):
    p = cb_protocol(tmp_path)
    order, reason = sr.counterbalance_order(p["counterbalance"], dict(WHO, participant="0008"))
    q = sr.apply_counterbalance(p, order, reason)
    assert [(s["id"], s["at"]) for s in q["steps"]] == [("q", "+10 min"), ("rrst", "+80 min"), ("mid", "+110 min"),
                                                        ("hrd", "+125 min")]
    assert [s["id"] for s in p["steps"]] == ["q", "hrd", "mid", "rrst"]   # the loaded protocol is unchanged
    assert sr.order_text(q, order) == "RRST first, then HRD"
    s = sr.Session(q, dict(WHO, participant="0008"), now=Clock())
    assert "ORDER    counterbalanced (participant_parity): rrst then hrd (participant 0008 is even)" in \
        s.txt_path.read_text(encoding="utf-8")
    data = json.loads(s.json_path.read_text(encoding="utf-8"))
    assert data["counterbalance"] == {"rule": "participant_parity", "steps": ["hrd", "rrst"],
                                      "order": ["rrst", "hrd"], "reason": "participant 0008 is even"}


def test_counterbalance_rule_is_one_word_and_checked(tmp_path):
    for rule in sr.RULES:
        assert cb_protocol(tmp_path, rule)["counterbalance"]["rule"] == rule
    steps = [step("hrd"), step("rrst")]
    assert 'rule" must be one of' in problems_of(tmp_path, steps, counterbalance={"steps": ["hrd", "rrst"],
                                                                                  "rule": "random"})
    assert '"counterbalance" must be' in problems_of(tmp_path, steps, counterbalance={"steps": ["hrd", "effort"],
                                                                                      "rule": "ask"})
    assert '"counterbalance" must be' in problems_of(tmp_path, steps, counterbalance={"steps": ["hrd"], "rule": "ask"})


def test_no_counterbalance_no_order_in_the_log(tmp_path):
    p = protocol(tmp_path, [step("a")])
    assert p["counterbalance"] is None and p["language"] == "english"
    s = sr.Session(p, WHO, now=Clock())
    assert "ORDER" not in s.txt_path.read_text(encoding="utf-8")
    assert json.loads(s.json_path.read_text(encoding="utf-8"))["counterbalance"] is None


# ---- checklist steps and time zero

def test_info_steps_and_schedule_settings_are_checked(tmp_path):
    text = problems_of(tmp_path, [step("a", kind="info", launch={"command": ["x.exe"]}), step("b", kind="quiz"),
                                  step("c", at=""), step("d", time_zero=True),
                                  step("e", time_zero=True), step("f", time_zero="yes")])
    for expected in ('a "kind": "info" step opens nothing', '"kind" must be "task" or "info"', '"at" must be a short text',
                     'only one step can have "time_zero": true', '"time_zero" must be true or false'):
        assert expected in text, expected


def test_at_texts():
    assert [sr.at_minutes(a) for a in ("+20 min", "-60 min", "0 min", "+10\u201315 min", "+10-15 min", "+125min")] == \
        [20, -60, 0, 10, 10, 125]
    assert sr.at_minutes("after effort") is None and sr.at_minutes(None) is None   # a label: shown as it is
    t0 = datetime.datetime(2026, 12, 1, 10, 22)
    assert sr.scheduled_time("+20 min", t0) == datetime.datetime(2026, 12, 1, 10, 42)
    assert sr.scheduled_time("-60 min", t0) == datetime.datetime(2026, 12, 1, 9, 22)
    assert sr.scheduled_time("+20 min", None) is None and sr.scheduled_time(None, t0) is None
    assert sr.elapsed_text(t0, t0 + datetime.timedelta(minutes=125, seconds=59)) == "2:05"


def test_time_zero_is_set_once_by_done_on_its_step(tmp_path):
    p = protocol(tmp_path, [step("q", kind="info", at="-60 min"),
                            step("admin", kind="info", at="0 min", time_zero=True), step("pvt", at="+20 min")])
    s = sr.Session(p, WHO, now=Clock())
    s.start("q")
    s.done("q")
    assert s.time_zero is None
    s.start("admin")
    s.done("admin")
    t0 = s.time_zero
    assert t0 is not None
    s.start("admin")   # done again later: the first time stays
    s.done("admin")
    assert s.time_zero == t0
    data = json.loads(s.json_path.read_text(encoding="utf-8"))
    assert data["time_zero"] == t0.isoformat()
    assert sum("TIMEZERO" in line for line in s.txt_path.read_text(encoding="utf-8").splitlines()) == 1


def test_exit_codes_and_physio_requests_are_logged(tmp_path):
    p = protocol(tmp_path, [step("hrd", launch={"command": ["x.exe"]})])
    s = sr.Session(p, WHO, now=Clock())
    s.start("hrd")
    s.exited("hrd", 1, 1, "end")
    s.physio("hrd", "sent participant 0007, session 1, recording HRD")
    assert s.step("hrd")["attempts"][0]["exit_code"] == 1
    text = s.txt_path.read_text(encoding="utf-8")
    assert "EXIT     [hrd] attempt 1: task program exited with code 1" in text
    assert "PHYSIO   [hrd] sent participant 0007" in text
    s.exited("hrd", 1, 0, "started")
    assert "launcher exited with code 0" in s.txt_path.read_text(encoding="utf-8")


# ---- physio settings and the runner's side of the hand-off

def test_physio_settings_are_checked(tmp_path):
    assert protocol(tmp_path, [step("hrd", physio={"recording": "HRD"})])["steps"][0]["physio"] == \
        {"recording": "HRD", "control": "task", "wait_for_stream": None}
    assert "wait_for_stream\" works only with control \"while_running\"" in problems_of(
        tmp_path, [step("x", physio={"recording": "HRD", "wait_for_stream": "VAS"})])
    assert '"physio" must be' in problems_of(tmp_path, [step("x", launch={"command": ["x.exe"]}, physio={
        "recording": "Rest + VAS", "control": "while_running", "wait_for_stream": "my stream"})])
    text = problems_of(tmp_path, [step("a", physio={"recording": "Toaster"}),
                                  step("b", physio={"recording": "HRD", "control": "start"}),
                                  step("c", physio={"recording": "Rest + VAS", "control": "while_running"}),
                                  step("d", kind="info", physio={"recording": "HRD"})])
    assert 'step 1 (a): "physio" must be' in text
    assert 'physio control "start" needs a timed recording; HRD is task' in text
    assert 'physio control "while_running" needs a "command" launch' in text
    assert 'step 4 (d): a "kind": "info" step opens nothing' in text


class FakeProc:
    def __init__(self):
        self.code = None

    def poll(self):
        return self.code


def fake_app(tmp_path, monkeypatch, physio):
    """The App's step logic without a window: poll_procs / start_physio_run / stop_open_runs."""
    now = [datetime.datetime(2026, 12, 1, 10, 0, 0)]
    monkeypatch.setattr(sr, "clock", lambda: now[0])
    p = protocol(tmp_path, [step("restvas", launch={"command": ["x.exe"]}, physio=physio)])
    app = types.SimpleNamespace(protocol=p, session=sr.Session(p, WHO, now=lambda: now[0]), open_runs={}, afters={},
                                procs={}, update_live_lines=lambda: None, root=types.SimpleNamespace(bell=lambda: None),
                                exits=[])
    app.proc_exited = lambda sid, proc: app.exits.append((sid, proc["code"]))
    app.link = handoff.RunnerLink(app.session.session_id, "0007", "1", path=tmp_path / "runner.json",
                                  now=lambda: now[0])
    for name in ("poll_procs", "start_physio_run", "stop_open_runs"):
        setattr(app, name, getattr(sr.App, name).__get__(app))
    return app, now


def test_while_running_starts_after_launch_and_stops_after_exit(tmp_path, monkeypatch):
    app, now = fake_app(tmp_path, monkeypatch, {"recording": "Rest + VAS", "control": "while_running"})
    proc = FakeProc()
    n = app.session.start("restvas")
    app.procs["restvas"] = {"proc": proc, "attempt": n, "returns": "end", "code": None, "started": now[0],
                            "ended": None, "run": {"id": "restvas-1", "state": "waiting",
                                                   "at": now[0] + datetime.timedelta(seconds=sr.RUN_DELAY_S),
                                                   "stop_at": None}}
    app.poll_procs()
    assert handoff.read_json(tmp_path / "runner.json") is None   # not yet: the app's outlet comes up first
    now[0] += datetime.timedelta(seconds=sr.RUN_DELAY_S)
    app.poll_procs()
    data = handoff.read_json(tmp_path / "runner.json")
    assert data["run"]["id"] == "restvas-1" and data["run"]["recording"] == "Rest + VAS" and data["stop"] == []
    proc.code = 0
    now[0] += datetime.timedelta(minutes=6)
    app.poll_procs()   # exited: the stop waits RUN_MARGIN_S
    assert app.exits == [("restvas", 0)]   # the step screen is refreshed (Done highlighted)
    assert handoff.read_json(tmp_path / "runner.json")["stop"] == []
    now[0] += datetime.timedelta(seconds=sr.RUN_MARGIN_S)
    app.poll_procs()
    assert handoff.read_json(tmp_path / "runner.json")["stop"] == ["restvas-1"]
    text = app.session.txt_path.read_text(encoding="utf-8")
    assert "asked the Physio Recorder to start Rest + VAS (run restvas-1)" in text
    assert "asked the Physio Recorder to stop the recording restvas-1" in text
    assert "EXIT     [restvas] attempt 1: task program exited with code 0" in text


def test_while_running_program_that_refuses_never_starts_a_recording(tmp_path, monkeypatch):
    app, now = fake_app(tmp_path, monkeypatch, {"recording": "Rest + VAS", "control": "while_running"})
    proc = FakeProc()
    proc.code = 1
    monkeypatch.setattr("tkinter.messagebox.showerror", lambda *a, **k: None)
    app.procs["restvas"] = {"proc": proc, "attempt": app.session.start("restvas"), "returns": "end", "code": None,
                            "started": now[0], "ended": None,
                            "run": {"id": "restvas-1", "state": "waiting", "at": now[0], "stop_at": None}}
    app.poll_procs()   # the run is due, but the program has already exited with an error: no recording
    assert app.procs["restvas"]["run"]["state"] == "dropped"
    now[0] += datetime.timedelta(seconds=sr.RUN_MARGIN_S)
    app.poll_procs()
    assert handoff.read_json(tmp_path / "runner.json") is None
    assert "exited with code 1" in app.session.txt_path.read_text(encoding="utf-8")


def waiting_run(app, now, proc, stream):
    app.procs["restvas"] = {"proc": proc, "attempt": app.session.start("restvas"), "returns": "end", "code": None,
                            "started": now[0], "ended": None,
                            "run": {"id": "restvas-1", "state": "waiting", "stream": stream, "looked": False,
                                    "found": None, "at": now[0] + datetime.timedelta(seconds=sr.RUN_DELAY_S),
                                    "stop_at": None}}
    return app.procs["restvas"]["run"]


def test_recording_waits_for_the_apps_stream_not_a_fixed_delay(tmp_path, monkeypatch):
    app, now = fake_app(tmp_path, monkeypatch, {"recording": "Rest + VAS", "control": "while_running",
                                                "wait_for_stream": "VAS"})
    run = waiting_run(app, now, FakeProc(), "VAS")
    now[0] += datetime.timedelta(seconds=5)
    app.poll_procs()
    assert run["state"] == "waiting"            # still looking for the VAS stream
    run["found"], run["looked"] = True, True    # what look_for_stream sets once the stream is online
    app.poll_procs()
    assert run["state"] == "started" and handoff.read_json(tmp_path / "runner.json")["run"]["id"] == "restvas-1"
    assert "WARNING" not in app.session.txt_path.read_text(encoding="utf-8")


def test_stream_never_online_records_anyway_with_a_warning(tmp_path, monkeypatch):
    app, now = fake_app(tmp_path, monkeypatch, {"recording": "Rest + VAS", "control": "while_running",
                                                "wait_for_stream": "VAS"})
    run = waiting_run(app, now, FakeProc(), "VAS")
    monkeypatch.setattr(sr, "find_stream", lambda name, timeout: False)
    sr.look_for_stream(run, timeout=0)
    app.poll_procs()
    assert run["state"] == "started"
    assert "PHYSIO   [restvas] WARNING: the VAS stream was not online within 10 s (not found): recording started " \
           "anyway" in app.session.txt_path.read_text(encoding="utf-8")
    run2 = {"stream": "VAS"}
    monkeypatch.setattr(sr, "find_stream", lambda name, timeout: 1 / 0)
    sr.look_for_stream(run2, timeout=0)
    assert run2["looked"] and run2["found"] is False and "could not look for it" in run2["error"]


# ---- the full-battery protocol

def test_full_battery_passes_every_value_and_types_nothing():
    p = sr.load_protocol("full-battery")
    by_id = {s["id"]: s for s in p["steps"]}
    assert p["counterbalance"] == {"steps": ["hrd", "rrst"], "rule": "participant_parity"}
    assert p["language"] == "english"
    for sid in ("rest-vas", "pvt1", "pvt2", "pvt3", "effort", "hrd", "rrst"):
        assert by_id[sid]["type_into_task"] == [] and sr.passes_values(by_id[sid]), sid
        assert by_id[sid]["physio"] is not None, sid
    hrd = sr.filled_launch(by_id["hrd"]["launch"], VALUES)
    assert hrd == {"command": ["C:\\cannabodies\\cardioception\\.venv\\Scripts\\pythonw.exe", "hrd_launcher.py",
                               "--participant", "0007", "--session", "1", "--signal", "plux", "--language", "english",
                               "--response", "mouse"], "cwd": "C:\\cannabodies\\cardioception"}
    rrst = sr.filled_launch(by_id["rrst"]["launch"], VALUES)
    assert rrst["command"] == ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
                               "-File", "C:\\cannabodies\\launchers\\Start-RRST.ps1", "-Participant", "0007",
                               "-Session", "1", "-Language", "e", "-TaskVas", "Off"]
    assert rrst["returns"] == "started"   # Start-RRST.ps1 returns once MATLAB has started
    assert sr.filled_launch(by_id["effort"]["launch"], VALUES)["command"] == [
        "C:\\cannabodies\\effort-reward-dynamometer\\windows\\run_task.bat", "--participant", "0007", "--session", "1"]
    vas = sr.filled_launch(by_id["rest-vas"]["launch"], VALUES)
    assert vas == {"command": ["C:\\cannabodies\\plux-lsl\\.venv\\Scripts\\pythonw.exe", "vas_ratings.py",
                               "--participant", "0007", "--session", "1", "--set", "rest-body",
                               "--rest-seconds", "300"], "cwd": "C:\\cannabodies\\plux-lsl"}
    assert by_id["rest-vas"]["physio"] == {"recording": "Rest + VAS", "control": "while_running",
                                           "wait_for_stream": "VAS"}
    assert by_id["rest-vas"]["at"] == "+10\u201315 min"
    for n in (1, 2, 3):
        pvt = sr.filled_launch(by_id[f"pvt{n}"]["launch"], VALUES)
        assert pvt == {"command": ["C:\\cannabodies\\cardioception\\.venv\\Scripts\\pythonw.exe", "pvt.py",
                                   "--participant", "0007", "--session", "1", "--version", "3", "--label", f"pvt{n}",
                                   "--data-dir", "C:\\cannabodies\\plux-lsl\\data"], "cwd": "C:\\cannabodies\\pvt"}
        assert by_id[f"pvt{n}"]["physio"] == {"recording": f"PVT {n}", "control": "while_running",
                                              "wait_for_stream": "PVT"}
    assert {s["physio"]["recording"] for s in p["steps"] if s["physio"] and s["physio"]["control"] == "task"} == \
        {"HRD", "RRST", "Effort task (dynamometer)"}


def test_full_battery_schedule():
    p = sr.load_protocol("full-battery")
    assert [s["id"] for s in p["steps"] if s["time_zero"]] == ["administration"]
    assert [s["id"] for s in p["steps"]] == [
        "tests", "samples-pre", "administration", "samples-10", "rest-vas", "pvt1", "effort", "samples-60", "hrd",
        "samples-110", "rrst", "pvt2", "samples-155", "relaxation", "samples-175", "pvt3", "departure"]
    info = [s["id"] for s in p["steps"] if s["kind"] == "info"]
    assert info == ["tests", "samples-pre", "administration", "samples-10", "samples-60", "samples-110",
                    "samples-155", "relaxation", "samples-175", "departure"]
    ats = [sr.at_minutes(s["at"]) for s in p["steps"] if sr.at_minutes(s["at"]) is not None]
    assert ats == sorted(ats) and ats[0] == -60 and ats[-1] == 175
    by_id = {s["id"]: s for s in p["steps"]}
    assert (by_id["hrd"]["at"], by_id["rrst"]["at"], by_id["pvt2"]["at"]) == ("after effort", "after task A",
                                                                             "after task B")
    assert "Blinding done" in by_id["samples-175"]["prompts"] and "Blood: inflammatory cytokines" in by_id["samples-175"]["prompts"]
    even = sr.apply_counterbalance(p, *sr.counterbalance_order(p["counterbalance"], dict(WHO, participant="0008")))
    assert [(s["id"], s["at"]) for s in even["steps"] if s["id"] in ("hrd", "rrst")] == [("rrst", "after effort"),
                                                                                       ("hrd", "after task A")]
    for s in p["steps"]:   # nobody is told to type a value that is now passed in
        assert "fill in its dialog" not in s["instructions"].lower() and "type the values" not in s["instructions"].lower()


# ---- the recorder pill and the demo's recorder simulation

def test_recorder_pill_says_it_in_a_few_words():
    fresh = {"session_id": "s1", "applied_seq": 3, "text": "Participant 0007, Session 1, Recording HRD. Checking ...",
             "note": None}
    assert sr.recorder_pill(None, False, "s1", 3) [:2] == ("Recorder: not answering — is it open?", "bad")
    assert sr.recorder_pill(fresh, False, "s1", 3)[1] == "bad"                     # an old status file
    assert sr.recorder_pill(fresh, True, "s1", 4)[:2] == ("Recorder: picking up the values ...", "wait")
    assert sr.recorder_pill(fresh, True, "other", 3)[1] == "wait"                  # another session's values
    assert sr.recorder_pill(fresh, True, "s1", 3) == ("Recorder: has the values", "ok", fresh["text"])
    note = dict(fresh, note="The Session Runner asks to start RRST: click 1 Check signals")
    text, level, detail = sr.recorder_pill(note, True, "s1", 3)
    assert (text, level) == ("Recorder: needs you", "wait") and detail.startswith("The Session Runner asks")
    assert sr.recorder_pill(fresh, True, "s1", 3, link_error="disk full")[:2] == ("Recorder: values NOT sent", "bad")
    for pill in (sr.recorder_pill(None, False, "s1", 3), sr.recorder_pill(fresh, True, "s1", 3)):
        assert len(pill[0]) <= 40


def test_demo_simulates_the_recorder_and_says_what_a_real_session_does():
    full = {s["id"]: s for s in sr.load_protocol("full-battery", demo=True)["steps"]}
    who = {"participant": "0007", "session": "1"}
    assert sr.physio_note(full["hrd"], who, demo=True) == (
        "Real session: the Physio Recorder fills in 0007 / 1 / HRD and starts recording when HRD starts.")
    assert sr.physio_note(full["hrd"], who) == "The Physio Recorder fills in 0007 / 1 / HRD and starts recording " \
                                               "when HRD starts."
    assert "until the program closes" in sr.physio_note(full["pvt1"], who, demo=True)
    assert "until the program closes" in sr.physio_note(full["rest-vas"], who, demo=True)
    assert "when the task starts" in sr.physio_note(full["effort"], who)
    assert sr.physio_note(full["samples-10"], who, demo=True) is None
    rest = sr.load_protocol("physio-hrd-rrst")["steps"][0]
    assert "starts recording at Start; it stops when its time is up" in sr.physio_note(rest, who)
    assert sr.demo_pill(None) == ("Recorder (demo): has the values", "ok")
    assert sr.demo_pill(full["hrd"], sr.NOT_STARTED) == ("Recorder (demo): has the values", "ok")
    assert sr.demo_pill(full["hrd"], sr.STARTED, running=True) == ("Recorder (demo): recording HRD", "ok")
    assert sr.demo_pill(full["hrd"], sr.STARTED, running=False)[0] == "Recorder (demo): has the values"
    assert sr.demo_pill(full["pvt1"], sr.STARTED, running=True)[0] == "Recorder (demo): recording PVT 1"

