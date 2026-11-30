"""Session Runner start screen options: the heart signal for HRD (ECG from PLUX, or the Nonin pulse oximeter) and
recording physiology in Tutorials only (off by default)."""
import json
import types

import pytest

import session_runner as sr
from session_runner import ProtocolError

WHO = {"initials": "JD", "participant": "0007", "session": "1"}
VALUES = sr.token_values(WHO, "english")
CMD = {"command": ["C:/x/python.exe", "task.py", "--participant", "{participant}", "--session", "{session}",
                   "--signal", "plux"]}
NONIN = ["--signal", "nonin"]
HRD_VARIANTS = {"test": ["--test-trials", "5"], "tutorial_only": ["--tutorial-only"],
                "tutorial_full": ["--tutorial", "full"], "tutorial_reminder": ["--tutorial", "reminder"],
                "tutorial_off": ["--tutorial", "off"], "signal_nonin": NONIN}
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


def battery(tmp_path, **top):
    """A rest recording, HRD (with the Nonin variant) and RRST (without), the Physio Recorder on every one."""
    top.setdefault("devices", ["physio_recorder", "rrst_teensy"])
    return protocol(tmp_path, [
        step("rest", physio={"recording": "Rest - baseline", "control": "start"}),
        step("hrd", launch=dict(CMD), variants=HRD_VARIANTS, tutorial={"1": "full", "default": "reminder"},
             physio={"recording": "HRD"},
             after={"command": ["x.exe"], "physio": {"recording": "Post-task ratings HRD",
                                                     "control": "while_running"}}),
        step("rrst", launch=dict(CMD), variants=RRST_VARIANTS, tutorial="reminder", physio={"recording": "RRST"}),
    ], **top)


# ---- schema: "signal_nonin" is a variant like the others

def test_signal_nonin_is_a_variant_key_and_is_kept(tmp_path):
    assert "signal_nonin" in sr.VARIANT_KEYS
    by_id = {s["id"]: s for s in battery(tmp_path)["steps"]}
    assert by_id["hrd"]["variants"]["signal_nonin"] == NONIN
    assert "signal_nonin" not in by_id["rrst"]["variants"]


def test_signal_nonin_is_validated_like_the_other_variants(tmp_path):
    text = problems_of(tmp_path, [
        step("a", launch=dict(CMD), variants={"signal_nonin": "--signal nonin"}),
        step("b", launch=dict(CMD), variants={"signal_nonin": ["--signal", "{participant}"]}),
        step("c", launch={"open": "C:/x.lnk"}, variants={"signal_nonin": NONIN}),
        step("d", launch=dict(CMD), variants={"signal_oximeter": NONIN}),
    ])
    for expected in ('step 1 (a): variant "signal_nonin" must be a list of texts',
                     'step 2 (b): variant "signal_nonin" is added as written',
                     'step 3 (c): "variants" work only with a "command" launch',
                     "step 4 (d): unknown variant 'signal_oximeter'"):
        assert expected in text, expected


def test_a_step_uses_the_heart_signal_choice_only_with_a_nonin_variant(tmp_path):
    p = battery(tmp_path)
    assert sr.uses_heart_signal(p)
    assert not sr.uses_heart_signal(protocol(tmp_path, [step("rrst", launch=dict(CMD), variants=RRST_VARIANTS)]))


# ---- the arguments appended: mode x heart signal

@pytest.mark.parametrize("mode, session, plux_args", [
    ("real", "1", ["--tutorial", "full"]),
    ("real", "2", ["--tutorial", "reminder"]),
    ("test", "901", ["--test-trials", "5"]),
    ("tutorial_only", "0", ["--tutorial-only"]),
])
def test_nonin_appends_its_variant_after_the_modes_in_every_mode(tmp_path, mode, session, plux_args):
    by_id = {s["id"]: s for s in battery(tmp_path)["steps"]}
    assert sr.step_args(by_id["hrd"], mode, session) == plux_args                 # the default: ECG (PLUX)
    assert sr.step_args(by_id["hrd"], mode, session, "plux") == plux_args
    assert sr.step_args(by_id["hrd"], mode, session, "nonin") == plux_args + NONIN
    assert sr.step_args(by_id["rrst"], mode, session, "nonin") == sr.step_args(by_id["rrst"], mode, session)
    assert sr.launch_args(by_id["hrd"], mode, session, demo=True, signal="nonin") == []   # Notepad: nothing
    assert sr.launch_args(by_id["hrd"], mode, session, signal="nonin") == plux_args + NONIN


