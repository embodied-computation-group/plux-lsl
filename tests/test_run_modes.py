"""Session Runner run modes (real session, short test, tutorials only) and per-step variants / tutorial levels."""
import json
import types

import pytest

import session_runner as sr
from session_runner import ProtocolError

WHO = {"initials": "JD", "participant": "0007", "session": "1"}
VALUES = sr.token_values(WHO, "english")
CMD = {"command": ["C:/x/python.exe", "task.py", "--participant", "{participant}", "--session", "{session}"]}
HRD_VARIANTS = {"test": ["--test-trials", "5"], "tutorial_only": ["--tutorial-only"],
                "tutorial_full": ["--tutorial", "full"], "tutorial_reminder": ["--tutorial", "reminder"],
                "tutorial_off": ["--tutorial", "off"]}
RRST_VARIANTS = {"test": ["-Trials", "4"], "tutorial_only": ["-TutorialOnly"], "tutorial_full": ["-Tutorial", "Full"],
                 "tutorial_reminder": ["-Tutorial", "Reminder"], "tutorial_off": []}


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


def mixed_protocol(tmp_path, **top):
    """A checklist step, a task with every variant, a task with a tutorial_only variant only, a plain task."""
    return protocol(tmp_path, [
        step("samples", kind="info", prompts=["Blood"]),
        step("hrd", launch=dict(CMD), variants=HRD_VARIANTS, tutorial={"1": "full", "default": "reminder"}),
        step("pvt1", launch=dict(CMD), variants={"test": ["--practice"], "tutorial_only": ["--practice"]}),
        step("rrst", launch=dict(CMD), variants=RRST_VARIANTS, tutorial="reminder"),
        step("effort", launch=dict(CMD)),
        step("rest", physio={"recording": "Rest - baseline", "control": "start"}),
    ], **top)


# ---- start screen: the three fields per mode

def test_modes_and_their_tags():
    assert sr.MODES == ("real", "test", "tutorial_only")
    assert [sr.MODE_LABELS[m] for m in sr.MODES] == ["Real session", "Short test", "Tutorials only"]
    assert sr.MODE_TAGS == {"test": "TEST RUN", "tutorial_only": "TUTORIALS ONLY"}


def test_real_mode_keeps_todays_session_rule():
    assert sr.validate_start("JD", "0007", "1", digits_only=True, mode="real")[1] == []
    for bad in ("0", "901", "01"):
        problems = sr.validate_start("JD", "0007", bad, digits_only=True, mode="real")[1]
        assert len(problems) == 1 and problems[0].startswith("Session"), bad


def test_short_test_is_participant_9999_and_a_9nn_session():
    assert sr.validate_start("jd", "9999", "901", digits_only=True, mode="test") == (
        {"initials": "JD", "participant": "9999", "session": "901"}, [])
    assert sr.validate_start("JD", "9999", "999", digits_only=True, mode="test")[1] == []
    for bad in ("1", "900", "1000", "0", "91"):
        problems = sr.validate_start("JD", "9999", bad, digits_only=True, mode="test")[1]
        assert len(problems) == 1 and problems[0].startswith("Session"), bad
    problems = sr.validate_start("JD", "0007", "901", digits_only=True, mode="test")[1]
    assert len(problems) == 1 and problems[0].startswith("Participant")


def test_tutorials_only_is_session_0_with_a_typed_participant():
    assert sr.validate_start("JD", "0007", "0", digits_only=True, mode="tutorial_only")[1] == []
    for bad in ("1", "00", ""):
        problems = sr.validate_start("JD", "0007", bad, digits_only=True, mode="tutorial_only")[1]
        assert len(problems) == 1 and problems[0].startswith("Session"), bad
    problems = sr.validate_start("JD", "7", "0", digits_only=True, mode="tutorial_only")[1]
    assert problems == ["Participant: exactly 4 digits, e.g. 0007"]   # the participant rule is unchanged


def test_unknown_mode_is_a_programming_error():
    with pytest.raises(ValueError):
        sr.validate_start("JD", "0007", "1", mode="quick")


def touch(folder, *names):
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        (folder / name).write_text("x", encoding="utf-8")


