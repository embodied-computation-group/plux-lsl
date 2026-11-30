"""Session Runner -> Physio Recorder hand-off: one small JSON file each way (same PC, same user).

The Session Runner writes logs/session_link/runner.json: participant, session, the recording type of
the step on screen, and, for steps with no task markers, a "run" the recorder should start and the list
of runs it should stop. The Physio Recorder reads it on every tick (200 ms) and writes back
logs/session_link/recorder.json every few seconds (what it is doing, which values it has filled in),
which the Session Runner shows on the step screen.

Pure logic, no Tk and no LSL, so it can be tested. Both files are written atomically (temp file, then
os.replace), so a reader never sees half a file.

Rules on the recorder side (RecorderLink):
- A runner file that is missing, unreadable, from an ended session, or older than STALE_S is ignored:
  the recorder then works exactly as without the runner.
- Each new set of values (session id + seq) is filled in once; the RA can still edit the fields after
  that. Values never change Participant / Session / Recording while a recording starts, runs or is
  saved: they wait until it has been saved.
- A run is started once, only from the "checking" state (1 Check signals done), and only if it was
  requested after the recorder started and less than START_WAIT_S ago. Otherwise it is dropped with a
  note the runner shows.
- A runner-started recording whose run id is in "stop" is stopped.
"""

import datetime
import json
import os
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LINK_DIR = ROOT / "logs" / "session_link"
RUNNER_FILE = LINK_DIR / "runner.json"      # Session Runner -> Physio Recorder
RECORDER_FILE = LINK_DIR / "recorder.json"  # Physio Recorder -> Session Runner
FORMAT = 1
STALE_S = 8 * 3600       # a runner file older than this (a runner that crashed yesterday) is ignored
START_WAIT_S = 60        # a requested start waits this long for Check signals, then is dropped
STATUS_EVERY_S = 2       # the recorder rewrites its status file this often
STATUS_STALE_S = 8       # the runner calls the recorder "not answering" after this long
REPLACE_TRIES = 5        # write_json: os.replace blocked by a reader (Windows sharing violation) is tried again
REPLACE_WAIT_S = 0.05    # ... this long apart, then the PermissionError is raised

# The Physio Recorder's recording types (physio_app.PRESETS; a test keeps the two in step):
# "timed" = fixed minutes behind a fixation screen, stops by itself; "task" = started and stopped by the
# task's own LSL markers; "untimed" = no fixed length, started and stopped by the Session Runner (rest + VAS, the PVT,
# the post-task ratings after HRD / RRST, a web task).
RECORDINGS = {
    "Rest - baseline": "timed",
    "Rest - peak": "timed",
    "RRST": "task",
    "Effort task (dynamometer)": "task",
    "HRD": "task",
    "Rest + VAS": "untimed",
    "PVT 1": "untimed",
    "PVT 2": "untimed",
    "PVT 3": "untimed",
    "Post-task ratings HRD": "untimed",
    "Post-task ratings RRST": "untimed",
}
# step "physio" control -> the recording kind it needs. task: the task's markers start and stop it; start:
# the runner starts it, the recorder's timer stops it; start_stop: the runner starts it at Start and stops it
# at Done; while_running: the runner starts it just after launching the step's program and stops it a few
# seconds after the program exits (Done also stops it).
CONTROLS = {"task": "task", "start": "timed", "start_stop": "untimed", "while_running": "untimed"}


def now_clock():
    return datetime.datetime.now().replace(microsecond=0)


def write_json(path, data):
    """Atomic write; raises OSError. On Windows, os.replace fails with PermissionError while another process
    has the file open (the other app reading it): tried REPLACE_TRIES times, REPLACE_WAIT_S apart. A write
    that fails leaves no temp file behind."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    for attempt in range(1, REPLACE_TRIES + 1):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == REPLACE_TRIES:
                _remove(tmp)
                raise
            time.sleep(REPLACE_WAIT_S)
        except OSError:
            _remove(tmp)
            raise


def _remove(path):
    try:
        path.unlink()
    except OSError:
        pass


def read_json(path):
    """The file's object, or None (missing, unreadable, not an object)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def parse_time(text):
    try:
        return datetime.datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- runner side

class RunnerLink:
    """What the Session Runner tells the Physio Recorder. Every change rewrites the file; a failed write
    is kept in .error (shown on the step screen), never raised."""

    def __init__(self, session_id, participant, session, path=RUNNER_FILE, now=now_clock):
        self.path, self.now = Path(path), now
        self.data = {"format": FORMAT, "session_id": session_id, "ended": False, "seq": 0,
                     "participant": participant, "session": session, "step": None, "step_title": None,
                     "recording": None, "run": None, "stop": [], "written": None}
        self.error = None

    def _write(self):
        self.data["written"] = self.now().isoformat()
        try:
            write_json(self.path, self.data)
            self.error = None
        except OSError as e:
            self.error = f"could not write {self.path} ({e})"

    def values(self, step_id=None, step_title=None, recording=None, force=False):
        """Participant, session and (if given) the step's recording type. Written with a new seq only
        when something changed, or force (the RA pressed Start): the recorder fills in each seq once, so
        the RA's own edits in the recorder are not overwritten by a step screen being redrawn."""
        new = {"step": step_id, "step_title": step_title, "recording": recording}
        if force or any(self.data[k] != v for k, v in new.items()) or self.data["seq"] == 0:
            self.data.update(new, seq=self.data["seq"] + 1, ended=False)
            self._write()
        return self.data["seq"]

    def start_run(self, run_id, step_id, step_title, recording):
        """The recorder starts this recording (once) when it is checking signals."""
        self.data["run"] = {"id": run_id, "step": step_id, "recording": recording,
                            "requested": self.now().isoformat()}
        self.values(step_id, step_title, recording, force=True)   # writes the run too

    def stop_run(self, run_id):
        """The recorder stops this run if it is recording it. Kept for the whole session, so a later
        write never loses a stop."""
        if run_id not in self.data["stop"]:
            self.data["stop"].append(run_id)
            self._write()

    def end(self, ended=True):
        """Session finished (or closed): the recorder ignores the file from now on."""
        self.data["ended"] = ended
        self._write()