def test_nonin_variant_goes_after_the_filled_in_command(tmp_path):
    hrd = {s["id"]: s for s in battery(tmp_path)["steps"]}["hrd"]
    out = sr.filled_launch(hrd["launch"], VALUES, sr.step_args(hrd, "tutorial_only", "0", "nonin"))
    assert out["command"][-5:] == ["--signal", "plux", "--tutorial-only", "--signal", "nonin"]


def test_unknown_signal_is_a_programming_error(tmp_path):
    hrd = {s["id"]: s for s in battery(tmp_path)["steps"]}["hrd"]
    with pytest.raises(ValueError):
        sr.step_args(hrd, "real", "1", "ppg")


# ---- the defaults: Nonin preselected in Tutorials only, until the RA picks one

def test_heart_signal_follows_the_mode_until_the_ra_picks_one():
    assert sr.HEART_SIGNALS == ("plux", "nonin")
    assert [sr.HEART_SIGNAL_LABELS[s] for s in sr.HEART_SIGNALS] == ["ECG (PLUX)", "Pulse oximeter (Nonin)"]
    assert sr.heart_signal_for_mode("real") == "plux"
    assert sr.heart_signal_for_mode("test") == "plux"
    assert sr.heart_signal_for_mode("tutorial_only") == "nonin"
    for mode in sr.MODES:   # the RA's own pick stays, whatever the mode
        assert sr.heart_signal_for_mode(mode, picked="plux") == "plux"
        assert sr.heart_signal_for_mode(mode, picked="nonin") == "nonin"


def test_physiology_is_optional_only_in_tutorials_only():
    assert sr.physio_on("real", False) and sr.physio_on("real", True)
    assert sr.physio_on("test", False) and sr.physio_on("test", True)
    assert not sr.physio_on("tutorial_only", False)
    assert sr.physio_on("tutorial_only", True)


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


def fake_start_app(tmp_path, mode="real"):
    """The start screen's mode and heart signal logic without a window."""
    app = types.SimpleNamespace(mode_var=Var(mode), protocol_var=Var(""), vars=[Var(), Var(), Var()],
                                entries=[Entry(), Entry(), Entry()], auto_filled={}, start_msg=None,
                                signal_var=Var("plux"), signal_picked=None, physio_var=Var(False), tick_shown=[])
    app.cached_protocol = lambda name: None
    app.default_log_dir = tmp_path / "logs"
    app.show_physio_tick = lambda shown: app.tick_shown.append(shown)
    for name in ("apply_mode", "start_log_dir", "pick_signal"):
        setattr(app, name, getattr(sr.App, name).__get__(app))
    return app


def choose(app, mode):
    app.mode_var.set(mode)
    app.apply_mode()
    return app.signal_var.get()


def test_tutorials_only_preselects_nonin_and_other_modes_restore_ecg(tmp_path):
    app = fake_start_app(tmp_path)
    assert choose(app, "real") == "plux"
    assert choose(app, "tutorial_only") == "nonin"
    assert choose(app, "test") == "plux"
    assert choose(app, "tutorial_only") == "nonin"
    assert choose(app, "real") == "plux"


def test_the_ras_explicit_pick_is_kept_through_mode_changes(tmp_path):
    app = fake_start_app(tmp_path)
    choose(app, "tutorial_only")
    app.signal_var.set("plux")      # the RA clicks ECG (PLUX) in Tutorials only
    app.pick_signal()
    assert choose(app, "real") == "plux" and choose(app, "tutorial_only") == "plux"
    app = fake_start_app(tmp_path)
    app.signal_var.set("nonin")     # the RA clicks Nonin in a real session
    app.pick_signal()
    assert choose(app, "test") == "nonin" and choose(app, "tutorial_only") == "nonin" and choose(app, "real") == "nonin"


