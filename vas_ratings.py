"""VAS ratings: the participant rates body sensations on visual analogue scales, one item per screen.

Start it from windows\\vas_ratings.bat, or:
    .venv\\Scripts\\pythonw.exe vas_ratings.py --participant 0007 --session 1 --set rest-body
    .venv\\Scripts\\pythonw.exe vas_ratings.py            (a small dialog asks for participant, session, set)
    add --windowed for a 1366x768 window instead of full screen (checking the layout on a big monitor)
    add --rest-seconds 300 to start with a resting period: a screen for the RA (Start), then only a fixation
    cross for 300 s (no countdown), then the ratings. Markers rest_start / rest_end (rest_aborted on Esc).
    add --label after-hrd when one set is rated more than once in a session (the post-task set after HRD and
    after RRST): the label goes into the file names, a "label" CSV column and the JSON sidecar.

Item sets are JSON files in vas\\ (vas\\rest-body.json): question text and the two anchors per item, in the
order shown. Each scale is a continuous line, 0 (left anchor) to 100 (right anchor); there is no marker until
the participant clicks the line, and no number is ever shown. Esc asks "Quit ratings?" and keeps what was
answered.

Output per run, never overwritten (a new time stamp per run), in the Physio Recorder's data tree:
    data\\sub-<P>\\ses-<S>\\sub-<P>_ses-<S>_vas-<set>[_<label>]_<YYYYMMDD-HHMMSS>.csv   one row per item
    data\\sub-<P>\\ses-<S>\\sub-<P>_ses-<S>_vas-<set>[_<label>]_<YYYYMMDD-HHMMSS>.json  item texts, set file hash,
                                                              version, label, status (complete / aborted / error)
Both are rewritten after every answer, so a crash keeps the answers given so far.
If pylsl works, an LSL marker stream "VAS" (type Markers) sends vas_start, item_<id>_onset,
item_<id>_response_<rating>, and vas_end or vas_aborted.

Exit code 0 when every item was answered, 1 when aborted, cancelled or on an error.
"""

import argparse
import csv
import ctypes
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
VAS_DIR = ROOT / "vas"
LOG_DIR = ROOT / "logs" / "vas_ratings"
DEFAULT_SET = "rest-body"
LSL_NAME, LSL_TYPE, LSL_SOURCE = "VAS", "Markers", "plux-lsl-vas"
SCALE_MIN, SCALE_MAX = 0.0, 100.0

TOP_KEYS = {"title", "instructions", "thank_you", "items"}
ITEM_KEYS = {"id", "question", "left_anchor", "right_anchor"}
DEFAULT_INSTRUCTIONS = ("Click on the line to place the marker, adjust it if you like, then click Continue.")
DEFAULT_THANK_YOU = "Thank you."

CSV_COLUMNS = ["participant", "session", "set", "label", "item_index", "item_id", "rating", "rt_s", "n_changes",
               "onset_time", "onset_lsl", "n_visits", "first_rating", "time_on_item_s"]
COLUMN_NOTES = {
    "label": "the run's --label (e.g. after-hrd), empty without one",
    "item_index": "1-based position in the set (the order shown)",
    "rating": "final rating, 0 (left anchor) to 100 (right anchor), one decimal; empty = not answered",
    "rt_s": "seconds from onset to Continue, for the visit with the item's first Continue",
    "n_changes": "marker placements on this item: the first click counts 1, each further click or drag 1 "
                 "(all visits, including after Back)",
    "onset_time": "local wall-clock time the item first appeared (ISO 8601, ms)",
    "onset_lsl": "LSL clock (pylsl.local_clock) at the first onset, seconds; empty without pylsl",
    "n_visits": "times the item was shown (more than 1 after Back)",
    "first_rating": "rating given at the first Continue (differs from rating if changed after Back)",
    "time_on_item_s": "total seconds the item was on screen, all visits",
}

COMPLETE, ABORTED, ERROR, RUNNING, NOT_STARTED = "complete", "aborted", "error", "in progress", "not started"
RESTING = "resting"
MAX_REST_SECONDS = 3600
LABEL_RE = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
MAX_LABEL = 40
REST_TEXT = "Please sit back, relax and keep your eyes open, looking at the cross. This takes {duration}."


def duration_text(seconds):
    """N/60 minutes as words for the rest screen: 300 -> "5 minutes", 90 -> "1.5 minutes", 60 -> "1 minute".
    Under a minute (only for testing) in seconds: 20 -> "20 seconds"."""
    if seconds < 60:
        return f"{seconds:g} second" + ("" if seconds == 1 else "s")
    minutes = round(seconds / 60, 1)
    return f"{minutes:g} minute" + ("" if minutes == 1 else "s")


class ItemSetError(Exception):
    """An item set file that cannot be used; the message says what to fix."""


# ---------------------------------------------------------------- item sets

def set_names(folder=VAS_DIR):
    return sorted(p.stem for p in Path(folder).glob("*.json"))


def set_path(name_or_path, folder=VAS_DIR):
    """A set name (rest-body) or a path to a .json file."""
    text = str(name_or_path).strip()
    if text.lower().endswith(".json") or "/" in text or "\\" in text:
        return Path(text)
    return Path(folder) / f"{text}.json"