def test_test_session_number_is_one_above_the_highest_used(tmp_path):
    logs = tmp_path / "logs"
    assert sr.next_test_session(logs) == "901"            # no log folder yet
    touch(logs)
    assert sr.next_test_session(logs) == "901"            # empty
    touch(logs, "session-runner_sub-9999_ses-901_20261130-100000.txt",
          "session-runner_sub-9999_ses-907_20261130-110000.json",
          "session-runner_sub-0007_ses-1_20261130-120000.txt",       # a real session
          "session-runner_sub-9999_ses-1_20261130-120000.txt",       # not a test session number
          "session-runner_sub-19999_ses-950_20261130-120000.txt",    # another participant
          "session-runner_errors.txt")
    assert sr.next_test_session(logs) == "908"
    touch(logs, "session-runner_sub-9999_ses-910_20261130-130000_demo.txt")
    assert sr.next_test_session(logs) == "911"            # a demo run counts too (numbers are never reused)
    touch(logs, "session-runner_sub-9999_ses-999_20261130-140000.txt")
    assert sr.next_test_session(logs) is None              # 901-999 used up


def test_test_session_number_when_the_log_folder_is_a_file(tmp_path):
    (tmp_path / "logs").write_text("x")
    assert sr.next_test_session(tmp_path / "logs") == "901"


def test_fields_fixed_per_mode(tmp_path):
    logs = tmp_path / "logs"
    touch(logs, "session-runner_sub-9999_ses-902_20261130-100000.txt")
    assert sr.mode_fields("real", logs) == {"participant": None, "session": None}
    assert sr.mode_fields("test", logs) == {"participant": "9999", "session": "903"}
    assert sr.mode_fields("tutorial_only", logs) == {"participant": None, "session": "0"}


class Var:
    def __init__(self, value=""):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class Entry:
    def __init__(self):
        self.state = "normal"

    def config(self, state):
        self.state = state


def fake_start_app(tmp_path, mode="real", protocol_name=""):
    """The start screen's mode logic without a window."""
    app = types.SimpleNamespace(mode_var=Var(mode), protocol_var=Var(protocol_name), vars=[Var(), Var(), Var()],
                                entries=[Entry(), Entry(), Entry()], auto_filled={}, start_msg=None,
                                signal_var=Var("plux"), signal_picked=None, show_physio_tick=lambda shown: None)
    app.cached_protocol = lambda name: None
    app.default_log_dir = tmp_path / "logs"
    for name in ("apply_mode", "start_log_dir"):
        setattr(app, name, getattr(sr.App, name).__get__(app))
    return app


def test_choosing_a_mode_fills_and_locks_the_fixed_fields(tmp_path):
    touch(tmp_path / "logs", "session-runner_sub-9999_ses-904_20261130-100000.txt")
    app = fake_start_app(tmp_path)
    app.vars[1].set("0007")
    app.vars[2].set("2")
    app.mode_var.set("test")
    app.apply_mode()
    assert [v.get() for v in app.vars[1:]] == ["9999", "905"]
    assert [e.state for e in app.entries] == ["normal", "disabled", "disabled"]
    app.mode_var.set("tutorial_only")
    app.apply_mode()
    assert [v.get() for v in app.vars[1:]] == ["", "0"]          # 9999 was filled in by Short test: cleared
    assert [e.state for e in app.entries] == ["normal", "normal", "disabled"]
    app.vars[1].set("0012")
    app.mode_var.set("real")
    app.apply_mode()
    assert [v.get() for v in app.vars[1:]] == ["0012", ""]       # typed participant kept, the fixed 0 cleared
    assert [e.state for e in app.entries] == ["normal", "normal", "normal"]


def test_short_test_with_every_number_used_says_so(tmp_path):
    touch(tmp_path / "logs", "session-runner_sub-9999_ses-999_20261130-100000.txt")
    app = fake_start_app(tmp_path, mode="test")
    app.start_msg = types.SimpleNamespace(text="", config=lambda text: setattr(app.start_msg, "text", text))
    app.apply_mode()
    assert app.vars[2].get() == "" and "901-999" in app.start_msg.text


# ---- session plan: validation, counterbalance, the steps of the mode