def test_record_physiology_tick_is_shown_only_in_tutorials_only(tmp_path):
    app = fake_start_app(tmp_path)
    for mode in ("real", "tutorial_only", "test", "tutorial_only"):
        choose(app, mode)
    assert app.tick_shown == [False, True, False, True]
    assert app.physio_var.get() is False   # off by default


# ---- the session plan: heart signal and physiology

def test_plan_keeps_physio_outside_tutorials_only_whatever_the_tick(tmp_path):
    p = battery(tmp_path, counterbalance={"steps": ["hrd", "rrst"], "rule": "participant_parity"})
    for mode, fields in (("real", ("JD", "0007", "1")), ("test", ("JD", "9999", "901"))):
        plan, _, _ = sr.session_plan(p, fields, mode, record_physio=False)
        assert plan["physio"] is True and plan["devices"] == ["physio_recorder", "rrst_teensy"]
        assert [s["physio"]["recording"] for s in plan["steps"]] == ["Rest - baseline", "HRD", "RRST"]
        assert plan["heart_signal"] == "plux"


def test_tutorials_only_without_physiology_sends_nothing_and_needs_no_recorder(tmp_path):
    plan, _, _ = sr.session_plan(battery(tmp_path), ("JD", "0007", "0"), "tutorial_only", heart_signal="nonin")
    assert plan["physio"] is False and plan["heart_signal"] == "nonin"
    assert [s["id"] for s in plan["steps"]] == ["hrd", "rrst"]
    assert all(s["physio"] is None for s in plan["steps"])            # no hand-off, no recording requests
    assert all(s["after"] is None for s in plan["steps"])
    assert [s["physio_off"] for s in plan["steps"]] == [True, True]  # the step screens say "not recorded"
    assert plan["devices"] == ["rrst_teensy"]                         # the device check skips the recorder


def test_tutorials_only_with_physiology_ticked_is_as_today(tmp_path):
    plan, _, _ = sr.session_plan(battery(tmp_path), ("JD", "0007", "0"), "tutorial_only", record_physio=True)
    assert plan["physio"] is True and plan["devices"] == ["physio_recorder", "rrst_teensy"]
    assert [s["physio"]["recording"] for s in plan["steps"]] == ["HRD", "RRST"]
    assert not any(s.get("physio_off") for s in plan["steps"])


def test_without_physio_strips_after_recordings_too(tmp_path):
    p = sr.without_physio(battery(tmp_path))
    hrd = {s["id"]: s for s in p["steps"]}["hrd"]
    assert hrd["physio"] is None and hrd["after"]["physio"] is None and hrd["after"]["command"] == ["x.exe"]
    assert {s["id"]: s for s in battery(tmp_path)["steps"]}["hrd"]["physio"] == {   # the original is unchanged
        "recording": "HRD", "control": "task", "wait_for_stream": None}


def test_no_heart_signal_in_a_plan_without_a_step_using_it(tmp_path):
    p = protocol(tmp_path, [step("rrst", launch=dict(CMD), variants=RRST_VARIANTS)])
    plan, _, _ = sr.session_plan(p, ("JD", "0007", "0"), "tutorial_only", heart_signal="nonin")
    assert plan["heart_signal"] is None


def test_unknown_heart_signal_in_the_plan_is_a_programming_error(tmp_path):
    with pytest.raises(ValueError):
        sr.session_plan(battery(tmp_path), ("JD", "0007", "1"), "real", heart_signal="ppg")


# ---- the session log

def log_of(s):
    return s.txt_path.read_text(encoding="utf-8"), json.loads(s.json_path.read_text(encoding="utf-8"))