def _nonempty_text(value):
    return isinstance(value, str) and value.strip() != ""


def validate_item_set(raw):
    """The cleaned item set (notes removed) from the parsed JSON; raises ItemSetError listing every problem.
    Keys starting with "_" are notes and are ignored; any other unknown key is an error (catches typos)."""
    if not isinstance(raw, dict):
        raise ItemSetError("the file must contain one JSON object { ... }")
    problems = []
    unknown = sorted(k for k in raw if not k.startswith("_") and k not in TOP_KEYS)
    if unknown:
        problems.append(f"unknown key(s) {', '.join(unknown)} (allowed: {', '.join(sorted(TOP_KEYS))})")
    for key in ("title", "instructions", "thank_you"):
        if key in raw and not _nonempty_text(raw[key]):
            problems.append(f"\"{key}\" must be non-empty text")
    items = raw.get("items")
    clean = []
    if not isinstance(items, list) or not items:
        problems.append("\"items\" must be a non-empty list")
        items = []
    seen = set()
    for n, item in enumerate(items, 1):
        where = f"item {n}"
        if not isinstance(item, dict):
            problems.append(f"{where}: must be an object {{ ... }}")
            continue
        unknown = sorted(k for k in item if not k.startswith("_") and k not in ITEM_KEYS)
        if unknown:
            problems.append(f"{where}: unknown key(s) {', '.join(unknown)} "
                            f"(allowed: {', '.join(sorted(ITEM_KEYS))})")
        iid = item.get("id")
        if isinstance(iid, str) and re.fullmatch(r"[a-z0-9]+", iid):
            where = f"item {n} ({iid})"
            if iid in seen:
                problems.append(f"{where}: id used twice")
            seen.add(iid)
        else:
            problems.append(f"{where}: \"id\" must be lower-case letters and digits (e.g. \"heart\"); "
                            "it is used in file columns and LSL markers")
        for key in ("question", "left_anchor", "right_anchor"):
            if not _nonempty_text(item.get(key)):
                problems.append(f"{where}: \"{key}\" must be non-empty text")
        clean.append({k: item.get(k) for k in ("id", "question", "left_anchor", "right_anchor")})
    if problems:
        raise ItemSetError("; ".join(problems))
    return {"title": raw.get("title", ""), "instructions": raw.get("instructions", DEFAULT_INSTRUCTIONS),
            "thank_you": raw.get("thank_you", DEFAULT_THANK_YOU), "note": raw.get("_note", ""), "items": clean}


def load_item_set(name_or_path, folder=VAS_DIR):
    """The validated item set plus "name" (file stem, used in output file names), "path" and "sha256"
    (of the file's bytes)."""
    path = set_path(name_or_path, folder)
    if not path.is_file():
        known = ", ".join(set_names(folder)) or "none"
        raise ItemSetError(f"item set not found: {path} (sets in {folder}: {known})")
    name = path.stem
    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name):
        raise ItemSetError(f"item set file name {path.name!r}: lower-case letters, digits and single dashes "
                           "only (e.g. rest-body.json); it becomes part of the output file names")
    data = path.read_bytes()
    try:
        raw = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ItemSetError(f"{path.name} is not valid JSON: {e}") from None
    try:
        item_set = validate_item_set(raw)
    except ItemSetError as e:
        raise ItemSetError(f"{path.name}: {e}") from None
    item_set.update(name=name, path=str(path), sha256=hashlib.sha256(data).hexdigest())
    return item_set


# ---------------------------------------------------------------- arguments

def validate_args(participant, session, set_name, rest_seconds=0, label=""):
    """(values, problems), like the Session Runner's start screen. Participant: exactly 4 digits (0001-9999),
    kept as text so 0007 stays 0007. Session: a number without a leading zero (1, not 01), so the folder is
    ses-1 like the Physio Recorder's. rest_seconds: whole seconds, 0 (no rest) to MAX_REST_SECONDS. label:
    empty, or lower-case letters, digits and single dashes (after-hrd); it becomes part of the file names."""
    participant, session, set_name, label = (str(x or "").strip() for x in (participant, session, set_name, label))
    problems = []
    rest_text = str(rest_seconds if rest_seconds is not None else 0).strip()
    rest = int(rest_text) if re.fullmatch(r"[0-9]+", rest_text) else None
    if rest is None or rest > MAX_REST_SECONDS:
        problems.append(f"Rest seconds: a whole number from 0 (no rest) to {MAX_REST_SECONDS}, e.g. 300")
    if not (re.fullmatch(r"[0-9]{4}", participant) and participant != "0000"):
        problems.append("Participant: exactly 4 digits, e.g. 0007")
    if not re.fullmatch(r"[1-9][0-9]*", session):
        problems.append("Session: a number (type 1, not 01)")
    if not set_name:
        problems.append("Set: the name of an item set in vas\\, e.g. rest-body")
    if label and not (LABEL_RE.fullmatch(label) and len(label) <= MAX_LABEL):
        problems.append(f"Label: lower-case letters, digits and single dashes, at most {MAX_LABEL} characters, "
                        "e.g. after-hrd")
    return {"participant": participant, "session": session, "set": set_name, "rest_seconds": rest or 0,
            "label": label}, problems


