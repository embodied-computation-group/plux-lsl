import csv
import datetime
import hashlib
import json

import pytest

import vas_ratings as vr
from vas_ratings import ItemSetError

ITEMS = [{"id": "heart", "question": "Heart?", "left_anchor": "Not at all", "right_anchor": "Extremely"},
         {"id": "breathing", "question": "Breathing?", "left_anchor": "Not at all", "right_anchor": "Extremely"},
         {"id": "high", "question": "High?", "left_anchor": "Not at all", "right_anchor": "Extremely"}]
T0 = datetime.datetime(2026, 11, 30, 10, 15, 0)


def write_set(folder, name="test-set", data=None):
    path = folder / f"{name}.json"
    raw = data if data is not None else {"_note": "test", "instructions": "Answer.", "items": ITEMS}
    path.write_text(raw if isinstance(raw, str) else json.dumps(raw), encoding="utf-8")
    return path


def problems_of(raw):
    with pytest.raises(ItemSetError) as e:
        vr.validate_item_set(raw)
    return str(e.value)


class FakeClocks:
    """now (seconds) advanced by hand; wall = T0 + now; lsl = 1000 + now; markers collected."""

    def __init__(self):
        self.t = 0.0
        self.markers = []

    def now(self):
        return self.t

    def wall(self):
        return T0 + datetime.timedelta(seconds=self.t)

    def lsl(self):
        return 1000.0 + self.t

    def send(self, text, t):
        self.markers.append((text, t))

    def run(self, items=ITEMS, lsl=True):
        return vr.VasRun(items, now=self.now, wall=self.wall, lsl_clock=self.lsl if lsl else None, send=self.send)


# ---- the shipped item set

def test_shipped_rest_body_set():
    s = vr.load_item_set("rest-body")
    assert [i["id"] for i in s["items"]] == ["heart", "breathing", "stomach", "palms", "high", "euphoria"]
    assert all(i["left_anchor"] == "Not at all" and i["right_anchor"] == "Extremely" for i in s["items"])
    assert s["items"][0]["question"] == "How strongly do you feel your heartbeat right now?"
    assert s["items"][5]["question"] == ("How strong is any pleasant, euphoric feeling in your body right now?")
    assert "approved 30 Nov 2026" in s["note"] and "DRAFT" not in s["note"]
    assert s["instructions"].startswith("Please answer six short questions")
    assert s["name"] == "rest-body"
    assert s["sha256"] == hashlib.sha256((vr.VAS_DIR / "rest-body.json").read_bytes()).hexdigest()


def test_every_shipped_set_loads():
    for name in vr.set_names():
        vr.load_item_set(name)


# ---- loader and validation