def test_log_records_nonin_and_physiology_off(tmp_path):
    plan, who, _ = sr.session_plan(battery(tmp_path), ("JD", "0007", "0"), "tutorial_only", heart_signal="nonin")
    text, data = log_of(sr.Session(plan, who, mode="tutorial_only"))
    lines = text.splitlines()
    assert "mode tutorial_only (TUTORIALS ONLY); heart signal nonin" in lines[0]
    assert lines[1].endswith("PHYSIO   off (tutorials only)")
    assert data["heart_signal"] == "nonin" and data["physio"] is False


def test_log_records_ecg_and_physiology_on(tmp_path):
    plan, who, _ = sr.session_plan(battery(tmp_path), ("JD", "0007", "1"), "real")
    text, data = log_of(sr.Session(plan, who))
    assert "mode real; heart signal plux" in text.splitlines()[0]
    assert "PHYSIO   off" not in text
    assert data["heart_signal"] == "plux" and data["physio"] is True


def test_log_without_a_heart_signal_step(tmp_path):
    p = protocol(tmp_path, [step("rrst", launch=dict(CMD), variants=RRST_VARIANTS)])
    plan, who, _ = sr.session_plan(p, ("JD", "0007", "1"), "real")
    text, data = log_of(sr.Session(plan, who))
    assert "heart signal" not in text and data["heart_signal"] is None


# ---- the App: Start passes the signal, physio off talks to no recorder

def fake_runner(tmp_path, monkeypatch, mode, fields, signal="plux", record_physio=False, protocol_file=None):
    """start_next and step_start without a window; RunnerLink and start_launch recorded, never real."""
    path = protocol_file or tmp_path / "battery.json"
    if protocol_file is None:
        raw = {"name": "Battery", "log_dir": str(tmp_path / "logs"), "devices": ["physio_recorder"], "steps": [
            step("hrd", launch=dict(CMD), variants=HRD_VARIANTS, tutorial="reminder", physio={"recording": "HRD"})]}
        path.write_text(json.dumps(raw), encoding="utf-8")
    links, launched = [], []

    class Link:
        def __init__(self, *args, **kw):
            links.append(args)
            self.error, self.data = None, {"seq": 0}

        def values(self, *args, **kw):
            links.append(("values",) + args)

    monkeypatch.setattr(sr.handoff, "RunnerLink", Link)
    monkeypatch.setattr("tkinter.messagebox.askyesno", lambda *a, **k: True)
    monkeypatch.setattr(sr, "start_launch", lambda launch, values, extra=(): launched.append(list(extra)) or None)
    app = types.SimpleNamespace(protocol_var=Var(str(path)), vars=[Var(v) for v in fields], mode_var=Var(mode),
                                order_choice=Var(-1), signal_var=Var(signal), physio_var=Var(record_physio),
                                start_msg=types.SimpleNamespace(config=lambda text: pytest.fail(text)),
                                root=types.SimpleNamespace(unbind=lambda key: None), args=types.SimpleNamespace(demo=False),
                                link=None, procs={}, open_runs={}, index=0, body=types.SimpleNamespace(focus_set=lambda: None))
    app.show_devices = lambda: None
    app.apply_mode = lambda: None
    app.update_step_buttons = lambda: None
    app.values = lambda: sr.token_values(app.session.who)
    for name in ("start_next", "step_start", "recorder_view", "stop_open_runs"):
        setattr(app, name, getattr(sr.App, name).__get__(app))
    return app, links, launched


def test_tutorials_only_physio_off_hands_nothing_to_the_recorder(tmp_path, monkeypatch):
    app, links, launched = fake_runner(tmp_path, monkeypatch, "tutorial_only", ("JD", "0007", "0"), "nonin")
    app.start_next()
    assert app.link is None and links == []
    assert app.recorder_view() is None             # no recorder pill
    app.step_start()
    assert links == [] and launched == [["--tutorial-only", "--signal", "nonin"]]
    text = app.session.txt_path.read_text(encoding="utf-8")
    assert "START    [hrd] attempt 1; added: --tutorial-only --signal nonin" in text
    assert "sent to the Physio Recorder" not in text