def test_tutorials_only_shows_only_steps_with_a_tutorial_only_variant(tmp_path):
    p = mixed_protocol(tmp_path)
    q = sr.steps_for_mode(p, "tutorial_only")
    assert [s["id"] for s in q["steps"]] == ["hrd", "pvt1", "rrst"]   # checklist, effort and rest left out
    assert [s["id"] for s in p["steps"]] == ["samples", "hrd", "pvt1", "rrst", "effort", "rest"]   # unchanged
    assert sr.steps_for_mode(p, "real") is p and sr.steps_for_mode(p, "test") is p


def test_tutorials_only_without_any_tutorial_step_is_refused(tmp_path):
    p = protocol(tmp_path, [step("effort", launch=dict(CMD))])
    with pytest.raises(ValueError, match="no tutorial steps"):
        sr.steps_for_mode(p, "tutorial_only")


def test_session_plan_per_mode(tmp_path):
    cb = {"steps": ["hrd", "rrst"], "rule": "participant_parity"}
    p = mixed_protocol(tmp_path, counterbalance=cb, participant_digits_only=True)
    plan, who, order_line = sr.session_plan(p, ("jd", "0008", "0"), "tutorial_only")
    assert who == {"initials": "JD", "participant": "0008", "session": "0"}
    assert [s["id"] for s in plan["steps"]] == ["rrst", "pvt1", "hrd"]   # counterbalanced, then filtered
    assert "RRST first, then HRD" in order_line
    plan, who, _ = sr.session_plan(p, ("JD", "9999", "901"), "test")
    assert len(plan["steps"]) == 6 and who["session"] == "901"
    with pytest.raises(ValueError, match="Session"):
        sr.session_plan(p, ("JD", "0008", "0"), "real")


# ---- the arguments appended per mode and tutorial level

def test_real_session_appends_the_tutorial_level_of_this_session(tmp_path):
    by_id = {s["id"]: s for s in mixed_protocol(tmp_path)["steps"]}
    assert sr.step_args(by_id["hrd"], "real", "1") == ["--tutorial", "full"]        # {"1": "full", ...}
    assert sr.step_args(by_id["hrd"], "real", "2") == ["--tutorial", "reminder"]    # "default"
    assert sr.step_args(by_id["rrst"], "real", "3") == ["-Tutorial", "Reminder"]    # one level for every session
    assert sr.step_args(by_id["pvt1"], "real", "1") == []                           # no "tutorial": nothing
    assert sr.step_args(by_id["effort"], "real", "1") == []
    assert sr.step_args(by_id["samples"], "real", "1") == []


def test_tutorial_level_without_a_variant_appends_nothing(tmp_path):
    p = protocol(tmp_path, [step("rrst", launch=dict(CMD), variants=RRST_VARIANTS, tutorial="off"),
                            step("x", launch=dict(CMD), variants={"test": ["-t"]}, tutorial="full")])
    assert sr.tutorial_level(p["steps"][0], "1") == "off"
    assert sr.step_args(p["steps"][0], "real", "1") == []   # tutorial_off: []
    assert sr.step_args(p["steps"][1], "real", "1") == []   # no tutorial_full variant


def test_short_test_and_tutorials_only_append_their_variant(tmp_path):
    by_id = {s["id"]: s for s in mixed_protocol(tmp_path)["steps"]}
    assert sr.step_args(by_id["hrd"], "test", "901") == ["--test-trials", "5"]
    assert sr.step_args(by_id["pvt1"], "test", "901") == ["--practice"]
    assert sr.step_args(by_id["effort"], "test", "901") == []                       # runs unchanged
    assert sr.step_args(by_id["hrd"], "tutorial_only", "0") == ["--tutorial-only"]
    assert sr.step_args(by_id["rrst"], "tutorial_only", "0") == ["-TutorialOnly"]


def test_demo_appends_nothing(tmp_path):
    by_id = {s["id"]: s for s in mixed_protocol(tmp_path)["steps"]}
    assert sr.launch_args(by_id["hrd"], "test", "901", demo=True) == []
    assert sr.launch_args(by_id["hrd"], "test", "901", demo=False) == ["--test-trials", "5"]