def build_parser():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--participant", help="exactly 4 digits, e.g. 0007")
    ap.add_argument("--session", help="a number, e.g. 1")
    ap.add_argument("--set", dest="set_name", help=f"item set in vas\\ (default {DEFAULT_SET}) or a .json path")
    ap.add_argument("--rest-seconds", default="0",
                    help="seconds of rest (fixation cross) before the ratings; 0 = no rest (default)")
    ap.add_argument("--label", help="added to the file names and saved with the ratings, e.g. after-hrd "
                                    "(one set rated more than once in a session)")
    ap.add_argument("--windowed", action="store_true", help="a 1366x768 window instead of full screen")
    return ap


def parse_args(argv=None):
    """The parsed arguments; .dialog is True when participant or session is missing (ask in a dialog)."""
    args = build_parser().parse_args(argv)
    args.dialog = not (args.participant and args.session)
    if args.set_name is None:
        args.set_name = DEFAULT_SET
    return args


# ---------------------------------------------------------------- bookkeeping (no window)

def fmt_rating(value):
    return f"{value:.1f}"


class VasRun:
    """What happened in one run of the ratings, independent of the window.

    With rest_seconds > 0 the view first calls start_rest() (the cross appears) and end_rest() until it
    returns True (the rest has lasted rest_seconds). Then start(), place() on a click (count=False while
    dragging), next() on Continue, back(); abort() at any time. Clock functions are injectable for tests:
    now (seconds, monotonic), wall (datetime), lsl_clock (LSL seconds or None), send (marker text, LSL time)
    for the marker outlet."""

    def __init__(self, items, now=time.perf_counter, wall=datetime.datetime.now, lsl_clock=None, send=None,
                 rest_seconds=0):
        self.items = items
        self.rest_seconds = rest_seconds
        self.rest = {"start": None, "start_lsl": None, "end": None, "end_lsl": None, "duration": None,
                     "completed": False if rest_seconds > 0 else None}
        self._rest_onset = None
        self.now, self.wall, self.lsl_clock = now, wall, lsl_clock
        self._send = send
        self.records = [{"onset_time": None, "onset_lsl": None, "rating": None, "first_rating": None,
                         "rt": None, "n_changes": 0, "n_visits": 0, "time_on": 0.0} for _ in items]
        self.index = None          # item on screen; None on the instruction / thank-you screens
        self.current = None        # marker position on screen (None = no marker yet)
        self.visit_onset = None
        self.status = NOT_STARTED
        self.started = self.ended = None

    def lsl_now(self):
        return self.lsl_clock() if self.lsl_clock else None

    def send(self, text, t=None):
        if self._send is not None:
            self._send(text, t if t is not None else self.lsl_now())

    # -- rest (fixation cross) before the ratings
    @property
    def rest_pending(self):
        """True while the rest has still to be done (rest screen or cross on screen)."""
        return self.rest_seconds > 0 and self.rest["completed"] is False and self.status in (NOT_STARTED, RESTING)

    def start_rest(self):
        """The cross has appeared: rest_start (wall-clock and LSL time; the marker carries the same LSL time)."""
        if not (self.rest_pending and self.status == NOT_STARTED):
            raise RuntimeError("start_rest: no rest to start")
        self.status = RESTING
        self._rest_onset = self.now()
        self.rest["start"], self.rest["start_lsl"] = self.wall(), self.lsl_now()
        self.send("rest_start", self.rest["start_lsl"])

    def rest_remaining(self):
        """Seconds of rest still to go (0 when not resting)."""
        if self.status != RESTING:
            return 0.0
        return max(0.0, self.rest_seconds - (self.now() - self._rest_onset))

    def end_rest(self):
        """End the rest if it has lasted rest_seconds: rest_end, rest completed. Returns True if it ended."""
        if self.status != RESTING or self.rest_remaining() > 0:
            return False
        self._close_rest(completed=True)
        self.status = NOT_STARTED
        self.send("rest_end", self.rest["end_lsl"])
        return True

    def _close_rest(self, completed):
        self.rest["end"], self.rest["end_lsl"] = self.wall(), self.lsl_now()
        self.rest["duration"] = self.now() - self._rest_onset
        self.rest["completed"] = completed

    def start(self):
        if self.rest_pending:
            raise RuntimeError("start: the rest has not been done yet")
        self.status, self.started = RUNNING, self.wall()
        self.send("vas_start")
        self.index = 0
        self._onset()

    def _onset(self):
        rec = self.records[self.index]
        rec["n_visits"] += 1
        self.visit_onset = self.now()
        lsl = self.lsl_now()
        if rec["onset_time"] is None:
            rec["onset_time"], rec["onset_lsl"] = self.wall(), lsl
        self.current = rec["rating"]   # first visit: no marker; after Back: the answer given before
        self.send(f"item_{self.items[self.index]['id']}_onset", lsl)

    def _leave(self):
        self.records[self.index]["time_on"] += self.now() - self.visit_onset

    @property
    def item(self):
        return None if self.index is None else self.items[self.index]

    @property
    def can_continue(self):
        return self.status == RUNNING and self.current is not None

    @property
    def can_go_back(self):
        return self.status == RUNNING and bool(self.index)

    def place(self, value, count=True):
        """Put the marker at value (clamped to 0-100). count=False for drag motion after the click."""
        if self.status != RUNNING:
            return
        self.current = min(SCALE_MAX, max(SCALE_MIN, float(value)))
        if count:
            self.records[self.index]["n_changes"] += 1

    def next(self):
        """Continue: keep the answer. Returns True if another item follows, False after the last one."""
        if not self.can_continue:
            raise RuntimeError("Continue before the marker was placed")
        rec, iid = self.records[self.index], self.item["id"]
        rt = self.now() - self.visit_onset
        rec["time_on"] += rt
        rec["rating"] = self.current
        if rec["rt"] is None:
            rec["rt"], rec["first_rating"] = rt, self.current
        self.send(f"item_{iid}_response_{fmt_rating(self.current)}")
        if self.index + 1 < len(self.items):
            self.index += 1
            self._onset()
            return True
        self.index, self.current = None, None
        self.status, self.ended = COMPLETE, self.wall()
        self.send("vas_end")
        return False

    def back(self):
        if not self.can_go_back:
            return
        self._leave()
        self.index -= 1
        self._onset()

    def abort(self, status=ABORTED):
        """Esc (ABORTED) or an unexpected error (ERROR). Answers given so far are kept. During the rest (rest
        screen or cross) it sends rest_aborted and the rest stays not completed; afterwards vas_aborted."""
        if self.status in (COMPLETE, ABORTED, ERROR):
            return
        in_rest = self.rest_pending
        if self.status == RESTING:
            self._close_rest(completed=False)
        if self.index is not None:
            self._leave()
        self.index, self.current = None, None
        self.status, self.ended = status, self.wall()
        if in_rest:
            self.send("rest_aborted", self.rest["end_lsl"])
        else:
            self.send("vas_aborted")

    def n_answered(self):
        return sum(rec["rating"] is not None for rec in self.records)

    def rows(self, participant, session, set_name, label=""):
        """One CSV row per item, in the order shown; unanswered items have an empty rating."""
        def num(x, digits):
            return "" if x is None else f"{x:.{digits}f}"
        out = []
        for n, (item, rec) in enumerate(zip(self.items, self.records), 1):
            onset = rec["onset_time"]
            out.append({"participant": participant, "session": session, "set": set_name, "label": label,
                        "item_index": n,
                        "item_id": item["id"], "rating": num(rec["rating"], 1), "rt_s": num(rec["rt"], 3),
                        "n_changes": rec["n_changes"],
                        "onset_time": onset.isoformat(timespec="milliseconds") if onset else "",
                        "onset_lsl": num(rec["onset_lsl"], 6), "n_visits": rec["n_visits"],
                        "first_rating": num(rec["first_rating"], 1),
                        "time_on_item_s": num(rec["time_on"], 3) if rec["n_visits"] else ""})
        return out