def test_load_by_name_and_by_path(tmp_path):
    path = write_set(tmp_path)
    a = vr.load_item_set("test-set", folder=tmp_path)
    b = vr.load_item_set(str(path))
    assert a["items"] == b["items"] == ITEMS
    assert a["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert a["instructions"] == "Answer." and a["thank_you"] == vr.DEFAULT_THANK_YOU and a["note"] == "test"


def test_missing_set_lists_known_sets(tmp_path):
    write_set(tmp_path, "other")
    with pytest.raises(ItemSetError, match="not found.*other"):
        vr.load_item_set("nope", folder=tmp_path)


def test_bad_json_and_bad_file_name(tmp_path):
    write_set(tmp_path, "broken", "{not json")
    with pytest.raises(ItemSetError, match="not valid JSON"):
        vr.load_item_set("broken", folder=tmp_path)
    write_set(tmp_path, "Bad_Name")
    with pytest.raises(ItemSetError, match="file name"):
        vr.load_item_set("Bad_Name", folder=tmp_path)


def test_notes_are_ignored_unknown_keys_are_errors():
    ok = vr.validate_item_set({"_x": 1, "items": [dict(ITEMS[0], _comment="fine")]})
    assert ok["items"] == [ITEMS[0]]
    assert "unknown key(s) itmes" in problems_of({"itmes": [], "items": ITEMS})
    assert "unknown key(s) left" in problems_of({"items": [dict(ITEMS[0], left="x")]})


@pytest.mark.parametrize("raw, expected", [
    ([], "one JSON object"),
    ({}, "non-empty list"),
    ({"items": []}, "non-empty list"),
    ({"items": ["heart"]}, "must be an object"),
    ({"items": [dict(ITEMS[0], id="Heart")]}, "lower-case letters and digits"),
    ({"items": [dict(ITEMS[0], id="heart_rate")]}, "lower-case letters and digits"),
    ({"items": [ITEMS[0], dict(ITEMS[1], id="heart")]}, "id used twice"),
    ({"items": [dict(ITEMS[0], question="  ")]}, "\"question\" must be non-empty"),
    ({"items": [{"id": "heart", "question": "Q"}]}, "\"left_anchor\" must be non-empty"),
    ({"instructions": "", "items": ITEMS}, "\"instructions\" must be non-empty"),
])
def test_validation_problems(raw, expected):
    assert expected in problems_of(raw)


def test_all_problems_reported_at_once():
    text = problems_of({"items": [{"id": "X"}, dict(ITEMS[0], right_anchor="")]})
    assert "item 1" in text and "item 2 (heart)" in text and "right_anchor" in text


# ---- arguments

def test_parse_args_full():
    args = vr.parse_args(["--participant", "0007", "--session", "1", "--set", "rest-body"])
    assert (args.participant, args.session, args.set_name, args.dialog, args.windowed) == \
        ("0007", "1", "rest-body", False, False)


def test_parse_args_no_arguments_opens_dialog_with_default_set():
    args = vr.parse_args([])
    assert args.dialog and args.set_name == vr.DEFAULT_SET
    assert vr.parse_args(["--participant", "0007"]).dialog


def test_validate_args_keeps_leading_zeros():
    values, problems = vr.validate_args(" 0007 ", "1", "rest-body")
    assert problems == [] and values == {"participant": "0007", "session": "1", "set": "rest-body",
                                         "rest_seconds": 0, "label": ""}


@pytest.mark.parametrize("participant", ["7", "007", "00007", "0000", "abcd", "00 7", "", None])
def test_participant_must_be_four_digits(participant):
    _, problems = vr.validate_args(participant, "1", "rest-body")
    assert problems == ["Participant: exactly 4 digits, e.g. 0007"]


@pytest.mark.parametrize("session", ["01", "0", "a", "1b", ""])
def test_session_must_be_a_number_without_leading_zero(session):
    _, problems = vr.validate_args("0007", session, "rest-body")
    assert problems == ["Session: a number (type 1, not 01)"]
    assert vr.validate_args("0007", "12", "rest-body")[1] == []


# ---- rating and RT bookkeeping

def test_complete_run_records_rating_rt_changes_onset():
    c = FakeClocks()
    run = c.run()
    assert run.status == vr.NOT_STARTED and not run.can_continue
    c.t = 2.0
    run.start()
    assert run.index == 0 and run.current is None and not run.can_continue   # no marker at the start
    c.t = 3.0
    run.place(40)
    run.place(55.55, count=False)    # dragging after the click: not a new change
    run.place(62.34)
    assert run.can_continue
    c.t = 6.5
    assert run.next() is True
    assert run.current is None and not run.can_continue                        # next item: no marker again
    c.t = 7.0
    run.place(-5)                                                             # clamped
    c.t = 8.0
    assert run.next() is True
    run.place(250)
    c.t = 10.25
    assert run.next() is False
    assert run.status == vr.COMPLETE and run.index is None and run.n_answered() == 3
    rows = run.rows("0007", "1", "rest-body")
    assert [r["item_id"] for r in rows] == ["heart", "breathing", "high"]
    assert [r["rating"] for r in rows] == ["62.3", "0.0", "100.0"]
    assert [r["rt_s"] for r in rows] == ["4.500", "1.500", "2.250"]
    assert [r["n_changes"] for r in rows] == [2, 1, 1]
    assert rows[0]["onset_time"] == "2026-11-30T10:15:02.000" and rows[0]["onset_lsl"] == "1002.000000"
    assert rows[1]["onset_time"] == "2026-11-30T10:15:06.500"
    assert rows[0]["participant"] == "0007" and rows[0]["item_index"] == 1
    assert [m for m, _ in c.markers] == [
        "vas_start", "item_heart_onset", "item_heart_response_62.3", "item_breathing_onset",
        "item_breathing_response_0.0", "item_high_onset", "item_high_response_100.0", "vas_end"]
    assert c.markers[1][1] == 1002.0 and c.markers[2][1] == 1006.5            # LSL time stamps


def test_continue_before_marker_is_refused():
    c = FakeClocks()
    run = c.run()
    run.start()
    with pytest.raises(RuntimeError):
        run.next()


def test_back_keeps_first_answer_rt_and_counts_visits():
    c = FakeClocks()
    run = c.run()
    run.start()
    run.place(30)
    c.t = 2.0
    run.next()                       # heart 30 after 2 s
    c.t = 3.0
    run.place(80)                    # breathing: placed but not continued
    c.t = 4.0
    run.back()
    assert run.index == 0 and run.current == 30 and run.can_continue and not run.can_go_back
    c.t = 5.0
    run.place(35)
    c.t = 6.0
    run.next()                       # heart changed to 35
    assert run.index == 1 and run.current is None   # the unconfirmed 80 is not kept
    run.place(10)
    c.t = 7.0
    run.next()
    rows = run.rows("0007", "1", "s")
    heart, breathing = rows[0], rows[1]
    assert heart["rating"] == "35.0" and heart["first_rating"] == "30.0" and heart["rt_s"] == "2.000"
    assert heart["n_visits"] == 2 and heart["n_changes"] == 2 and heart["time_on_item_s"] == "4.000"
    assert heart["onset_time"] == "2026-11-30T10:15:00.000"      # first onset is kept
    assert breathing["n_visits"] == 2 and breathing["n_changes"] == 2 and breathing["rt_s"] == "1.000"
    assert breathing["time_on_item_s"] == "3.000"     # 2-4 s and 6-7 s
    assert [m for m, _ in c.markers].count("item_heart_onset") == 2


def test_abort_keeps_answers_and_sends_vas_aborted():
    c = FakeClocks()
    run = c.run()
    run.start()
    run.place(50)
    c.t = 1.0
    run.next()
    run.place(20)
    c.t = 1.5
    run.abort()
    assert run.status == vr.ABORTED and run.n_answered() == 1 and not run.can_continue
    rows = run.rows("0007", "1", "s")
    assert rows[0]["rating"] == "50.0" and rows[1]["rating"] == "" and rows[1]["n_changes"] == 1
    assert rows[2]["onset_time"] == "" and rows[2]["time_on_item_s"] == "" and rows[2]["n_visits"] == 0
    assert c.markers[-1][0] == "vas_aborted"
    run.abort()                      # a second abort changes nothing
    run.place(10)
    assert c.markers[-1][0] == "vas_aborted" and sum(m == "vas_aborted" for m, _ in c.markers) == 1


def test_works_without_lsl():
    run = vr.VasRun(ITEMS, now=lambda: 0.0)
    run.start()
    run.place(1)
    run.next()
    assert run.rows("0007", "1", "s")[0]["onset_lsl"] == ""


# ---- output files

def make_output(tmp_path, started=T0, **kw):
    item_set = vr.load_item_set(str(write_set(tmp_path)))
    return vr.Output(item_set, "0007", "1", data_dir=tmp_path / "data", started=started, version="abc1234", **kw)


def test_output_paths_in_the_recorders_data_tree(tmp_path):
    out = make_output(tmp_path)
    folder = tmp_path / "data" / "sub-0007" / "ses-1"
    assert out.csv_path == folder / "sub-0007_ses-1_vas-test-set_20261130-101500.csv"
    assert out.json_path == folder / "sub-0007_ses-1_vas-test-set_20261130-101500.json"
    assert out.csv_path.exists() and out.json_path.exists()   # claimed at once


def test_never_overwrites_a_previous_run(tmp_path):
    first = make_output(tmp_path)
    first.csv_path.write_text("keep me", encoding="utf-8")
    second = make_output(tmp_path)           # same second
    third = make_output(tmp_path)
    assert second.csv_path.name == "sub-0007_ses-1_vas-test-set_20261130-101500-2.csv"
    assert third.csv_path.name == "sub-0007_ses-1_vas-test-set_20261130-101500-3.csv"
    assert first.csv_path.read_text(encoding="utf-8") == "keep me"
    later = make_output(tmp_path, started=T0 + datetime.timedelta(minutes=3))
    assert later.csv_path.name == "sub-0007_ses-1_vas-test-set_20261130-101800.csv"


def test_a_lone_json_also_blocks_the_name(tmp_path):
    folder = tmp_path / "data" / "sub-0007" / "ses-1"
    folder.mkdir(parents=True)
    (folder / "sub-0007_ses-1_vas-test-set_20261130-101500.json").write_text("{}", encoding="utf-8")
    assert make_output(tmp_path).csv_path.name.endswith("101500-2.csv")


def test_csv_and_sidecar_contents(tmp_path):
    out = make_output(tmp_path, lsl_available=True, screen={"width": 1366, "height": 768, "fullscreen": True})
    c = FakeClocks()
    run = c.run()
    out.save(run)
    side = json.loads(out.json_path.read_text(encoding="utf-8"))
    assert side["status"] == vr.NOT_STARTED and side["items_answered"] == 0
    run.start()
    for value in (12.345, 50, 99.96):
        run.place(value)
        c.t += 1.0
        run.next()
    out.save(run)
    with open(out.csv_path, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert list(rows[0]) == vr.CSV_COLUMNS
    assert [r["participant"] for r in rows] == ["0007"] * 3        # 4 digits kept as text
    assert [r["rating"] for r in rows] == ["12.3", "50.0", "100.0"]
    side = json.loads(out.json_path.read_text(encoding="utf-8"))
    assert side["status"] == "complete" and side["items_answered"] == 3 and side["items_total"] == 3
    assert side["participant"] == "0007" and side["session"] == "1" and side["set"] == "test-set"
    assert side["version"] == "abc1234" and side["csv_file"] == out.csv_path.name
    assert side["set_sha256"] == hashlib.sha256((tmp_path / "test-set.json").read_bytes()).hexdigest()
    assert side["items"][0] == dict(ITEMS[0], index=1)
    assert side["instructions"] == "Answer." and side["set_note"] == "test"
    assert side["scale"]["number_shown"] is False and side["scale"]["initial_marker"] is None
    assert side["lsl"]["available"] is True and side["lsl"]["name"] == "VAS"
    assert side["screen"]["width"] == 1366
    assert not list(out.csv_path.parent.glob("*.tmp"))


def test_aborted_run_writes_partial_file(tmp_path):
    out = make_output(tmp_path)
    c = FakeClocks()
    run = c.run()
    run.start()
    run.place(70)
    run.next()
    run.abort()
    out.status_note = "quit with Esc after 1 of 3 items"
    out.save(run)
    side = json.loads(out.json_path.read_text(encoding="utf-8"))
    assert side["status"] == "aborted" and side["items_answered"] == 1 and "Esc" in side["status_note"]
    with open(out.csv_path, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert [r["rating"] for r in rows] == ["70.0", "", ""]


def test_app_version_without_git(tmp_path, monkeypatch):
    def no_git(*a, **k):
        raise OSError("git not found")
    monkeypatch.setattr(vr.subprocess, "run", no_git)
    assert vr.app_version(tmp_path) == "unknown"


def test_app_version_is_a_short_hash_here():
    version = vr.app_version()
    assert version == "unknown" or len(version.split("-")[0]) >= 7


def test_marker_outlet_failure_is_not_fatal(monkeypatch):
    import builtins
    real_import = builtins.__import__

    def no_pylsl(name, *a, **k):
        if name == "pylsl":
            raise ImportError("no pylsl")
        return real_import(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", no_pylsl)
    assert vr.open_marker_outlet() == (None, None)


# ---- rest (fixation cross) before the ratings

def test_rest_seconds_argument():
    args = vr.parse_args(["--participant", "0007", "--session", "1", "--set", "rest-body", "--rest-seconds", "300"])
    values, problems = vr.validate_args(args.participant, args.session, args.set_name, args.rest_seconds)
    assert problems == [] and values["rest_seconds"] == 300
    assert vr.parse_args([]).rest_seconds == "0"
    assert vr.validate_args("0007", "1", "rest-body")[0]["rest_seconds"] == 0


@pytest.mark.parametrize("rest", ["-5", "2.5", "abc", "3601", ""])
def test_rest_seconds_must_be_whole_seconds_in_range(rest):
    _, problems = vr.validate_args("0007", "1", "rest-body", rest)
    assert len(problems) == 1 and problems[0].startswith("Rest seconds")


@pytest.mark.parametrize("seconds, text", [(300, "5 minutes"), (60, "1 minute"), (90, "1.5 minutes"),
                                           (100, "1.7 minutes"), (20, "20 seconds"), (1, "1 second")])
def test_duration_text(seconds, text):
    assert vr.duration_text(seconds) == text
    assert text in vr.REST_TEXT.format(duration=vr.duration_text(seconds))


def test_no_rest_by_default():
    c = FakeClocks()
    run = c.run()
    assert not run.rest_pending and run.rest["completed"] is None
    run.start()
    assert c.markers[0][0] == "vas_start"


def test_rest_then_ratings_timing_and_markers():
    c = FakeClocks()
    run = vr.VasRun(ITEMS, now=c.now, wall=c.wall, lsl_clock=c.lsl, send=c.send, rest_seconds=300)
    assert run.rest_pending and run.rest["completed"] is False
    with pytest.raises(RuntimeError):
        run.start()                              # no ratings before the rest
    c.t = 4.0
    run.start_rest()
    assert run.status == vr.RESTING and run.rest_pending
    with pytest.raises(RuntimeError):
        run.start_rest()
    c.t = 154.0
    assert run.rest_remaining() == 150.0
    assert run.end_rest() is False               # too early: nothing changes
    c.t = 303.999
    assert run.end_rest() is False and run.rest_remaining() == pytest.approx(0.001)
    c.t = 304.0
    assert run.end_rest() is True
    assert run.status == vr.NOT_STARTED and not run.rest_pending and run.rest["completed"] is True
    assert run.end_rest() is False and run.rest_remaining() == 0.0
    assert run.rest["start"] == T0 + datetime.timedelta(seconds=4) and run.rest["start_lsl"] == 1004.0
    assert run.rest["end"] == T0 + datetime.timedelta(seconds=304) and run.rest["end_lsl"] == 1304.0
    assert run.rest["duration"] == 300.0
    c.t = 310.0
    run.start()
    run.place(50)
    c.t = 312.0
    run.next()
    assert [m for m, _ in c.markers[:4]] == ["rest_start", "rest_end", "vas_start", "item_heart_onset"]
    assert c.markers[0][1] == 1004.0 and c.markers[1][1] == 1304.0     # same LSL times as the sidecar
    assert run.rows("0007", "1", "s")[0]["rt_s"] == "2.000"


def test_esc_during_rest_sends_rest_aborted():
    c = FakeClocks()
    run = vr.VasRun(ITEMS, now=c.now, wall=c.wall, lsl_clock=c.lsl, send=c.send, rest_seconds=300)
    run.start_rest()
    c.t = 120.5
    run.abort()
    assert run.status == vr.ABORTED and run.rest["completed"] is False and not run.rest_pending
    assert run.rest["duration"] == 120.5 and run.rest["end_lsl"] == 1120.5
    assert [m for m, _ in c.markers] == ["rest_start", "rest_aborted"]
    assert c.markers[1][1] == 1120.5
    assert run.end_rest() is False


def test_esc_on_rest_screen_before_the_cross():
    c = FakeClocks()
    run = vr.VasRun(ITEMS, now=c.now, wall=c.wall, lsl_clock=c.lsl, send=c.send, rest_seconds=300)
    run.abort()
    assert run.status == vr.ABORTED and run.rest["completed"] is False and run.rest["start"] is None
    assert [m for m, _ in c.markers] == ["rest_aborted"]


def test_esc_after_the_rest_sends_vas_aborted():
    c = FakeClocks()
    run = vr.VasRun(ITEMS, now=c.now, wall=c.wall, lsl_clock=c.lsl, send=c.send, rest_seconds=10)
    run.start_rest()
    c.t = 10.0
    run.end_rest()
    run.abort()                                  # on the instruction screen after the rest
    assert run.rest["completed"] is True
    assert [m for m, _ in c.markers] == ["rest_start", "rest_end", "vas_aborted"]


def test_sidecar_records_the_rest(tmp_path):
    out = make_output(tmp_path)
    c = FakeClocks()
    run = vr.VasRun(ITEMS, now=c.now, wall=c.wall, lsl_clock=c.lsl, send=c.send, rest_seconds=300)
    out.save(run)
    side = json.loads(out.json_path.read_text(encoding="utf-8"))
    assert side["rest_seconds"] == 300 and side["rest_completed"] is False and side["rest_start"] is None
    c.t = 2.0
    run.start_rest()
    c.t = 302.0
    run.end_rest()
    out.save(run)
    side = json.loads(out.json_path.read_text(encoding="utf-8"))
    assert side["rest_completed"] is True and side["status"] == vr.NOT_STARTED
    assert side["rest_start"] == "2026-11-30T10:15:02.000" and side["rest_start_lsl"] == 1002.0
    assert side["rest_end"] == "2026-11-30T10:20:02.000" and side["rest_end_lsl"] == 1302.0
    assert side["rest_duration_s"] == 300.0
    assert "rest_start" in side["lsl"]["markers"] and "rest_aborted" in side["lsl"]["markers"]


def test_sidecar_rest_aborted(tmp_path):
    out = make_output(tmp_path)
    c = FakeClocks()
    run = vr.VasRun(ITEMS, now=c.now, wall=c.wall, lsl_clock=c.lsl, send=c.send, rest_seconds=300)
    run.start_rest()
    c.t = 60.0
    run.abort()
    out.save(run)
    side = json.loads(out.json_path.read_text(encoding="utf-8"))
    assert side["status"] == "aborted" and side["rest_completed"] is False and side["rest_end_lsl"] == 1060.0
    assert side["items_answered"] == 0


def test_sidecar_without_rest(tmp_path):
    out = make_output(tmp_path)
    run = FakeClocks().run()
    out.save(run)
    side = json.loads(out.json_path.read_text(encoding="utf-8"))
    assert side["rest_seconds"] == 0 and side["rest_completed"] is None and side["rest_start"] is None