def test_step_screen_lines_per_mode(tmp_path):
    by_id = {s["id"]: s for s in mixed_protocol(tmp_path)["steps"]}
    assert sr.mode_note(by_id["effort"], "test") == "No short version: runs full length."
    assert sr.mode_note(by_id["rest"], "test") == "No short version: runs full length."
    assert sr.mode_note(by_id["samples"], "test") is None                   # a checklist step
    assert sr.mode_note(by_id["hrd"], "test") is None
    assert sr.mode_note(by_id["effort"], "real") is None
    assert sr.args_note(["--tutorial", "reminder"]) == "Added to the command: --tutorial reminder"
    assert sr.args_note(["--tutorial", "reminder"], demo=True) == \
        "Real session adds to the command: --tutorial reminder"
    assert sr.args_note([]) is None


def test_extra_arguments_go_after_the_substituted_command():
    out = sr.filled_launch(CMD, VALUES, ["--tutorial", "reminder"])
    assert out["command"] == ["C:/x/python.exe", "task.py", "--participant", "0007", "--session", "1",
                              "--tutorial", "reminder"]
    assert CMD["command"][-1] == "{session}"                         # the protocol itself is not changed
    assert sr.filled_launch(CMD, VALUES) == sr.filled_launch(CMD, VALUES, [])
    with pytest.raises(ValueError):
        sr.filled_launch({"open": "C:/x.lnk"}, VALUES, ["--x"])


def test_start_launch_passes_the_extra_arguments(monkeypatch, tmp_path):
    exe = tmp_path / "python.exe"
    exe.write_text("x")
    seen = {}
    monkeypatch.setattr(sr.subprocess, "Popen", lambda cmd, cwd=None, creationflags=0: seen.update(cmd=cmd) or "P")
    assert sr.start_launch({"command": [str(exe), "--participant", "{participant}"]}, VALUES, ["-Trials", "4"]) == "P"
    assert seen["cmd"] == [str(exe), "--participant", "0007", "-Trials", "4"]


def fake_launch_app(tmp_path, monkeypatch, mode, session, demo=False):
    p = sr.steps_for_mode(mixed_protocol(tmp_path), mode)
    who = dict(WHO, session=session, participant="9999" if mode == "test" else "0007")
    s = sr.Session(p, who, mode=mode)
    app = types.SimpleNamespace(protocol=p, session=s, index=0, link=None, procs={}, mode=mode,
                                args=types.SimpleNamespace(demo=demo), body=types.SimpleNamespace(focus_set=lambda: 0))
    app.values = lambda: sr.token_values(s.who)
    app.update_step_buttons = lambda: None
    app.step_start = sr.App.step_start.__get__(app)
    launched = []
    monkeypatch.setattr(sr, "start_launch", lambda launch, values, extra=(): launched.append(list(extra)) or None)
    return app, launched


def test_start_button_launches_with_the_modes_arguments_and_logs_them(tmp_path, monkeypatch):
    app, launched = fake_launch_app(tmp_path, monkeypatch, "tutorial_only", "0")
    app.step_start()                                   # hrd, the first tutorial step
    assert launched == [["--tutorial-only"]]
    attempt = app.session.step("hrd")["attempts"][0]
    assert attempt["extra_args"] == ["--tutorial-only"]
    assert "START    [hrd] attempt 1; added: --tutorial-only" in app.session.txt_path.read_text(encoding="utf-8")


def test_demo_start_launches_notepad_without_arguments(tmp_path, monkeypatch):
    app, launched = fake_launch_app(tmp_path, monkeypatch, "test", "901", demo=True)
    app.index = 1                                      # hrd
    app.step_start()
    assert launched == [[]]
    assert app.session.step("hrd")["attempts"][0]["extra_args"] == []


# ---- the session log says the mode