# ---------------------------------------------------------------- output files

def stamp(t):
    return t.strftime("%Y%m%d-%H%M%S")


def output_paths(data_dir, participant, session, set_name, t, label=""):
    """(csv, json) paths that do not exist yet, created empty so no other run can take them:
    data/sub-P/ses-S/sub-P_ses-S_vas-<set>[_<label>]_YYYYMMDD-HHMMSS.csv (a -2, -3 ... suffix if that second
    is taken)."""
    folder = Path(data_dir) / f"sub-{participant}" / f"ses-{session}"
    folder.mkdir(parents=True, exist_ok=True)
    base = f"sub-{participant}_ses-{session}_vas-{set_name}" + (f"_{label}" if label else "") + f"_{stamp(t)}"
    stem, n = base, 2
    while True:
        csv_path, json_path = folder / f"{stem}.csv", folder / f"{stem}.json"
        if not csv_path.exists() and not json_path.exists():
            try:
                with open(csv_path, "x"):
                    pass
            except FileExistsError:
                pass
            else:
                try:
                    with open(json_path, "x"):
                        pass
                    return csv_path, json_path
                except FileExistsError:
                    csv_path.unlink()
        stem, n = f"{base}-{n}", n + 1


def _replace_text(path, text):
    """Write path via a temporary file next to it, so a crash never leaves half a file."""
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    os.replace(tmp, path)