def recorder_status(path=RECORDER_FILE, now=None, stale_s=STATUS_STALE_S):
    """(status dict or None, fresh): what the recorder wrote last, and whether it is recent."""
    data = read_json(path)
    if data is None:
        return None, False
    written = parse_time(data.get("written"))
    now = now or now_clock()
    return data, written is not None and abs((now - written).total_seconds()) <= stale_s


def describe_status(status, fresh, session_id, seq):
    """(text, level) for the runner's step screen; level is ok / wait / bad."""
    if status is None or not fresh:
        return ("Physio Recorder: no answer. Is it open? (It must be the updated Physio Recorder; open it "
                "from the desktop.) Type the values into it by hand if it does not answer."), "bad"
    if status.get("session_id") != session_id or (status.get("applied_seq") or 0) < seq:
        return "Physio Recorder: has not picked up the values yet ...", "wait"
    text = status.get("text") or "values received"
    note = status.get("note")
    return "Physio Recorder: " + text + (f"\n{note}" if note else ""), "ok"


# ---------------------------------------------------------------- recorder side

class Decision:
    """What the recorder should do this tick."""

    def __init__(self, fill=None, start=None, stop=None, note=None):
        self.fill, self.start, self.stop, self.note = fill, start, stop, note

    def __repr__(self):
        return f"Decision(fill={self.fill}, start={self.start}, stop={self.stop}, note={self.note!r})"


EDITABLE = ("idle", "connecting", "checking")   # the recorder's states in which its form may change


def usable(data, now, stale_s=STALE_S):
    """A runner file to act on: right format, session not ended, written recently."""
    if not data or data.get("format") != FORMAT or data.get("ended"):
        return False
    written = parse_time(data.get("written"))
    if written is None or not -60 <= (now - written).total_seconds() <= stale_s:
        return False
    return all(isinstance(data.get(k), str) and re.fullmatch(r"[A-Za-z0-9]+", data[k])
               for k in ("participant", "session"))


class RecorderLink:
    """The Physio Recorder's side. decide() is called on every tick with the runner file's content."""

    def __init__(self, app_started, start_wait_s=START_WAIT_S, stale_s=STALE_S):
        self.app_started = app_started
        self.start_wait_s, self.stale_s = start_wait_s, stale_s
        self.applied = None        # (session_id, seq) last filled in
        self.done_runs = set()     # run ids started, or dropped (never started later)
        self.note = None           # the last thing worth telling the runner / RA

    def applied_seq(self, data):
        return self.applied[1] if data and self.applied and self.applied[0] == data.get("session_id") else 0

    def decide(self, data, now, state, recording_run=None):
        """data: the runner file (or None). state: the recorder's state. recording_run: the run id of the
        recording in progress if the runner started it, else None."""
        d = Decision()
        if not usable(data, now, self.stale_s):
            return d
        key = (data["session_id"], data.get("seq"))
        if key != self.applied:
            if state in EDITABLE:
                d.fill = {k: data.get(k) for k in ("participant", "session", "recording", "step_title")}
                if d.fill["recording"] not in RECORDINGS:
                    d.fill["recording"] = None   # unknown type: leave the recorder's choice
                self.applied = key
                self.note = None
            else:
                d.note = self.note = ("New values from the Session Runner: filled in once this recording "
                                      "has been saved.")
        run = data.get("run")
        stops = data.get("stop") or []
        if isinstance(run, dict) and run.get("id") and run["id"] not in self.done_runs:
            rid, rec = run["id"], run.get("recording")
            requested = parse_time(run.get("requested"))
            if rid in stops or rec not in RECORDINGS or requested is None:
                self.done_runs.add(rid)
            elif requested < self.app_started - datetime.timedelta(seconds=2):
                self.done_runs.add(rid)   # asked for before this recorder was opened: never start it late
            elif (now - requested).total_seconds() > self.start_wait_s:
                self.done_runs.add(rid)
                d.note = self.note = (f"{rec} NOT started: Check signals was not ready within "
                                      f"{self.start_wait_s} s. Click 1 Check signals, then press Start again "
                                      "in the Session Runner.")
            elif state == "checking" and self.applied == key:
                self.done_runs.add(rid)
                d.start = dict(run, participant=data["participant"], session=data["session"])
                d.note = self.note = None
            elif state in ("idle", "connecting"):
                d.note = self.note = (f"The Session Runner asks to start {rec}: click 1 Check signals "
                                      "(it starts once every channel is connected).")
            else:
                d.note = self.note = (f"The Session Runner asks to start {rec}: waiting for the current "
                                      "recording to be saved.")
        if recording_run and recording_run in stops and state == "recording":
            d.stop = recording_run
        return d

    def status(self, data, now, state_text, recording_run=None):
        """What the recorder writes back for the runner."""
        return {"format": FORMAT, "written": now.isoformat(), "pid": os.getpid(),
                "session_id": data.get("session_id") if data else None,
                "applied_seq": self.applied_seq(data), "recording_run": recording_run,
                "text": state_text, "note": self.note}
