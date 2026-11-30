"""Session Runner -> Physio Recorder hand-off (handoff.py): the files and the recorder's decisions."""
import datetime
import json

import handoff
import physio_app
from handoff import RecorderLink, RunnerLink

T0 = datetime.datetime(2026, 12, 1, 9, 0, 0)


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t

    def add(self, seconds):
        self.t += datetime.timedelta(seconds=seconds)
        return self.t


def runner(tmp_path, clock):
    return RunnerLink("session-runner_sub-0007_ses-1_x", "0007", "1", path=tmp_path / "runner.json", now=clock)


def test_recording_names_match_the_recorders_presets():
    assert set(handoff.RECORDINGS) == set(physio_app.PRESETS)
    for name, kind in handoff.RECORDINGS.items():
        p = physio_app.PRESETS[name]
        expected = "timed" if p["minutes"] is not None else "task" if p["markers"] else "untimed"
        assert kind == expected, name
    assert physio_app.PRESETS["Rest + VAS"]["minutes"] is None and "Rest - 5 min" not in physio_app.PRESETS
    assert physio_app.PRESETS["Rest - baseline"]["minutes"] == physio_app.PRESETS["Rest - peak"]["minutes"] == 15


def test_runner_file_is_written_atomically_and_seq_only_grows_on_change(tmp_path):
    clock = Clock()
    link = runner(tmp_path, clock)
    assert link.values() == 1
    data = json.loads((tmp_path / "runner.json").read_text(encoding="utf-8"))
    assert (data["participant"], data["session"], data["recording"], data["ended"]) == ("0007", "1", None, False)
    assert link.values("hrd", "HRD", "HRD") == 2
    assert link.values("hrd", "HRD", "HRD") == 2          # the same step screen redrawn: no new seq
    assert link.values("hrd", "HRD", "HRD", force=True) == 3   # Start pressed: sent again
    link.start_run("rest-1", "rest", "Rest", "Rest - peak")
    link.stop_run("rest-1")
    link.stop_run("rest-1")
    data = handoff.read_json(tmp_path / "runner.json")
    assert data["seq"] == 4 and data["run"]["id"] == "rest-1" and data["stop"] == ["rest-1"]
    assert data["run"]["requested"] == T0.isoformat()
    link.end()
    assert handoff.read_json(tmp_path / "runner.json")["ended"] is True
    assert not list(tmp_path.glob("*.tmp"))