def test_tutorials_only_physio_ticked_hands_over_as_today(tmp_path, monkeypatch):
    app, links, launched = fake_runner(tmp_path, monkeypatch, "tutorial_only", ("JD", "0007", "0"), "nonin",
                                       record_physio=True)
    app.start_next()
    assert app.link is not None and links[0][1:] == ("0007", "0")
    app.step_start()
    assert ("values", "hrd", "HRD", "HRD") in links   # the recorder gets the recording before HRD opens


def test_real_session_ignores_the_physio_tick(tmp_path, monkeypatch):
    app, links, launched = fake_runner(tmp_path, monkeypatch, "real", ("JD", "0007", "1"), record_physio=False)
    app.start_next()
    assert app.link is not None and app.protocol["physio"] is True
    app.step_start()
    assert launched == [["--tutorial", "reminder"]]


# ---- the step screen's lines

def test_step_screen_says_hrd_reads_the_nonin(tmp_path):
    by_id = {s["id"]: s for s in battery(tmp_path)["steps"]}
    assert sr.heart_signal_note(by_id["hrd"], "nonin") == "HRD reads the pulse from the Nonin finger clip."
    assert sr.heart_signal_note(by_id["hrd"], "plux") is None
    assert sr.heart_signal_note(by_id["hrd"], None) is None
    assert sr.heart_signal_note(by_id["rrst"], "nonin") is None
    assert sr.args_note(sr.step_args(by_id["hrd"], "real", "2", "nonin")) == \
        "Added to the command: --tutorial reminder --signal nonin"


def test_step_screen_says_physiology_is_not_recorded(tmp_path):
    plan, who, _ = sr.session_plan(battery(tmp_path), ("JD", "0007", "0"), "tutorial_only")
    hrd = plan["steps"][0]
    assert sr.physio_note(hrd, who) == sr.PHYSIO_OFF_NOTE
    assert sr.physio_note(hrd, who, demo=True) == sr.PHYSIO_OFF_NOTE
    assert "not recorded" in sr.PHYSIO_OFF_NOTE
    on, _, _ = sr.session_plan(battery(tmp_path), ("JD", "0007", "0"), "tutorial_only", record_physio=True)
    assert "fills in 0007 / 0 / HRD" in sr.physio_note(on["steps"][0], who)


# ---- --check and the shipped protocols

def test_check_lists_the_nonin_variant(tmp_path, capsys):
    raw = {"name": "T", "log_dir": str(tmp_path / "logs"),
           "steps": [step("hrd", launch=dict(CMD), variants=HRD_VARIANTS, tutorial="reminder")]}
    path = tmp_path / "t.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    sr.main(["--check", str(path)])
    assert "tutorial_off --tutorial off | signal_nonin --signal nonin" in capsys.readouterr().out


SHIPPED_WITH_HRD = ("full-battery", "hrd-rrst", "physio-hrd-rrst")


@pytest.mark.parametrize("name", SHIPPED_WITH_HRD)
def test_shipped_hrd_steps_switch_to_nonin(name, capsys):
    p = sr.load_protocol(name)
    by_id = {s["id"]: s for s in p["steps"]}
    assert sr.uses_heart_signal(p)
    assert by_id["hrd"]["variants"]["signal_nonin"] == ["--signal", "nonin"]
    assert [sid for sid, s in by_id.items() if "signal_nonin" in s["variants"]] == ["hrd"]
    plan, _, _ = sr.session_plan(p, ("JD", "0007", "0"), "tutorial_only", heart_signal="nonin")
    hrd = next(s for s in plan["steps"] if s["id"] == "hrd")
    command = sr.filled_launch(hrd["launch"], VALUES, sr.step_args(hrd, "tutorial_only", "0", "nonin"))["command"]
    assert command[-3:] == ["--tutorial-only", "--signal", "nonin"]
    assert plan["devices"] == ["rrst_teensy", "sensorbridge"] and plan["physio"] is False
    sr.main(["--check", name])
    assert "signal_nonin --signal nonin" in capsys.readouterr().out


def test_shipped_rrst_only_has_no_heart_signal_row():
    assert not sr.uses_heart_signal(sr.load_protocol("rrst-only"))