def app_version(root=ROOT):
    """git short hash of this folder ("-dirty" if files differ from it), or "unknown" without git."""
    try:
        out = subprocess.run(["git", "describe", "--always", "--dirty"], cwd=root, capture_output=True,
                             text=True, timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return out.stdout.strip() if out.returncode == 0 and out.stdout.strip() else "unknown"


def _iso_ms(t):
    return t.isoformat(timespec="milliseconds") if t else None


class Output:
    """The run's CSV and JSON sidecar. save() rewrites both from the VasRun (after every answer and at the end)."""

    def __init__(self, item_set, participant, session, data_dir=DATA_DIR, started=None, version=None,
                 lsl_available=False, screen=None, label=""):
        self.item_set, self.participant, self.session, self.label = item_set, participant, session, label or ""
        self.started = started or datetime.datetime.now()
        self.csv_path, self.json_path = output_paths(data_dir, participant, session, item_set["name"],
                                                     self.started, self.label)
        self.version = version if version is not None else app_version()
        self.lsl_available, self.screen = lsl_available, screen
        self.status_note = ""

    def sidecar(self, run):
        s = self.item_set
        try:
            set_file = str(Path(s["path"]).resolve().relative_to(ROOT))
        except ValueError:
            set_file = str(s["path"])
        return {
            "app": "vas_ratings.py", "version": self.version,
            "participant": self.participant, "session": self.session, "set": s["name"],
            "label": self.label or None,
            "set_file": set_file, "set_sha256": s["sha256"], "set_note": s["note"], "set_title": s["title"],
            "status": run.status, "status_note": self.status_note,
            "items_answered": run.n_answered(), "items_total": len(s["items"]),
            "started": self.started.isoformat(timespec="seconds"),
            "rating_started": run.started.isoformat(timespec="seconds") if run.started else None,
            "ended": run.ended.isoformat(timespec="seconds") if run.ended else None,
            "csv_file": self.csv_path.name,
            "rest_seconds": run.rest_seconds,
            "rest_completed": run.rest["completed"],
            "rest_start": _iso_ms(run.rest["start"]), "rest_start_lsl": run.rest["start_lsl"],
            "rest_end": _iso_ms(run.rest["end"]), "rest_end_lsl": run.rest["end_lsl"],
            "rest_duration_s": None if run.rest["duration"] is None else round(run.rest["duration"], 3),
            "instructions": s["instructions"], "thank_you": s["thank_you"],
            "items": [dict(item, index=n) for n, item in enumerate(s["items"], 1)],
            "scale": {"min": SCALE_MIN, "max": SCALE_MAX, "left": "min", "right": "max", "continuous": True,
                      "number_shown": False, "initial_marker": None, "item_order": "fixed, as listed"},
            "columns": COLUMN_NOTES,
            "rest_notes": {
                "rest_seconds": "planned rest (fixation cross) before the ratings; 0 = no rest",
                "rest_completed": "true: the cross stayed for rest_seconds; false: quit during the rest; "
                                  "null: no rest",
                "rest_start / rest_end": "local wall-clock time the cross appeared / ended (or was quit)",
                "rest_start_lsl / rest_end_lsl": "LSL clock at the same moments, as in the rest_start / "
                                                 "rest_end (rest_aborted) markers",
            },
            "lsl": {"available": self.lsl_available, "name": LSL_NAME, "type": LSL_TYPE, "source_id": LSL_SOURCE,
                    "markers": ["rest_start", "rest_end", "rest_aborted", "vas_start", "item_<id>_onset",
                                "item_<id>_response_<rating>", "vas_end", "vas_aborted"]},
            "screen": self.screen,
        }

    def save(self, run):
        rows = run.rows(self.participant, self.session, self.item_set["name"], self.label)
        lines = []

        class _Sink:
            def write(self, text):
                lines.append(text)
        writer = csv.DictWriter(_Sink(), fieldnames=CSV_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
        _replace_text(self.csv_path, "".join(lines))
        _replace_text(self.json_path, json.dumps(self.sidecar(run), indent=2, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------- LSL (optional)

def open_marker_outlet():
    """(send function, lsl clock function) for the "VAS" marker stream, or (None, None) without pylsl."""
    try:
        import lsl_quiet  # noqa: F401  (must precede pylsl)
        from pylsl import StreamInfo, StreamOutlet, cf_string, local_clock
        outlet = StreamOutlet(StreamInfo(LSL_NAME, LSL_TYPE, 1, 0, cf_string, LSL_SOURCE))
    except Exception:  # noqa: BLE001  (no pylsl, or liblsl missing: ratings still work)
        return None, None

    def send(text, t=None):
        outlet.push_sample([text], t if t is not None else local_clock())
    send.outlet = outlet   # keep the outlet alive as long as send is
    return send, local_clock


def write_error(text, log_dir=None):
    """Append a traceback to logs/vas_ratings/vas-ratings_errors.txt; returns the path (or a note)."""
    path = Path(log_dir or LOG_DIR) / "vas-ratings_errors.txt"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"--- {datetime.datetime.now().isoformat(timespec='seconds')}\n{text}\n")
        return str(path)
    except OSError as e:
        return f"(could not write {path}: {e})"


# ---------------------------------------------------------------- window

BG = "#f2f2f2"
INK = "#111111"
GREY = "#666666"
LINE = "#222222"
MARKER = "#1f4e9c"
RED = "#c62828"


class StartDialog:
    """No arguments: ask for participant, session and set (for testing). result is the values or None."""

    def __init__(self, root, participant="", session="", set_name=DEFAULT_SET):
        import tkinter as tk
        from tkinter import ttk
        self.root, self.result = root, None
        root.title("VAS ratings")
        font = ("Segoe UI", 12)
        frame = tk.Frame(root, padx=20, pady=16)
        frame.pack(fill="both", expand=True)
        self.p, self.s = tk.StringVar(value=participant or ""), tk.StringVar(value=session or "")
        self.set = tk.StringVar(value=set_name or DEFAULT_SET)
        rows = [("Participant (4 digits)", ttk.Entry(frame, textvariable=self.p, font=font, width=14)),
                ("Session", ttk.Entry(frame, textvariable=self.s, font=font, width=14)),
                ("Item set", ttk.Combobox(frame, textvariable=self.set, values=set_names(), font=font, width=20))]
        for r, (text, widget) in enumerate(rows):
            tk.Label(frame, text=text, font=font).grid(row=r, column=0, sticky="w", pady=4, padx=(0, 10))
            widget.grid(row=r, column=1, sticky="w", pady=4)
        self.msg = tk.Label(frame, text="", font=font, fg=RED, justify="left", wraplength=380)
        self.msg.grid(row=3, column=0, columnspan=2, sticky="w", pady=(6, 0))
        buttons = tk.Frame(frame)
        buttons.grid(row=4, column=0, columnspan=2, sticky="e", pady=(10, 0))
        tk.Button(buttons, text="Cancel", font=font, width=9, command=self.cancel).pack(side="right", padx=4)
        tk.Button(buttons, text="OK", font=font, width=9, command=self.ok).pack(side="right", padx=4)
        root.bind("<Return>", lambda e: self.ok())
        root.bind("<Escape>", lambda e: self.cancel())
        root.protocol("WM_DELETE_WINDOW", self.cancel)
        rows[0][1].focus_set()

    def ok(self):
        values, problems = validate_args(self.p.get(), self.s.get(), self.set.get())
        if not problems:
            try:
                load_item_set(values["set"])
            except ItemSetError as e:
                problems.append(str(e))
        if problems:
            self.msg.config(text="\n".join(problems))
            return
        self.result = values
        self.root.quit()

    def cancel(self):
        self.result = None
        self.root.quit()


class VasView:
    """Full-screen Tk view: instruction screen, one screen per item, thank-you screen."""

    def __init__(self, root, run, output, item_set, windowed=False):
        import tkinter as tk
        self.tk, self.root, self.run, self.output, self.set = tk, root, run, output, item_set
        self.exit_code = 1
        self.screen = None
        self.dragging = False
        root.title("Ratings")
        root.configure(bg=BG)
        if windowed:
            root.geometry("1366x768+0+0")
            root.resizable(False, False)
        else:
            root.attributes("-fullscreen", True)
        info = screen_info(root, windowed)
        self.W, self.H = info["width"], info["height"]
        h = self.H
        self.f_question = ("Segoe UI", -max(30, int(h * 0.050)), "bold")
        self.f_text = ("Segoe UI", -max(26, int(h * 0.042)))
        self.f_anchor = ("Segoe UI", -max(22, int(h * 0.036)))
        self.f_button = ("Segoe UI", -max(22, int(h * 0.034)), "bold")
        self.f_small = ("Segoe UI", -max(16, int(h * 0.024)))
        self.frame = tk.Frame(root, bg=BG)
        self.frame.pack(fill="both", expand=True)
        root.bind("<Escape>", lambda e: self.ask_quit())
        root.protocol("WM_DELETE_WINDOW", self.ask_quit)
        if self.run.rest_pending:
            self.show_rest_screen()
        else:
            self.show_instructions()
        root.lift()
        root.focus_force()
        root.after(300, root.focus_force)

    # -- helpers
    def clear(self):
        for child in self.frame.winfo_children():
            child.destroy()
        self.frame.unbind("<Button-1>")

    def button(self, parent, text, command, state="normal"):
        return self.tk.Button(parent, text=text, command=command, font=self.f_button, state=state,
                              width=10, padx=16, pady=8, bg="#ffffff", activebackground="#dde6f3",
                              disabledforeground="#b0b0b0", relief="raised", bd=2, cursor="hand2")

    # -- screens
    def show_instructions(self):
        self.clear()
        self.screen = "instructions"
        tk = self.tk
        tk.Frame(self.frame, bg=BG).pack(expand=True, fill="both")
        tk.Label(self.frame, text=self.set["instructions"], font=self.f_text, bg=BG, fg=INK,
                 wraplength=int(self.W * 0.72), justify="center").pack(padx=40)
        self.button(self.frame, "Start", self.start).pack(pady=(int(self.H * 0.08), 0))
        tk.Frame(self.frame, bg=BG).pack(expand=True, fill="both")

    def show_rest_screen(self):
        """For the RA: what the participant is to do, and Start."""
        self.clear()
        self.screen = "rest_intro"
        tk = self.tk
        tk.Frame(self.frame, bg=BG).pack(expand=True, fill="both")
        text = REST_TEXT.format(duration=duration_text(self.run.rest_seconds))
        tk.Label(self.frame, text=text, font=self.f_text, bg=BG, fg=INK, wraplength=int(self.W * 0.72),
                 justify="center").pack(padx=40)
        self.button(self.frame, "Start", self.start_rest).pack(pady=(int(self.H * 0.08), 0))
        tk.Frame(self.frame, bg=BG).pack(expand=True, fill="both")

    def start_rest(self):
        """Only a central fixation cross on the plain background: no countdown, no mouse pointer."""
        self.clear()
        self.screen = "rest"
        c = self.tk.Canvas(self.frame, width=self.W, height=self.H, bg=BG, highlightthickness=0, cursor="none")
        c.pack(fill="both", expand=True)
        cx, cy = self.W // 2, self.H // 2
        arm, width = max(20, int(self.H * 0.04)), max(4, int(self.H * 0.007))
        c.create_line(cx - arm, cy, cx + arm, cy, width=width, fill=INK)
        c.create_line(cx, cy - arm, cx, cy + arm, width=width, fill=INK)
        self.root.update_idletasks()
        self.run.start_rest()
        self.save()
        self.rest_tick()

    def rest_tick(self):
        if self.screen != "rest" or self.run.status != RESTING:
            return
        if self.run.end_rest():
            self.save()
            self.show_instructions()
            return
        self.root.after(max(1, int(self.run.rest_remaining() * 1000)), self.rest_tick)

    def start(self):
        self.run.start()
        self.save()
        self.show_item()

    def show_item(self):
        self.clear()
        self.screen = "item"
        tk, W, H = self.tk, self.W, self.H
        item = self.run.item
        n, total = self.run.index + 1, len(self.run.items)
        tk.Label(self.frame, text=f"Question {n} of {total}", font=self.f_small, bg=BG, fg=GREY).pack(
            anchor="ne", padx=24, pady=(16, 0))
        tk.Frame(self.frame, bg=BG, height=int(H * 0.08)).pack()
        tk.Label(self.frame, text=item["question"], font=self.f_question, bg=BG, fg=INK,
                 wraplength=int(W * 0.80), justify="center").pack(padx=40)
        # the scale: a line with end ticks, anchors under the ends; clicks within the band place the marker
        self.c_h = int(H * 0.30)
        self.canvas = tk.Canvas(self.frame, width=W, height=self.c_h, bg=BG, highlightthickness=0, cursor="hand2")
        self.canvas.pack(pady=(int(H * 0.05), 0))
        self.x0, self.x1 = int(W * 0.14), int(W * 0.86)
        self.y = int(self.c_h * 0.35)
        self.band = max(36, int(H * 0.06))
        c, lw, tick = self.canvas, max(4, int(H * 0.006)), int(H * 0.035)
        c.create_line(self.x0, self.y, self.x1, self.y, width=lw, fill=LINE, capstyle="butt")
        for x in (self.x0, self.x1):
            c.create_line(x, self.y - tick, x, self.y + tick, width=lw, fill=LINE)
        width = int(W * 0.24)
        c.create_text(self.x0, self.y + tick + 12, text=item["left_anchor"], font=self.f_anchor, fill=INK,
                      anchor="n", width=width, justify="center")
        c.create_text(self.x1, self.y + tick + 12, text=item["right_anchor"], font=self.f_anchor, fill=INK,
                      anchor="n", width=width, justify="center")
        self.marker = None
        c.bind("<ButtonPress-1>", self.on_press)
        c.bind("<B1-Motion>", self.on_drag)
        c.bind("<ButtonRelease-1>", self.on_release)
        bar = tk.Frame(self.frame, bg=BG)
        bar.pack(side="bottom", fill="x", padx=int(W * 0.08), pady=(0, int(H * 0.07)))
        self.back_btn = self.button(bar, "Back", self.back)
        if self.run.can_go_back:
            self.back_btn.pack(side="left")
        self.next_btn = self.button(bar, "Continue", self.next, state="disabled")
        self.next_btn.pack(side="right")
        self.draw_marker()
        self.root.update_idletasks()

    def value_at(self, x):
        return (min(max(x, self.x0), self.x1) - self.x0) / (self.x1 - self.x0) * SCALE_MAX

    def x_of(self, value):
        return self.x0 + (self.x1 - self.x0) * value / SCALE_MAX

    def on_press(self, event):
        if abs(event.y - self.y) > self.band or not (self.x0 - 30 <= event.x <= self.x1 + 30):
            self.dragging = False
            return
        self.dragging = True
        self.run.place(self.value_at(event.x))
        self.draw_marker()

    def on_drag(self, event):
        if self.dragging:
            self.run.place(self.value_at(event.x), count=False)
            self.draw_marker()

    def on_release(self, _event):
        self.dragging = False

    def draw_marker(self):
        c = self.canvas
        if self.marker is not None:
            c.delete(self.marker)
            self.marker = None
        if self.run.current is not None:
            x, half, w = self.x_of(self.run.current), int(self.H * 0.045), max(6, int(self.H * 0.010))
            self.marker = c.create_rectangle(x - w / 2, self.y - half, x + w / 2, self.y + half,
                                             fill=MARKER, outline=MARKER)
        self.next_btn.config(state="normal" if self.run.can_continue else "disabled")

    def next(self):
        if not self.run.can_continue:
            return
        more = self.run.next()
        self.save()
        if more:
            self.show_item()
        else:
            self.exit_code = 0
            self.show_thanks()

    def back(self):
        self.run.back()
        self.show_item()

    def show_thanks(self):
        self.clear()
        self.screen = "thanks"
        tk = self.tk
        tk.Frame(self.frame, bg=BG).pack(expand=True, fill="both")
        label = tk.Label(self.frame, text=self.set["thank_you"], font=self.f_question, bg=BG, fg=INK,
                         wraplength=int(self.W * 0.72), justify="center")
        label.pack()
        tk.Frame(self.frame, bg=BG).pack(expand=True, fill="both")
        self.root.after(3000, self.close)
        self.root.bind("<Button-1>", lambda e: self.close())

    # -- saving, quitting
    def save(self):
        try:
            self.output.save(self.run)
        except OSError as e:
            where = write_error(traceback.format_exc())
            self.output.status_note = f"could not save: {e}"
            from tkinter import messagebox
            messagebox.showerror("Ratings NOT saved", f"The ratings could not be saved: {e}\n\n"
                                 f"Write the answers down and tell the researcher. Details: {where}",
                                 parent=self.root)

    def ask_quit(self):
        if self.screen == "thanks":
            self.close()
            return
        from tkinter import messagebox
        if self.run.rest_pending:
            title = "Quit?"
            text = "Quit?\n\nThe rest is stopped, no ratings are asked, and the file is marked as aborted."
        else:
            title = "Quit ratings?"
            text = "Quit ratings?\n\nThe answers given so far are saved and the file is marked as aborted."
        if messagebox.askyesno(title, text, parent=self.root, default="no"):
            done, in_rest = self.run.n_answered(), self.run.status == RESTING
            elapsed = self.run.rest_seconds - self.run.rest_remaining()
            rest_pending = self.run.rest_pending
            self.run.abort()
            if in_rest:
                self.output.status_note = (f"quit with Esc during the rest, after {elapsed:.0f} of "
                                           f"{self.run.rest_seconds} s")
            elif rest_pending:
                self.output.status_note = "quit with Esc on the rest screen, before the rest started"
            else:
                self.output.status_note = f"quit with Esc after {done} of {len(self.run.items)} items"
            self.save()
            self.exit_code = 1
            self.close()

    def fail(self, text):
        """An unexpected error: keep the answers, mark the file, tell the RA, close."""
        where = write_error(text)
        self.run.abort(ERROR)
        self.output.status_note = f"unexpected error (details: {where})"
        try:
            self.output.save(self.run)
        except OSError:
            pass
        self.exit_code = 1
        from tkinter import messagebox
        messagebox.showerror("Ratings", f"Something went wrong. The answers given so far are saved.\n\n"
                             f"Details for the researcher: {where}", parent=self.root)
        self.close()

    def close(self):
        self.screen = "closed"
        self.root.quit()


def screen_info(root, windowed):
    if windowed:
        return {"width": 1366, "height": 768, "fullscreen": False}
    return {"width": root.winfo_screenwidth(), "height": root.winfo_screenheight(), "fullscreen": True}


def show_error(title, text):
    """A message box (pythonw has no console) plus stderr."""
    print(f"{title}: {text}", file=sys.stderr)
    try:
        import tkinter as tk
        from tkinter import messagebox
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(title, text, parent=root)
        root.destroy()
    except Exception:  # noqa: BLE001
        pass


def main(argv=None, data_dir=DATA_DIR):
    args = parse_args(argv)
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass
    import tkinter as tk
    if args.dialog:
        root = tk.Tk()
        dialog = StartDialog(root, args.participant, args.session, args.set_name)
        root.mainloop()
        values = dialog.result
        root.destroy()
        if values is None:
            return 1
        values, problems = validate_args(values["participant"], values["session"], values["set"],
                                         args.rest_seconds, args.label)
        if problems:
            show_error("VAS ratings", "Cannot start the ratings:\n" + "\n".join(problems))
            return 1
    else:
        values, problems = validate_args(args.participant, args.session, args.set_name, args.rest_seconds,
                                         args.label)
        if problems:
            show_error("VAS ratings", "Cannot start the ratings:\n" + "\n".join(problems))
            return 1
    try:
        item_set = load_item_set(values["set"])
    except ItemSetError as e:
        show_error("VAS ratings", f"Cannot start the ratings: {e}")
        return 1

    send, lsl_clock = open_marker_outlet()
    root = tk.Tk()
    try:
        output = Output(item_set, values["participant"], values["session"], data_dir=data_dir,
                        lsl_available=send is not None, screen=screen_info(root, args.windowed),
                        label=values["label"])
        run = VasRun(item_set["items"], lsl_clock=lsl_clock, send=send, rest_seconds=values["rest_seconds"])
        output.save(run)
        view = VasView(root, run, output, item_set, windowed=args.windowed)
    except Exception:  # noqa: BLE001
        where = write_error(traceback.format_exc())
        root.destroy()
        show_error("VAS ratings", f"The ratings could not start. Details: {where}")
        return 1
    root.report_callback_exception = lambda exc, value, tb: view.fail(
        "".join(traceback.format_exception(exc, value, tb)))
    root.mainloop()
    if run.status in (RUNNING, NOT_STARTED, RESTING):   # window closed some other way
        run.abort()
        output.status_note = output.status_note or "window closed before the end"
        output.save(run)
    try:
        root.destroy()
    except tk.TclError:
        pass
    if send is not None:
        time.sleep(0.5)   # let the last marker leave before the outlet closes
    return 0 if run.status == COMPLETE else 1


if __name__ == "__main__":
    sys.exit(main())