def test_session_log_records_the_mode(tmp_path):
    p = mixed_protocol(tmp_path)
    s = sr.Session(p, dict(WHO, participant="9999", session="901"), mode="test")
    assert s.txt_path.name.startswith("session-runner_sub-9999_ses-901_")
    data = json.loads(s.json_path.read_text(encoding="utf-8"))
    assert data["mode"] == "test"
    assert "mode test (TEST RUN)" in s.txt_path.read_text(encoding="utf-8").splitlines()[0]
    assert sr.next_test_session(p["log_dir"]) == "902"   # this test session's own log moves the number on
    real = sr.Session(p, WHO)
    assert json.loads(real.json_path.read_text(encoding="utf-8"))["mode"] == "real"
    assert "mode real" in real.txt_path.read_text(encoding="utf-8")
    tut = sr.Session(sr.steps_for_mode(p, "tutorial_only"), dict(WHO, session="0"), mode="tutorial_only")
    assert [st["id"] for st in tut.steps] == ["hrd", "pvt1", "rrst"]
    assert json.loads(tut.json_path.read_text(encoding="utf-8"))["mode"] == "tutorial_only"


# ---- protocol validation

def test_variants_and_tutorial_are_kept_after_loading(tmp_path):
    by_id = {s["id"]: s for s in mixed_protocol(tmp_path)["steps"]}
    assert by_id["hrd"]["variants"] == HRD_VARIANTS
    assert by_id["hrd"]["tutorial"] == {"1": "full", "default": "reminder"}
    assert by_id["rrst"]["tutorial"] == {"default": "reminder"}
    assert by_id["effort"]["variants"] == {} and by_id["effort"]["tutorial"] is None


def test_variant_and_tutorial_errors(tmp_path):
    text = problems_of(tmp_path, [
        step("a", launch=dict(CMD), variants={"tutorial_short": ["-x"]}),
        step("b", launch=dict(CMD), variants={"test": "--test-trials 5"}),
        step("c", launch=dict(CMD), variants={"test": ["--n", 5]}),
        step("d", launch={"open": "C:/x.lnk"}, variants={"test": ["-x"]}),
        step("e", variants={"test": ["-x"]}),
        step("f", launch=dict(CMD), variants=["test"]),
        step("g", launch=dict(CMD), tutorial="short"),
        step("h", launch=dict(CMD), tutorial={"01": "full", "default": "off"}),
        step("i", launch=dict(CMD), tutorial={"1": "full"}),
        step("j", launch=dict(CMD), tutorial={"x": "full", "default": "loud"}),
        step("k", launch=dict(CMD), variants={"test": ["--participant", "{participant}"]}),
        step("l", kind="info", tutorial="full"),
    ])
    for expected in ("step 1 (a): unknown variant 'tutorial_short'",
                     'step 2 (b): variant "test" must be a list of texts',
                     'step 3 (c): variant "test" must be a list of texts',
                     'step 4 (d): "variants" work only with a "command" launch',
                     'step 5 (e): "variants" work only with a "command" launch',
                     'step 6 (f): "variants" must be an object',
                     'step 7 (g): "tutorial" must be',
                     "step 8 (h): \"tutorial\" key '01'",
                     'step 9 (i): "tutorial" needs a "default"',
                     "step 10 (j): \"tutorial\" key 'x'",
                     "step 10 (j): \"tutorial\" level 'loud'",
                     "step 11 (k): variant \"test\" is added as written",
                     'step 12 (l): "tutorial" works only with a "command" launch'):
        assert expected in text, expected


def test_empty_variant_list_is_allowed(tmp_path):
    p = protocol(tmp_path, [step("rrst", launch=dict(CMD), variants={"tutorial_off": []}, tutorial="off")])
    assert p["steps"][0]["variants"] == {"tutorial_off": []}


def test_demo_keeps_the_variants_but_launches_notepad(tmp_path):
    raw = {"name": "T", "log_dir": str(tmp_path / "logs"),
           "steps": [step("hrd", launch=dict(CMD), variants=HRD_VARIANTS, tutorial="reminder")]}
    (tmp_path / "t.json").write_text(json.dumps(raw), encoding="utf-8")
    p = sr.load_protocol("t", folder=tmp_path, root=tmp_path, demo=True)
    assert p["steps"][0]["launch"] == {"command": ["notepad.exe"]} and p["steps"][0]["variants"] == HRD_VARIANTS


# ---- --check