def test_unwritable_runner_file_is_an_error_not_a_crash(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    link = RunnerLink("s", "0007", "1", path=blocker / "runner.json", now=Clock())
    link.values()
    assert link.error.startswith("could not write")


def test_no_file_old_file_or_ended_session_changes_nothing(tmp_path):
    clock = Clock()
    rec = RecorderLink(T0)
    assert rec.decide(None, T0, "idle").fill is None
    assert rec.decide(handoff.read_json(tmp_path / "missing.json"), T0, "idle").fill is None
    (tmp_path / "bad.json").write_text("{half a fi", encoding="utf-8")
    assert handoff.read_json(tmp_path / "bad.json") is None
    link = runner(tmp_path, clock)
    link.values()
    data = handoff.read_json(tmp_path / "runner.json")
    assert rec.decide(data, T0 + datetime.timedelta(hours=9), "idle").fill is None   # yesterday's runner
    link.end()
    assert rec.decide(handoff.read_json(tmp_path / "runner.json"), T0, "idle").fill is None
    bad = dict(data, participant="00 7")
    assert rec.decide(bad, T0, "idle").fill is None


def test_values_are_filled_in_once_and_never_during_a_recording(tmp_path):
    clock = Clock()
    link, rec = runner(tmp_path, clock), RecorderLink(T0)
    link.values("hrd", "HRD (heart rate discrimination)", "HRD")
    data = handoff.read_json(link.path)
    for state in ("starting", "recording", "saving"):
        d = rec.decide(data, T0, state)
        assert d.fill is None and "once this recording has been saved" in d.note
    d = rec.decide(data, T0, "checking")
    assert d.fill == {"participant": "0007", "session": "1", "recording": "HRD",
                      "step_title": "HRD (heart rate discrimination)"}
    assert rec.decide(data, T0, "checking").fill is None      # once: the RA's own edits stay
    status = rec.status(data, T0, "Participant 0007 ...")
    assert status["applied_seq"] == data["seq"] and status["session_id"] == data["session_id"]
    link.values("rrst", "RRST", "RRST")
    assert rec.decide(handoff.read_json(link.path), T0, "idle").fill["recording"] == "RRST"


def test_unknown_recording_type_leaves_the_recorders_choice(tmp_path):
    link, rec = runner(tmp_path, Clock()), RecorderLink(T0)
    link.values("x", "X", "Something new")
    assert rec.decide(handoff.read_json(link.path), T0, "idle").fill["recording"] is None


def test_a_run_starts_once_when_checking(tmp_path):
    clock = Clock(T0 + datetime.timedelta(seconds=30))
    link, rec = runner(tmp_path, clock), RecorderLink(T0)
    link.start_run("rest-1", "rest", "Resting physiology", "Rest + VAS")
    data = handoff.read_json(link.path)
    d = rec.decide(data, clock.add(1), "idle")
    assert d.start is None and "click 1 Check signals" in d.note and d.fill is not None
    d = rec.decide(data, clock.add(10), "checking")
    assert d.start["id"] == "rest-1" and d.start["recording"] == "Rest + VAS"
    assert (d.start["participant"], d.start["session"]) == ("0007", "1")
    assert rec.decide(data, clock.add(1), "checking").start is None    # never twice


def test_a_run_waits_for_a_recording_in_progress_then_starts(tmp_path):
    clock = Clock(T0 + datetime.timedelta(seconds=30))
    link, rec = runner(tmp_path, clock), RecorderLink(T0)
    link.start_run("pvt1-1", "pvt1", "PVT (1)", "PVT 1")
    data = handoff.read_json(link.path)
    d = rec.decide(data, clock.add(1), "recording")
    assert d.start is None and d.fill is None and "waiting for the current recording" in d.note
    d = rec.decide(data, clock.add(5), "checking")
    assert d.fill is not None and d.start["id"] == "pvt1-1"


def test_a_run_not_started_in_time_is_dropped_with_a_note(tmp_path):
    clock = Clock(T0 + datetime.timedelta(seconds=30))
    link, rec = runner(tmp_path, clock), RecorderLink(T0)
    link.start_run("rest-1", "rest", "Rest", "Rest - peak")
    data = handoff.read_json(link.path)
    rec.decide(data, clock.add(1), "idle")
    d = rec.decide(data, clock.add(handoff.START_WAIT_S + 1), "idle")
    assert d.start is None and "NOT started" in d.note
    assert rec.decide(data, clock.add(1), "checking").start is None    # never late
    assert "NOT started" in rec.status(data, clock(), "x")["note"]


def test_a_run_asked_for_before_the_recorder_was_opened_never_starts(tmp_path):
    clock = Clock()
    link = runner(tmp_path, clock)
    link.start_run("rest-1", "rest", "Rest", "Rest - peak")
    rec = RecorderLink(T0 + datetime.timedelta(seconds=20))      # opened 20 s after the request
    d = rec.decide(handoff.read_json(link.path), clock.add(25), "checking")
    assert d.start is None and d.fill is not None                # the values are still filled in


def test_stop_only_the_runner_started_recording_and_only_while_recording(tmp_path):
    clock = Clock(T0 + datetime.timedelta(seconds=30))
    link, rec = runner(tmp_path, clock), RecorderLink(T0)
    link.start_run("pvt1-1", "pvt1", "PVT (1)", "PVT 1")
    assert rec.decide(handoff.read_json(link.path), clock.add(1), "checking").start
    link.stop_run("pvt1-1")
    link.values("effort", "Effort", "Effort task (dynamometer)")   # a later write keeps the stop
    data = handoff.read_json(link.path)
    assert rec.decide(data, clock.add(1), "starting", "pvt1-1").stop is None   # recorder still warming up
    assert rec.decide(data, clock.add(1), "recording", "pvt1-1").stop == "pvt1-1"
    assert rec.decide(data, clock.add(1), "recording", None).stop is None      # a recording started by hand
    assert rec.decide(data, clock.add(1), "recording", "rest-1").stop is None  # another run


def test_a_run_stopped_before_it_started_never_starts(tmp_path):
    clock = Clock(T0 + datetime.timedelta(seconds=30))
    link, rec = runner(tmp_path, clock), RecorderLink(T0)
    link.start_run("pvt1-1", "pvt1", "PVT (1)", "PVT 1")
    link.stop_run("pvt1-1")
    assert rec.decide(handoff.read_json(link.path), clock.add(1), "checking").start is None


def test_runner_shows_what_the_recorder_answered(tmp_path):
    path = tmp_path / "recorder.json"
    status, fresh = handoff.recorder_status(path, T0)
    assert status is None and not fresh
    assert handoff.describe_status(status, fresh, "s", 1)[1] == "bad"
    handoff.write_json(path, {"written": T0.isoformat(), "session_id": "s", "applied_seq": 1,
                              "text": "Participant 0007, Session 1, Recording HRD. Not recording", "note": None})
    status, fresh = handoff.recorder_status(path, T0 + datetime.timedelta(seconds=3))
    assert fresh
    assert handoff.describe_status(status, fresh, "s", 2) == (
        "Physio Recorder: has not picked up the values yet ...", "wait")
    text, level = handoff.describe_status(status, fresh, "s", 1)
    assert level == "ok" and text.startswith("Physio Recorder: Participant 0007")
    assert not handoff.recorder_status(path, T0 + datetime.timedelta(seconds=30))[1]   # recorder closed


def test_recorder_set_form_never_touches_the_recording_type_when_none():
    import types
    calls = []
    var = lambda v: types.SimpleNamespace(v=v, set=lambda x: calls.append(x), get=lambda: v)  # noqa: E731
    fake = types.SimpleNamespace(sub=var(""), ses=var(""), recording=var("HRD"),
                                 on_preset=lambda _: calls.append("preset"))
    physio_app.App.set_form(fake, "0007", "1", None)
    assert calls == ["0007", "1"]
    physio_app.App.set_form(fake, "0007", "1", "RRST")
    assert calls[-2:] == ["RRST", "preset"]


def test_write_json_retries_a_replace_blocked_by_a_reader_then_succeeds(tmp_path, monkeypatch):
    real_replace, calls, sleeps = handoff.os.replace, [], []

    def replace(src, dst):   # Windows: a reader holding recorder.json -> sharing violation, twice
        calls.append(dst)
        if len(calls) <= 2:
            raise PermissionError(5, "Access is denied")
        real_replace(src, dst)

    monkeypatch.setattr(handoff.os, "replace", replace)
    monkeypatch.setattr(handoff.time, "sleep", sleeps.append)
    handoff.write_json(tmp_path / "recorder.json", {"a": 1})
    assert len(calls) == 3 and sleeps == [handoff.REPLACE_WAIT_S] * 2
    assert json.loads((tmp_path / "recorder.json").read_text(encoding="utf-8")) == {"a": 1}
    assert not list(tmp_path.glob("*.tmp"))


def test_write_json_gives_up_after_a_few_tries_and_leaves_no_temp_file(tmp_path, monkeypatch):
    calls, sleeps = [], []

    def replace(src, dst):
        calls.append(dst)
        raise PermissionError(5, "Access is denied")

    monkeypatch.setattr(handoff.os, "replace", replace)
    monkeypatch.setattr(handoff.time, "sleep", sleeps.append)
    try:
        handoff.write_json(tmp_path / "recorder.json", {"a": 1})
    except PermissionError:
        pass
    else:
        raise AssertionError("expected PermissionError")
    assert len(calls) == handoff.REPLACE_TRIES == 5 and len(sleeps) == 4 and handoff.REPLACE_WAIT_S <= 0.1
    assert not list(tmp_path.iterdir())


def test_write_json_does_not_retry_other_errors(tmp_path, monkeypatch):
    calls = []

    def replace(src, dst):
        calls.append(dst)
        raise FileNotFoundError(2, "gone")

    monkeypatch.setattr(handoff.os, "replace", replace)
    monkeypatch.setattr(handoff.time, "sleep", lambda s: None)
    try:
        handoff.write_json(tmp_path / "recorder.json", {"a": 1})
    except FileNotFoundError:
        pass
    assert len(calls) == 1


def test_post_task_ratings_have_one_recording_type_per_task():
    """After HRD and after RRST: two names, so the two recordings of a session get their own files (no _run-2
    "already recorded" warning) and the file says which task they followed."""
    for task, label in (("HRD", "posttaskhrd"), ("RRST", "posttaskrrst")):
        name = f"Post-task ratings {task}"
        assert handoff.RECORDINGS[name] == "untimed"
        assert physio_app.PRESETS[name] == {"task": label, "minutes": None, "markers": None, "flow": False}
        assert handoff.CONTROLS["while_running"] == "untimed"