def test_check_lists_each_steps_variants(tmp_path, capsys):
    raw = {"name": "T", "log_dir": str(tmp_path / "logs"),
           "steps": [step("hrd", launch=dict(CMD), variants=HRD_VARIANTS, tutorial={"1": "full", "default": "reminder"}),
                     step("rrst", launch=dict(CMD), variants=RRST_VARIANTS, tutorial="reminder"),
                     step("effort", launch=dict(CMD))]}
    path = tmp_path / "t.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    sr.main(["--check", str(path)])
    out = capsys.readouterr().out
    assert ("        variants: test --test-trials 5 | tutorial_only --tutorial-only | tutorial_full --tutorial full | "
            "tutorial_reminder --tutorial reminder | tutorial_off --tutorial off") in out
    assert "        tutorial: session 1 full, other sessions reminder" in out
    assert "tutorial_off (nothing)" in out and "        tutorial: reminder" in out
    effort = out.split("effort:")[1]
    assert "variants" not in effort and "        Short test: no short version, runs full length" in effort
    assert "Short test" not in out.split("effort:")[0]   # hrd and rrst have a short version


# ---- the shipped protocols

SHIPPED_HRD = dict(HRD_VARIANTS, signal_nonin=["--signal", "nonin"])
SHIPPED_RRST = dict(RRST_VARIANTS)


def test_shipped_hrd_and_rrst_variants():
    for name in ("full-battery", "hrd-rrst", "physio-hrd-rrst", "rrst-only"):
        by_id = {s["id"]: s for s in sr.load_protocol(name)["steps"]}
        if "hrd" in by_id:
            assert by_id["hrd"]["variants"] == SHIPPED_HRD, name
            assert by_id["hrd"]["tutorial"] == {"default": "reminder"}, name
        assert by_id["rrst"]["variants"] == SHIPPED_RRST, name
        assert by_id["rrst"]["tutorial"] == {"default": "reminder"}, name
        for sid, s in by_id.items():
            if sid not in ("hrd", "rrst", "rest-vas", "pvt1", "pvt2", "pvt3"):
                assert s["variants"] == {} and s["tutorial"] is None, (name, sid)


def test_shipped_full_battery_other_variants():
    by_id = {s["id"]: s for s in sr.load_protocol("full-battery")["steps"]}
    assert by_id["rest-vas"]["variants"] == {"test": ["--rest-seconds", "10"]}
    assert by_id["pvt1"]["variants"] == {"test": ["--practice"], "tutorial_only": ["--practice"]}
    assert by_id["pvt2"]["variants"] == {"test": ["--practice"]} == by_id["pvt3"]["variants"]
    assert by_id["effort"]["variants"] == {}
    for sid in ("rest-vas", "pvt1", "pvt2", "pvt3", "effort"):
        assert by_id[sid]["tutorial"] is None, sid
    # rest-vas in a short test: --rest-seconds 300 then 10 (argparse takes the last value)
    vas = sr.filled_launch(by_id["rest-vas"]["launch"], VALUES, sr.step_args(by_id["rest-vas"], "test", "901"))
    assert vas["command"][-4:] == ["--rest-seconds", "300", "--rest-seconds", "10"]


def test_shipped_full_battery_tutorials_only_day():
    p = sr.load_protocol("full-battery")
    plan, who, _ = sr.session_plan(p, ("JD", "0007", "0"), "tutorial_only")
    assert [s["id"] for s in plan["steps"]] == ["pvt1", "hrd", "rrst"]   # participant 0007 is odd: HRD first
    assert [sr.step_args(s, "tutorial_only", "0") for s in plan["steps"]] == [["--practice"], ["--tutorial-only"],
                                                                          ["-TutorialOnly"]]


def test_shipped_protocols_real_and_test_arguments():
    by_id = {s["id"]: s for s in sr.load_protocol("hrd-rrst")["steps"]}
    hrd = sr.filled_launch(by_id["hrd"]["launch"], VALUES, sr.step_args(by_id["hrd"], "real", "1"))
    assert hrd["command"][-2:] == ["--tutorial", "reminder"]
    rrst = sr.filled_launch(by_id["rrst"]["launch"], VALUES, sr.step_args(by_id["rrst"], "test", "901"))
    assert rrst["command"][-6:] == ["-Language", "e", "-TaskVas", "Off", "-Trials", "4"]  # RRST takes even trial counts only
