"""Session Runner: walks the RA through one lab session, step by step, from a protocol file.

Start it from windows\\session_runner.bat [protocol], or:
    .venv\\Scripts\\pythonw.exe session_runner.py [--protocol full-battery] [--demo]
    .venv\\Scripts\\python.exe session_runner.py --check full-battery   (no window: list what is not set up)

Screens: start (RA initials, participant, session; the mode: real session, short test or tutorials only;
the counterbalanced order) -> device check -> one screen
per protocol step (two lines of instructions, More... for the rest, tick boxes with Tick all, Start opens the
task with participant / session passed in, Done / Problem; one blue primary button; Done opens the next
unfinished step; a list of all steps on the left opens any of them, so the protocol's order is only the
default) -> end summary. A pill at the top shows the Physio Recorder's state (simulated in --demo). Checklist steps (kind "info": questionnaires, blood samples) have tick boxes and
Done only; one step can be the time zero (administration), after which every step's scheduled time shows.
Steps with "physio" hand participant, session and the recording type to the Physio Recorder (handoff.py),
and start / stop the recordings that have no task markers. Session log (text + JSON) per session in the
protocol's log_dir.
"""

import argparse
import ctypes
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import traceback
import urllib.parse
from pathlib import Path

import app_start
import handoff

ROOT = Path(__file__).resolve().parent
PROTOCOL_DIR = ROOT / "protocols"
DEFAULT_LOG_DIR = "logs/session_runner"
PLACEHOLDER = "FILL IN"   # a launch value containing this has not been set up on this PC yet
TOKENS = ("participant", "session", "initials", "ra", "language")   # {participant} etc.; {ra} = {initials}
DEFAULT_LANGUAGE = "english"
DEMO_LAUNCH = {"command": ["notepad.exe"]}
SCRIPT_EXT = (".py", ".ps1", ".bat", ".cmd", ".m")   # command arguments that name a file --check looks for
RULES = ("participant_parity", "session_parity", "ask")   # counterbalance rules
AT_RE = re.compile(r"([+-]?)(\d{1,3})(?:\s*[\u2013-]\s*(\d{1,3}))?\s*min")   # "+20 min", "-60 min", "+10-15 min"

# name -> (shown name, what to do when it is red, USB (VID, PID) or None for the Physio Recorder window)
DEVICES = {
    "physio_recorder": ("Physio Recorder is open", "Open Physio Recorder from the desktop.", None),
    "rrst_teensy": ("RRST device (USB)", "Plug the RRST device's USB cable straight into a USB port on this laptop (not through the hub or extender).", (0x16C0, 0x0483)),
    "sensorbridge": ("Flow sensor SensorBridge (USB)", "Plug the SensorBridge's USB cable into this laptop.",
                     (0x0403, 0x7168)),
}
PHYSIO_TITLE = "Physio Recorder"   # physio_app.py's window title

NOT_STARTED, STARTED, DONE, PROBLEM, SKIPPED = "not started", "started", "done", "problem", "skipped"
FINISHED = (DONE, PROBLEM, SKIPPED)   # the RA has dealt with the step (Next step is allowed)
STEP_KEYS = {"id", "title", "instructions", "more", "prompts", "launch", "type_into_task", "kind", "at", "time_zero",
             "physio", "variants", "tutorial", "after"}
INSTRUCTIONS_MAX = 200   # characters: about two short lines on a 1366x768 screen; longer text goes into "more"
TOP_KEYS = {"name", "order_status", "log_dir", "devices", "participant_digits_only", "steps", "language",
            "counterbalance"}
LAUNCH_KEYS = {"open", "command", "cwd", "pending", "returns"}
RETURNS = ("end", "started")   # the launched program exits when the task ends / once it has started the task
# A step's "after": a program Done opens before the next step (the post-task ratings). It must exit when it is
# finished (exit code 0: the next step opens), so it is a "command" only. Not in Tutorials only.
AFTER_KEYS = {"title", "command", "cwd", "physio"}
AFTER_TITLE = "Post-task ratings"
AFTER_AGAIN = "{title} again"   # the Done button once the after-program has failed: opens it again
AFTER_RUN = ":after"            # open_runs key of an after-program's recording: "<step id>:after"

# Run modes, picked on the start screen. "test": participant 9999, session 901-999 (the next free one on this
# laptop), each step's "test" variant (a short version). "tutorial_only": session 0 (training day), only the
# steps with a "tutorial_only" variant. "real": the session as it is, with each step's tutorial level.
MODES = ("real", "test", "tutorial_only")
MODE_LABELS = {"real": "Real session", "test": "Short test", "tutorial_only": "Tutorials only"}
MODE_TAGS = {"test": "TEST RUN", "tutorial_only": "TUTORIALS ONLY"}   # shown at the top of every screen
TEST_PARTICIPANT = "9999"
TUTORIAL_SESSION = "0"
TEST_SESSION_RE = re.compile(r"9(0[1-9]|[1-9][0-9])")   # 901-999
TUTORIAL_LEVELS = ("full", "reminder", "off")
# The heart signal HRD reads, picked on the start screen (only for a protocol with a step that has a
# "signal_nonin" variant): ECG from the PLUX hub (the command as written) or the Nonin pulse oximeter (the
# step's "signal_nonin" arguments added after the mode's, in every mode). Tutorials only preselects Nonin.
HEART_SIGNALS = ("plux", "nonin")
HEART_SIGNAL_LABELS = {"plux": "ECG (PLUX)", "nonin": "Pulse oximeter (Nonin)"}
NONIN_VARIANT = "signal_nonin"
NONIN_NOTE = "HRD reads the pulse from the Nonin finger clip."
VARIANT_KEYS = ("test", "tutorial_only") + tuple(f"tutorial_{level}" for level in TUTORIAL_LEVELS) + (NONIN_VARIANT,)
NO_SHORT_VERSION = "No short version: runs full length."
# Tutorials only: physiology is recorded only when the RA ticks it (off by default); then nothing is sent to
# the Physio Recorder and the device check does not need it. Other modes: as the protocol says.
PHYSIO_TICK = "Record physiology (Physio Recorder)"
PHYSIO_OFF_NOTE = "Physiology is not recorded (tutorials only): nothing is sent to the Physio Recorder."


class ProtocolError(Exception):
    """A protocol file that cannot be used; the message is shown to the RA as it is."""


# ---------------------------------------------------------------- protocol file

def protocol_names(folder=PROTOCOL_DIR):
    """The protocol files in protocols/, by name (full-battery, rrst-only, ...)."""
    return sorted(p.stem for p in Path(folder).glob("*.json"))


def protocol_path(name_or_path, folder=PROTOCOL_DIR):
    """A protocol name (rrst-only) or a path to a .json file."""
    text = str(name_or_path).strip()
    if text.lower().endswith(".json") or "/" in text or "\\" in text:
        return Path(text)
    return Path(folder) / f"{text}.json"


def safe_log_dir(value, root=ROOT):
    """The log folder (relative to the plux-lsl folder unless absolute); never inside a data folder."""
    path = Path(os.path.expandvars(value))
    if not path.is_absolute():
        path = Path(root) / path
    path = path.resolve()
    if any(part.lower() == "data" for part in path.parts):
        raise ProtocolError(f"log_dir {value!r} is inside a data folder; session logs never go into data.")
    return path


def _strip_notes(value):
    """Keys starting with "_" are notes for whoever edits the file; they are ignored."""
    if isinstance(value, dict):
        return {k: _strip_notes(v) for k, v in value.items() if not str(k).startswith("_")}
    if isinstance(value, list):
        return [_strip_notes(v) for v in value]
    return value


def _check_tokens(text, where, what, problems):
    for token in re.findall(r"\{(\w*)\}", text):
        if token not in TOKENS:
            problems.append(f"{where}: unknown {{{token}}} in {what} (use "
                            + ", ".join("{" + t + "}" for t in TOKENS) + ")")


def _check_launch(launch, where, problems):
    if launch is None:
        return
    if not isinstance(launch, dict) or set(launch) - LAUNCH_KEYS:
        problems.append(f"{where}: launch must be null, {{\"open\": path or URL}} or {{\"command\": [...], "
                        "\"cwd\": ...}} (optional \"pending\", \"returns\")")
        return
    if "pending" in launch and not (isinstance(launch["pending"], str) and launch["pending"].strip()):
        problems.append(f"{where}: launch \"pending\" must say why, e.g. \"web address not known yet\"")
    if launch.get("returns", "end") not in RETURNS:
        problems.append(f"{where}: launch \"returns\" must be \"end\" (the program closes when the task ends) or "
                        "\"started\" (it closes once it has started the task)")
    for value in [launch.get("open"), launch.get("cwd")] + list(launch.get("command") or []):
        if isinstance(value, str):
            _check_tokens(value, where, "launch", problems)
    if ("open" in launch) == ("command" in launch):
        problems.append(f"{where}: launch needs exactly one of \"open\" or \"command\"")
    if "open" in launch and not (isinstance(launch["open"], str) and launch["open"].strip()):
        problems.append(f"{where}: launch \"open\" must be a path")
    if "command" in launch:
        cmd = launch["command"]
        if not (isinstance(cmd, list) and cmd and all(isinstance(c, str) and c for c in cmd)):
            problems.append(f"{where}: launch \"command\" must be a list of strings, e.g. [\"C:\\\\...\\\\python.exe\", "
                            "\"task.py\"]")
    if "cwd" in launch and not isinstance(launch["cwd"], str):
        problems.append(f"{where}: launch \"cwd\" must be a folder path")


def _check_variants(step, where, problems):
    """(variants, tutorial) of a step, cleaned: {variant: [args]} and {"default": level, "<session>": level} or
    None. Problems are added to the list."""
    variants, tutorial = step.get("variants", {}), step.get("tutorial")
    command = isinstance(step.get("launch"), dict) and "command" in step["launch"]
    if not isinstance(variants, dict):
        problems.append(f"{where}: \"variants\" must be an object {{\"test\": [args], \"tutorial_only\": [args], ...}}")
        variants = {}
    clean = {}
    for key, args in variants.items():
        if key not in VARIANT_KEYS:
            problems.append(f"{where}: unknown variant {key!r} (use " + ", ".join(VARIANT_KEYS) + ")")
        elif not (isinstance(args, list) and all(isinstance(a, str) and a for a in args)):
            problems.append(f"{where}: variant \"{key}\" must be a list of texts, e.g. [\"--test-trials\", \"5\"] "
                            "(or [] for nothing)")
        elif any(re.search(r"\{\w*\}", a) for a in args):
            problems.append(f"{where}: variant \"{key}\" is added as written, after the {{tokens}} of the command are "
                            "filled in: no {participant} etc. in it")
        else:
            clean[key] = list(args)
    if variants and not command:
        problems.append(f"{where}: \"variants\" work only with a \"command\" launch (they are added to its arguments)")
    if tutorial is None:
        return clean, None
    if not command:
        problems.append(f"{where}: \"tutorial\" works only with a \"command\" launch (it picks a variant)")
    levels = " / ".join(f'"{level}"' for level in TUTORIAL_LEVELS)
    if isinstance(tutorial, str):
        tutorial = {"default": tutorial}
        if tutorial["default"] not in TUTORIAL_LEVELS:
            problems.append(f"{where}: \"tutorial\" must be {levels}, or by session: "
                            "{\"1\": \"full\", \"default\": \"reminder\"}")
            return clean, None
        return clean, tutorial
    if not isinstance(tutorial, dict):
        problems.append(f"{where}: \"tutorial\" must be {levels}, or by session: "
                        "{\"1\": \"full\", \"default\": \"reminder\"}")
        return clean, None
    ok = True
    for key, level in tutorial.items():
        if key != "default" and not re.fullmatch(r"[1-9][0-9]?", str(key)):
            problems.append(f"{where}: \"tutorial\" key {key!r} must be a session number (1, 2, ...; not 01) or "
                            "\"default\"")
            ok = False
        if level not in TUTORIAL_LEVELS:
            problems.append(f"{where}: \"tutorial\" level {level!r} must be {levels}")
            ok = False
    if "default" not in tutorial:
        problems.append(f"{where}: \"tutorial\" needs a \"default\" (the level of every other session)")
        ok = False
    return clean, (dict(tutorial) if ok else None)


def _check_physio(physio, command, where, problems, what="\"physio\""):
    """A step's (or an after-program's) "physio", cleaned: {"recording", "control", "wait_for_stream"}, or
    None (none, or unusable: problems are added). command: there is a "command" program to run it with."""
    if physio is None:
        return None
    name = what.replace('"physio"', "physio")   # "physio" / after "physio" -> physio / after physio
    if not (isinstance(physio, dict) and not set(physio) - {"recording", "control", "wait_for_stream"}
            and physio.get("recording") in handoff.RECORDINGS
            and physio.get("control", "task") in handoff.CONTROLS
            and re.fullmatch(r"[A-Za-z0-9_-]+", str(physio.get("wait_for_stream", "x")))):
        problems.append(f"{where}: {what} must be {{\"recording\": one of "
                        + ", ".join(handoff.RECORDINGS) + ", \"control\": "
                        + " / ".join(handoff.CONTROLS) + ", optional \"wait_for_stream\": an LSL stream name}")
        return None
    physio = {"recording": physio["recording"], "control": physio.get("control", "task"),
              "wait_for_stream": physio.get("wait_for_stream")}
    if physio["wait_for_stream"] and physio["control"] != "while_running":
        problems.append(f"{where}: {name} \"wait_for_stream\" works only with control \"while_running\"")
    need = handoff.CONTROLS[physio["control"]]
    if handoff.RECORDINGS[physio["recording"]] != need:
        problems.append(f"{where}: {name} control \"{physio['control']}\" needs a {need} recording; "
                        f"{physio['recording']} is {handoff.RECORDINGS[physio['recording']]}")
    if physio["control"] == "while_running" and not command:
        problems.append(f"{where}: {name} control \"while_running\" needs a \"command\" launch (the "
                        "recording runs while that program runs)")
    return physio


def _check_after(after, kind, where, problems):
    """A step's "after" (the program Done opens before the next step), cleaned: {"title", "command", "cwd",
    "physio"} (cwd and physio may be None), or None. Problems are added to the list."""
    if after is None:
        return None
    if not isinstance(after, dict) or set(after) - AFTER_KEYS:
        problems.append(f"{where}: \"after\" must be {{\"command\": [...], \"cwd\": ...}} (optional \"title\", "
                        "\"physio\"): a program that closes when it is finished")
        return None
    n = len(problems)
    if kind == "info":
        problems.append(f"{where}: \"after\" works only on a task step (Done on it opens the program)")
    cmd = after.get("command")
    if "command" not in after:
        problems.append(f"{where}: \"after\" needs \"command\": [\"<program>\", \"arg\", ...]")
    elif not (isinstance(cmd, list) and cmd and all(isinstance(c, str) and c for c in cmd)):
        problems.append(f"{where}: after \"command\" must be a list of strings, e.g. [\"C:\\\\...\\\\pythonw.exe\", "
                        "\"vas_ratings.py\"]")
    cwd = after.get("cwd")
    if cwd is not None and not isinstance(cwd, str):
        problems.append(f"{where}: after \"cwd\" must be a folder path")
    for value in ([cwd] if isinstance(cwd, str) else []) + (cmd if isinstance(cmd, list) else []):
        if isinstance(value, str):
            _check_tokens(value, where, "after", problems)
    title = after.get("title", AFTER_TITLE)
    if not (isinstance(title, str) and 0 < len(title.strip()) <= 40):
        problems.append(f"{where}: after \"title\" must be a short text (shown as \"<title> running...\"), "
                        f"default \"{AFTER_TITLE}\"")
    physio = _check_physio(after.get("physio"), True, where, problems, what="after \"physio\"")
    if physio is not None and physio["control"] != "while_running":
        problems.append(f"{where}: after \"physio\" control must be \"while_running\" (the recording runs while "
                        "the after-program runs)")
    if len(problems) > n:
        return None
    return {"title": title.strip(), "command": list(cmd), "cwd": cwd, "physio": physio}


def after_launch(after):
    """The after-program as a launch ({"command", "cwd"}), for start_launch and launch_problem."""
    return {"command": list(after["command"]), **({"cwd": after["cwd"]} if after.get("cwd") else {})}


def validate_protocol(raw, root=ROOT):
    """The protocol as a clean dict, or ProtocolError listing every problem."""
    if not isinstance(raw, dict):
        raise ProtocolError("The protocol file must contain one JSON object { ... }.")
    raw = _strip_notes(raw)
    problems = [f"unknown setting {k!r}" for k in sorted(set(raw) - TOP_KEYS)]
    name = raw.get("name")
    if not (isinstance(name, str) and name.strip()):
        problems.append("\"name\" missing (e.g. \"Full battery\")")
    digits_only = raw.get("participant_digits_only", False)
    if not isinstance(digits_only, bool):
        problems.append("\"participant_digits_only\" must be true or false")
    devices = raw.get("devices", [])
    if not isinstance(devices, list) or any(d not in DEVICES for d in devices):
        problems.append(f"\"devices\" must be a list of: {', '.join(DEVICES)}")
        devices = []
    steps = raw.get("steps")
    if not (isinstance(steps, list) and steps):
        problems.append("\"steps\" missing or empty")
        steps = []
    seen = set()
    clean_steps = []
    for n, step in enumerate(steps, 1):
        where = f"step {n}"
        if not isinstance(step, dict):
            problems.append(f"{where}: must be an object {{ ... }}")
            continue
        sid = step.get("id")
        if isinstance(sid, str) and re.fullmatch(r"[a-z0-9_-]+", sid):
            where = f"step {n} ({sid})"
            if sid in seen:
                problems.append(f"{where}: id used twice")
            seen.add(sid)
        else:
            problems.append(f"{where}: \"id\" must be lower-case letters, digits, - or _ (e.g. \"hrd\")")
        problems += [f"{where}: unknown setting {k!r}" for k in sorted(set(step) - STEP_KEYS)]
        for key in ("title", "instructions"):
            if not (isinstance(step.get(key), str) and step[key].strip()):
                problems.append(f"{where}: \"{key}\" missing")
        more = step.get("more", "")
        if not isinstance(more, str):
            problems.append(f"{where}: \"more\" must be a text (shown behind More... on the step screen)")
            more = ""
        prompts = step.get("prompts", [])
        if not (isinstance(prompts, list) and all(isinstance(p, str) and p.strip() for p in prompts)):
            problems.append(f"{where}: \"prompts\" must be a list of texts")
            prompts = []
        if "launch" not in step:
            problems.append(f"{where}: \"launch\" missing (null if nothing is opened)")
        _check_launch(step.get("launch"), where, problems)
        typed = step.get("type_into_task", [])
        if not (isinstance(typed, list) and all(isinstance(t, list) and len(t) == 2 and all(isinstance(x, str)
                                                                                         for x in t) for t in typed)):
            problems.append(f"{where}: \"type_into_task\" must be a list of [\"what the task asks\", \"value\"] pairs")
            typed = []
        for _, value in typed:
            _check_tokens(value, where, "type_into_task", problems)
        kind = step.get("kind", "task")
        if kind not in ("task", "info"):
            problems.append(f"{where}: \"kind\" must be \"task\" or \"info\" (a checklist step)")
        at = step.get("at")
        if at is not None and not (isinstance(at, str) and 0 < len(at.strip()) <= 40):
            problems.append(f"{where}: \"at\" must be a short text: \"+20 min\", \"-60 min\", \"+10-15 min\" (a clock "
                            "time shows after time zero) or e.g. \"after effort\" (shown as it is)")
            at = None
        time_zero = step.get("time_zero", False)
        if not isinstance(time_zero, bool):
            problems.append(f"{where}: \"time_zero\" must be true or false")
            time_zero = False
        command = isinstance(step.get("launch"), dict) and "command" in step["launch"]
        physio = _check_physio(step.get("physio"), command, where, problems)
        if kind == "info" and (step.get("launch") is not None or physio is not None):
            problems.append(f"{where}: a \"kind\": \"info\" step opens nothing (launch null, no physio)")
        variants, tutorial = _check_variants(step, where, problems)
        after = _check_after(step.get("after"), kind, where, problems)
        clean_steps.append({"id": sid, "title": step.get("title"), "instructions": step.get("instructions"),
                            "more": more.strip(), "prompts": prompts, "launch": step.get("launch"), "type_into_task": typed,
                            "kind": kind, "at": at.strip() if at else None, "time_zero": time_zero,
                            "physio": physio, "variants": variants, "tutorial": tutorial, "after": after})
    if sum(s["time_zero"] for s in clean_steps) > 1:
        problems.append("only one step can have \"time_zero\": true")
    language = raw.get("language", DEFAULT_LANGUAGE)
    if not (isinstance(language, str) and re.fullmatch(r"[A-Za-z]+", language)):
        problems.append("\"language\" must be a word, e.g. \"english\"")
    counterbalance = raw.get("counterbalance")
    if counterbalance is not None:
        ids = [s["id"] for s in clean_steps]
        cb_steps = counterbalance.get("steps") if isinstance(counterbalance, dict) else None
        if not (isinstance(counterbalance, dict) and not set(counterbalance) - {"steps", "rule"}
                and isinstance(cb_steps, list) and len(cb_steps) == 2 and len(set(cb_steps)) == 2
                and all(c in ids for c in cb_steps)):
            problems.append("\"counterbalance\" must be {\"steps\": [two step ids], \"rule\": "
                            + " / ".join(RULES) + "}")
            counterbalance = None
        elif counterbalance.get("rule") not in RULES:
            problems.append("counterbalance \"rule\" must be one of: " + ", ".join(RULES))
            counterbalance = None
        else:
            counterbalance = {"steps": list(cb_steps), "rule": counterbalance["rule"]}
    try:
        log_dir = safe_log_dir(raw.get("log_dir") or DEFAULT_LOG_DIR, root)
    except ProtocolError as e:
        problems.append(str(e))
        log_dir = None
    if problems:
        raise ProtocolError("The protocol file has problems:\n- " + "\n- ".join(problems))
    return {"name": name.strip(), "order_status": raw.get("order_status", ""), "log_dir": log_dir,
            "devices": devices, "participant_digits_only": digits_only, "steps": clean_steps,
            "language": language, "counterbalance": counterbalance}


def load_protocol(name_or_path, folder=PROTOCOL_DIR, root=ROOT, demo=False):
    """Read and check a protocol file. demo: every launch (and after-program) opens Notepad instead."""
    path = protocol_path(name_or_path, folder)
    if not path.is_file():
        names = ", ".join(protocol_names(folder)) or "none"
        raise ProtocolError(f"Protocol file not found: {path}\nAvailable in {folder}: {names}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as e:
        raise ProtocolError(f"Could not read the protocol file {path}: {e}")
    except json.JSONDecodeError as e:
        raise ProtocolError(f"The protocol file {path} is not valid JSON (line {e.lineno}, column {e.colno}): {e.msg}")
    protocol = validate_protocol(raw, root)
    protocol["file"] = str(path)
    if demo:
        for step in protocol["steps"]:
            if step["launch"] is not None:
                step["launch"] = dict(DEMO_LAUNCH)
            if step["after"] is not None:
                step["after"] = dict(step["after"], command=list(DEMO_LAUNCH["command"]), cwd=None)
    return protocol


def token_values(who, language=DEFAULT_LANGUAGE):
    """What {participant}, {session}, {initials} / {ra} and {language} stand for."""
    return {"participant": who["participant"], "session": who["session"], "initials": who["initials"],
            "ra": who["initials"], "language": language}


def fill(template, who, quote=False):
    """{participant}, {session}, {initials} (also {ra}) and {language} replaced by their values (the tokens
    who has; others are left as they are). quote: URL-encode each value (a web address)."""
    values = dict(who)
    if "initials" in values:
        values.setdefault("ra", values["initials"])
    for token in TOKENS:
        if token in values:
            value = str(values[token])
            template = template.replace("{" + token + "}", urllib.parse.quote(value, safe="") if quote else value)
    return template


def is_url(value):
    return bool(re.match(r"https?://", str(value).strip(), re.IGNORECASE))


def filled_launch(launch, values, extra=()):
    """The launch with every {token} replaced: in each command argument, the folder, and an "open" path or
    web address (URL-encoded there). extra: arguments added after the command's own, as they are (a step's
    variant for this mode, from launch_args)."""
    if launch is None:
        return None
    out = dict(launch)
    if extra and "command" not in out:
        raise ValueError("extra arguments need a \"command\" launch")
    if "open" in out:
        out["open"] = fill(out["open"], values, quote=is_url(out["open"]))
    if "command" in out:
        out["command"] = [fill(c, values) for c in out["command"]] + list(extra)
    if out.get("cwd"):
        out["cwd"] = fill(out["cwd"], values)
    return out


def passes_values(step):
    """The step's launch hands the participant to the task by itself (a {participant} in it)."""
    launch = step["launch"] or {}
    texts = [launch.get("open", ""), launch.get("cwd", "")] + list(launch.get("command", []))
    return any("{participant}" in t for t in texts if t)


# ---------------------------------------------------------------- counterbalancing and schedule

def counterbalance_order(counterbalance, who, choice=None):
    """(order of the two steps, reason text). The steps as listed in the protocol for an odd participant
    (participant_parity) or session (session_parity), reversed for an even one; "ask": choice 0 = as
    listed, 1 = reversed (picked on the start screen). Raises ValueError with a message for the RA."""
    steps, rule = counterbalance["steps"], counterbalance["rule"]
    if rule == "ask":
        if choice not in (0, 1):
            raise ValueError("Order: pick which task comes first")
        return (list(steps) if choice == 0 else steps[::-1]), "picked by the RA"
    field = "participant" if rule == "participant_parity" else "session"
    digit = re.search(r"([0-9])$", who.get(field, ""))
    if digit is None:
        raise ValueError(f"{field.capitalize()}: must end in a digit (it sets the order of the tasks)")
    odd = int(digit.group(1)) % 2 == 1
    return (list(steps) if odd else steps[::-1]), f"{field} {who[field]} is {'odd' if odd else 'even'}"


def apply_counterbalance(protocol, order, reason):
    """The protocol with the counterbalanced steps in this order. The steps swap places in the list; each
    place keeps its scheduled time ("at"), so the first task is always at the first place's time."""
    cb = protocol["counterbalance"]
    steps = protocol["steps"]
    by_id = {s["id"]: s for s in steps}
    places = [i for i, s in enumerate(steps) if s["id"] in cb["steps"]]
    new = list(steps)
    for place, sid in zip(places, order):
        new[place] = dict(by_id[sid], at=steps[place]["at"])
    result = {"rule": cb["rule"], "steps": list(cb["steps"]), "order": list(order), "reason": reason}
    return dict(protocol, steps=new, counterbalance_result=result)


def order_text(protocol, order):
    titles = {s["id"]: s["title"] for s in protocol["steps"]}
    return " first, then ".join(titles[i] for i in order)


def at_minutes(at):
    """Minutes from time zero of an "at" text ("+10-15 min" -> 10, "-60 min" -> -60), or None."""
    m = AT_RE.fullmatch((at or "").strip())
    if not m:
        return None
    return -int(m.group(2)) if m.group(1) == "-" else int(m.group(2))


def scheduled_time(at, time_zero):
    """The clock time of a step scheduled "at" minutes from time zero (None before time zero)."""
    minutes = at_minutes(at)
    if time_zero is None or minutes is None:
        return None
    return time_zero + datetime.timedelta(minutes=minutes)


def elapsed_text(since, now):
    """h:mm since a time."""
    secs = max(0, int((now - since).total_seconds()))
    return f"{secs // 3600}:{secs // 60 % 60:02d}"


# ---------------------------------------------------------------- start screen input

def validate_start(initials, participant, session, digits_only=False, mode="real"):
    """(values, problems): the start screen's three fields, cleaned, and what is wrong with them.
    digits_only: the protocol's participant_digits_only. Then the participant must be exactly 4 digits
    (0001-9999): RRST names its files RRST_%04d, so "1" and "0001" would not match the other tasks' files.
    mode: "real" (session 1-99), "test" (participant 9999, session 901-999) or "tutorial_only" (session 0)."""
    if mode not in MODES:
        raise ValueError(f"unknown mode {mode!r}")
    initials, participant, session = (str(x or "").strip() for x in (initials, participant, session))
    problems = []
    if not re.fullmatch(r"[A-Za-z]{2,4}", initials):
        problems.append("RA initials: 2 to 4 letters, e.g. JD")
    if mode == "test" and participant != TEST_PARTICIPANT:
        problems.append(f"Participant: {TEST_PARTICIPANT} in a short test")
    elif digits_only and not (re.fullmatch(r"[0-9]{4}", participant) and participant != "0000"):
        problems.append("Participant: exactly 4 digits, e.g. 0007")
    elif not re.fullmatch(r"[A-Za-z0-9]{1,20}", participant):
        problems.append("Participant ID: letters and digits only (no spaces, dashes or underscores), e.g. 0123")
    if mode == "test":
        if not TEST_SESSION_RE.fullmatch(session):
            problems.append("Session: 901 to 999 in a short test (filled in by itself)")
    elif mode == "tutorial_only":
        if session != TUTORIAL_SESSION:
            problems.append(f"Session: {TUTORIAL_SESSION} (training day) in tutorials only")
    elif not re.fullmatch(r"[1-9][0-9]?", session):
        problems.append("Session: a number from 1 to 99 (type 1, not 01)")
    return {"initials": initials.upper(), "participant": participant, "session": session}, problems


def next_test_session(log_dir):
    """The session number for the next short test on this laptop: 900 + 1 + the highest test session in the
    Session Runner's logs (sub-9999_ses-9NN; demo runs count too, so a number is never used twice), "901"
    when there is none (or no log folder). None when 901-999 are all used."""
    pattern = re.compile(rf"session-runner_sub-{TEST_PARTICIPANT}_ses-({TEST_SESSION_RE.pattern})_")
    used = [0]
    try:
        for path in Path(log_dir).iterdir():
            m = pattern.match(path.name)
            if m:
                used.append(int(m.group(1)) - 900)
    except OSError:   # no log folder yet (or not a folder): no test session so far
        pass
    n = max(used) + 1
    return str(900 + n) if n <= 99 else None


TEST_SESSIONS_USED_UP = ("Short test: the test sessions 901-999 are all used on this laptop. Tell the researcher "
                         "(old test logs can be moved out of the log folder).")


def mode_fields(mode, log_dir):
    """{"participant": value or None, "session": value or None}: the start screen fields this mode fills in
    (and locks); None = the RA types it. Raises ValueError when the test sessions are used up."""
    if mode == "test":
        session = next_test_session(log_dir)
        if session is None:
            raise ValueError(TEST_SESSIONS_USED_UP)
        return {"participant": TEST_PARTICIPANT, "session": session}
    if mode == "tutorial_only":
        return {"participant": None, "session": TUTORIAL_SESSION}
    return {"participant": None, "session": None}


def steps_for_mode(protocol, mode):
    """The protocol for a session in this mode. Tutorials only: just the steps with a "tutorial_only"
    variant (every other step, checklists included, is left out), without their after-programs (no
    post-task ratings on a training day). Other modes: the protocol as it is (a short test runs the
    after-programs too). Raises ValueError (a message for the RA) when tutorials only would leave no step."""
    if mode != "tutorial_only":
        return protocol
    steps = [dict(s, after=None) for s in protocol["steps"] if "tutorial_only" in (s.get("variants") or {})]
    if not steps:
        raise ValueError(f"{protocol['name']} has no tutorial steps: pick another protocol or mode")
    return dict(protocol, steps=steps)


def uses_heart_signal(protocol):
    """A step of the protocol has a "signal_nonin" variant: the start screen asks for the heart signal."""
    return any(NONIN_VARIANT in (s.get("variants") or {}) for s in protocol["steps"])


def heart_signal_for_mode(mode, picked=None):
    """The heart signal the start screen shows: the RA's own pick once they have clicked one (it then stays,
    whatever the mode), else the mode's default: Nonin in Tutorials only, ECG (PLUX) otherwise."""
    if picked in HEART_SIGNALS:
        return picked
    return "nonin" if mode == "tutorial_only" else "plux"


def physio_on(mode, record_physio):
    """The runner talks to the Physio Recorder: always outside Tutorials only; there only when ticked."""
    return mode != "tutorial_only" or bool(record_physio)


def without_physio(protocol):
    """The protocol with nothing for the Physio Recorder: no step (or after-program) recording, so no hand-off
    and no recording requests, and no physio_recorder in the device check. Steps that had a recording keep
    "physio_off": True (their screen says it is not recorded). The protocol given is not changed."""
    steps = [dict(s, physio=None, physio_off=bool(s["physio"]),
                  after=dict(s["after"], physio=None) if s.get("after") else s.get("after"))
             for s in protocol["steps"]]
    return dict(protocol, steps=steps, devices=[d for d in protocol["devices"] if d != "physio_recorder"])


def session_plan(protocol, fields, mode="real", choice=None, heart_signal="plux", record_physio=False):
    """(protocol for this session, who, order line for the confirmation) from the start screen's fields
    (initials, participant, session) in this mode: checked, counterbalanced, then the mode's steps.
    heart_signal: the start screen's pick, kept as the plan's "heart_signal" (None when no step uses it).
    record_physio: the Tutorials only tick; physiology off strips the plan of every recording (without_physio).
    The plan's "physio" says which. Raises ValueError with what to fix."""
    if heart_signal not in HEART_SIGNALS:
        raise ValueError(f"unknown heart signal {heart_signal!r}")
    who, problems = validate_start(*fields, digits_only=protocol["participant_digits_only"], mode=mode)
    if problems:
        raise ValueError("\n".join(problems))
    order_line = ""
    if protocol["counterbalance"]:
        order, reason = counterbalance_order(protocol["counterbalance"], who, choice)
        protocol = apply_counterbalance(protocol, order, reason)
        order_line = f"\nOrder: {order_text(protocol, order)} ({reason})"
    plan = steps_for_mode(protocol, mode)
    physio = physio_on(mode, record_physio)
    if not physio:
        plan = without_physio(plan)
    return dict(plan, heart_signal=heart_signal if uses_heart_signal(plan) else None, physio=physio), who, order_line


def tutorial_level(step, session):
    """The step's tutorial level ("full", "reminder", "off") in this session, or None (no "tutorial")."""
    tutorial = step.get("tutorial")
    if not tutorial:
        return None
    return tutorial.get(str(session), tutorial["default"])


def step_args(step, mode, session, signal="plux"):
    """The arguments added to the step's command in this mode: the "test" / "tutorial_only" variant, or in a
    real session the variant of the step's tutorial level ("tutorial_<level>"). No such variant: nothing.
    signal "nonin" (the heart signal for HRD): then the step's "signal_nonin" variant, in any mode ("plux" or
    None: the command as written)."""
    if signal not in HEART_SIGNALS + (None,):
        raise ValueError(f"unknown heart signal {signal!r}")
    variants = step.get("variants") or {}
    if mode == "real":
        level = tutorial_level(step, session)
        args = list(variants.get(f"tutorial_{level}", [])) if level else []
    else:
        args = list(variants.get(mode, []))
    return args + (list(variants.get(NONIN_VARIANT, [])) if signal == "nonin" else [])


def launch_args(step, mode, session, demo=False, signal="plux"):
    """What Start adds to the launch: step_args, or nothing in demo mode (Notepad gets no task arguments)."""
    return [] if demo else step_args(step, mode, session, signal)


def heart_signal_note(step, signal):
    """The step screen's line for a step that reads the Nonin (signal "nonin" and a "signal_nonin" variant)."""
    return NONIN_NOTE if signal == "nonin" and NONIN_VARIANT in (step.get("variants") or {}) else None


def mode_note(step, mode):
    """The step screen's line for a task with no short version in a short test, else None."""
    if mode == "test" and step["kind"] == "task" and "test" not in (step.get("variants") or {}):
        return NO_SHORT_VERSION
    return None


def args_note(args, demo=False):
    """A small line on the step screen: what Start adds to the command (None when nothing)."""
    if not args:
        return None
    return ("Real session adds to the command: " if demo else "Added to the command: ") + " ".join(args)


# ---------------------------------------------------------------- launching

def desktop():
    """The current user's Desktop folder (where the laptops' task shortcuts are)."""
    return os.path.join(os.environ.get("USERPROFILE", os.path.expanduser("~")), "Desktop")


def resolve_open(value):
    """An "open" value: a bare file name ("HRD (Heart Rate Discrimination).lnk", or a web task's internet
    shortcut "Task.url") is looked up on the current user's Desktop; a path (with a folder) is used as it is.
    %VARS% are expanded."""
    value = os.path.expandvars(value)
    return value if os.path.dirname(value) else os.path.join(desktop(), value)


def launch_pending(launch):
    """The protocol's reason when this launch is declared "pending" (not known yet, e.g. a web address
    still to come), else None. --check reports it as WARN, not TODO."""
    return (launch or {}).get("pending")


def launch_scripts(launch):
    """Command arguments that name a script file (.py, .ps1, .bat, ...), as paths (relative ones in cwd)."""
    cwd = os.path.expandvars(launch.get("cwd") or "")
    paths = []
    for arg in launch.get("command", [])[1:]:
        arg = os.path.expandvars(arg)
        if arg.lower().endswith(SCRIPT_EXT) and "{" not in arg:
            paths.append(arg if os.path.isabs(arg) or not cwd else os.path.join(cwd, arg))
    return paths


def launch_problem(launch):
    """None if the launch target can be started, else a message for the RA."""
    if launch is None:
        return None
    pending = launch_pending(launch)
    if pending:
        return (f"This step cannot be opened from here yet ({pending}). Open it by hand if the researcher has "
                "told you how, or Skip... with a reason.")
    values = [launch.get("open", "")] + list(launch.get("command", [])) + [launch.get("cwd", "")]
    if any(PLACEHOLDER in v for v in values):
        return ("This step's launch target has not been set up on this laptop yet (protocol file says "
                f"'{PLACEHOLDER}'). Open the task from its desktop shortcut instead, and tell the researcher.")
    if "open" in launch:
        if is_url(launch["open"]):
            return None   # a web address: opened in the default browser
        path = Path(resolve_open(launch["open"]))
        if not path.exists():
            return f"Cannot find {path}. Open the task from its desktop shortcut instead, and tell the researcher."
    else:
        exe = os.path.expandvars(launch["command"][0])
        if not (Path(exe).is_file() if os.path.dirname(exe) else shutil.which(exe)):
            return f"Cannot find the program {exe}. Open the task from its desktop shortcut instead, and tell the researcher."
        for script in launch_scripts(launch):
            if not Path(script).is_file():
                return f"Cannot find {script}. Open the task from its desktop shortcut instead, and tell the researcher."
    cwd = launch.get("cwd")
    if cwd and not Path(os.path.expandvars(cwd)).is_dir():
        return f"Cannot find the folder {cwd}. Tell the researcher."
    return None


def start_launch(launch, values=None, extra=()):
    """Open the launch target without waiting for it, with {participant} etc. replaced by values (a dict
    from token_values; None: as written) and the extra arguments added (launch_args). Returns the Popen of a
    "command" launch (None for "open"). Raises OSError (message for the RA) on failure."""
    problem = launch_problem(launch)
    if problem:
        raise OSError(problem)
    launch = filled_launch(launch, values if values is not None else {}, extra)
    if "open" in launch:
        if is_url(launch["open"]):
            os.startfile(launch["open"].strip())   # the default browser
        else:
            os.startfile(resolve_open(launch["open"]))   # .lnk, .url, .bat, .exe: as a double-click would
        return None
    cmd = [os.path.expandvars(c) for c in launch["command"]]
    cwd = os.path.expandvars(launch["cwd"]) if launch.get("cwd") else None
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)   # a console task gets its own window
    return subprocess.Popen(cmd, cwd=cwd, creationflags=flags)


# ---------------------------------------------------------------- device check (read-only)

def window_titles():
    """Titles of all top-level windows (Windows only; empty elsewhere)."""
    if not hasattr(ctypes, "windll"):
        return []
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    titles = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        n = user32.GetWindowTextLengthW(hwnd)
        if n:
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            titles.append(buf.value)
        return True

    user32.EnumWindows(each, 0)
    return titles


def usb_ports():
    """(vid, pid) of every USB serial port present."""
    from serial.tools import list_ports
    return [(p.vid, p.pid) for p in list_ports.comports()]


def check_devices(names, titles=None, ports=None):
    """{name: (ok, detail)} for the protocol's devices. titles/ports: injected by tests."""
    results = {}
    title_error = port_error = None
    try:
        if titles is None and "physio_recorder" in names:
            titles = window_titles()
    except Exception as e:  # noqa: BLE001  (a failed check is shown red, never a crash)
        titles, title_error = None, e
    try:
        if ports is None and any(DEVICES[n][2] for n in names):
            ports = usb_ports()
    except Exception as e:  # noqa: BLE001
        ports, port_error = None, e
    for name in names:
        shown, hint, usb = DEVICES[name]
        if usb is None:
            if titles is None:
                results[name] = (False, f"could not check ({title_error}). {hint}")
            else:
                ok = PHYSIO_TITLE in titles
                results[name] = (ok, "window found" if ok else f"no Physio Recorder window. {hint}")
        else:
            if ports is None:
                results[name] = (False, f"could not check ({port_error}). {hint}")
            else:
                ok = tuple(usb) in ports
                results[name] = (ok, "found" if ok else f"not found ({usb[0]:04X}:{usb[1]:04X}). {hint}")
    return results


# ---------------------------------------------------------------- session state and log

def stamp(t):
    return t.strftime("%Y%m%d-%H%M%S")


def log_paths(log_dir, participant, session, t, demo=False):
    """(text, json) log paths that do not exist yet: session-runner_sub-P_ses-S_YYYYMMDD-HHMMSS[_demo]."""
    base = f"session-runner_sub-{participant}_ses-{session}_{stamp(t)}" + ("_demo" if demo else "")
    stem, n = base, 2
    while (Path(log_dir) / f"{stem}.txt").exists() or (Path(log_dir) / f"{stem}.json").exists():
        stem, n = f"{base}-{n}", n + 1
    return Path(log_dir) / f"{stem}.txt", Path(log_dir) / f"{stem}.json"


def clock():
    return datetime.datetime.now().replace(microsecond=0)


class Session:
    """What happened in one session. Every change is appended to the text log and the JSON is rewritten,
    so a crash loses nothing. A failing log write never stops the session: log_error says why."""

    def __init__(self, protocol, who, demo=False, now=clock, mode="real"):
        self.protocol, self.who, self.demo, self.now, self.mode = protocol, dict(who), demo, now, mode
        self.started = now()
        self.ended, self.end_reason = None, None
        self.devices = None
        self.events = []
        self.log_error = None
        self.time_zero = None   # when the time-zero step (administration) was marked Done
        self.steps = [{"id": s["id"], "title": s["title"], "status": NOT_STARTED, "attempts": [], "notes": [],
                       **({"after": []} if s.get("after") else {})}   # after-program attempts (post-task ratings)
                      for s in protocol["steps"]]
        self.txt_path, self.json_path = log_paths(protocol["log_dir"], who["participant"], who["session"],
                                                  self.started, demo)
        signal = protocol.get("heart_signal")
        self.event("SESSION", None, f"protocol {protocol['name']} ({Path(protocol.get('file', '?')).name}); "
                   f"RA {who['initials']}, "
                   f"participant {who['participant']}, session {who['session']}; mode {mode}"
                   + (f" ({MODE_TAGS[mode]})" if mode in MODE_TAGS else "")
                   + (f"; heart signal {signal}" if signal else "") + ("; DEMO MODE" if demo else ""))
        if not protocol.get("physio", True):
            self.event("PHYSIO", None, "off (tutorials only)")
        cb = protocol.get("counterbalance_result")
        if cb:
            self.event("ORDER", None, f"counterbalanced ({cb['rule']}): {' then '.join(cb['order'])} "
                                      f"({cb['reason']})")

    @property
    def session_id(self):
        """The log files' name: unique per session (used by the Physio Recorder hand-off)."""
        return self.txt_path.stem

    def step(self, step_id):
        return next(s for s in self.steps if s["id"] == step_id)

    def position(self, step_id):
        """0-based place of a step in the protocol's order."""
        return next(i for i, s in enumerate(self.steps) if s["id"] == step_id)

    def goto(self, from_id, to_id):
        """The RA opened a step from the step list instead of with Next / Back. Logged as GOTO unless it is
        what Back (the previous step) or Next step (the next one, once this step is finished) would have
        done. Returns True when logged."""
        i, j = self.position(from_id), self.position(to_id)
        if j == i or j == i - 1 or (j == i + 1 and self.step(from_id)["status"] in FINISHED):
            return False
        self.event("GOTO", to_id, f"opened out of order: from step {i + 1} ({from_id}, "
                                  f"{self.step(from_id)['status']}) to step {j + 1} ({to_id})")
        return True

    def next_open(self, step_id):
        """The step to show after this one is finished (Done, Skip): the next unfinished step below it in the
        protocol's order, else the first unfinished one above it (opened out of order earlier); None when every
        step is finished (then the end screen follows)."""
        i = self.position(step_id)
        later_then_earlier = self.steps[i + 1:] + self.steps[:i]
        return next((s["id"] for s in later_then_earlier if s["status"] not in FINISHED), None)

    def open_steps(self):
        """(id, status) of the steps not finished yet: never started, or started without Done / Problem / Skip."""
        return [(s["id"], s["status"]) for s in self.steps if s["status"] not in FINISHED]

    def run_order(self):
        """Step ids in the order they were first started (the protocol's order is only the default)."""
        return [e["step"] for e in self.events if e["event"] == "START"]

    def started_out_of_order(self):
        """True when the steps were first started in another order than the protocol's."""
        order = self.run_order()
        return order != [s["id"] for s in self.steps if s["id"] in order]

    def completion(self):
        """The end reason for the end screen: says which steps are not finished, whatever order they ran in."""
        missing = self.open_steps()
        if not missing:
            return "completed: all steps shown"
        return "end screen with steps not finished: " + ", ".join(f"{sid} ({status})" for sid, status in missing)

    def event(self, kind, step_id, text):
        t = self.now()
        self.events.append({"time": t.isoformat(), "event": kind, "step": step_id, "text": text})
        line = f"{t:%Y-%m-%d %H:%M:%S}  {kind:<8} " + (f"[{step_id}] " if step_id else "") + text
        self._write(line)

    def _write(self, line):
        try:
            self.txt_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.txt_path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
            tmp = self.json_path.with_name(self.json_path.name + ".tmp")
            tmp.write_text(json.dumps(self.to_dict(), indent=2), encoding="utf-8")
            os.replace(tmp, self.json_path)
            self.log_error = None
        except OSError as e:
            self.log_error = f"SESSION LOG NOT SAVED ({e}). Write things down on paper and tell the researcher."

    def record_devices(self, results, skip_reason=None):
        all_ok = all(ok for ok, _ in results.values())
        self.devices = {"results": {k: {"ok": ok, "detail": d} for k, (ok, d) in results.items()},
                        "all_ok": all_ok, "skip_reason": skip_reason}
        text = ", ".join(f"{k} {'OK' if ok else 'MISSING'}" for k, (ok, _) in results.items()) or "none required"
        if skip_reason:
            self.event("DEVICES", None, f"{text}; CONTINUED WITHOUT ALL GREEN: {skip_reason}")
        else:
            self.event("DEVICES", None, text)

    def start(self, step_id, by_hand=False, extra_args=None):
        """by_hand: the launch failed and the RA opened the task from its desktop shortcut. extra_args: what
        this mode added to the launched command (None: nothing was launched from here)."""
        s = self.step(step_id)
        n = len(s["attempts"]) + 1
        s["attempts"].append({"n": n, "started": self.now().isoformat(), "ended": None, "outcome": None,
                              "opened_by_hand": by_hand, "extra_args": extra_args})
        s["status"] = STARTED
        self.event("REPEAT" if n > 1 else "START", step_id, f"attempt {n}" + (" (repeat)" if n > 1 else "")
                   + (" (task opened by hand)" if by_hand else "")
                   + (f"; added: {' '.join(extra_args)}" if extra_args else ""))
        return n

    def _close_attempt(self, s, outcome):
        if s["attempts"] and s["attempts"][-1]["outcome"] is None:
            s["attempts"][-1].update(ended=self.now().isoformat(), outcome=outcome)

    def done(self, step_id):
        s = self.step(step_id)
        self._close_attempt(s, DONE)
        s["status"] = DONE
        self.event("DONE", step_id, f"after {len(s['attempts'])} attempt(s)")
        spec = next((p for p in self.protocol["steps"] if p["id"] == step_id), {})
        if spec.get("time_zero") and self.time_zero is None:
            self.time_zero = self.now()
            self.event("TIMEZERO", step_id, f"time zero at {self.time_zero:%H:%M:%S}: scheduled times count from here")

    def exited(self, step_id, attempt, code, returns="end"):
        """The launched program of this attempt has exited with this code."""
        s = self.step(step_id)
        for a in s["attempts"]:
            if a["n"] == attempt:
                a["exit_code"] = code
        what = "launcher" if returns == "started" else "task program"
        self.event("EXIT", step_id, f"attempt {attempt}: {what} exited with code {code}")

    def after_title(self, step_id):
        spec = next((p for p in self.protocol["steps"] if p["id"] == step_id), {})
        return (spec.get("after") or {}).get("title", AFTER_TITLE)

    def after_start(self, step_id):
        """The step's after-program (post-task ratings) was opened after Done: a numbered attempt of its own,
        in the step's "after" list (the task's own attempts are unchanged). Returns its number."""
        s = self.step(step_id)
        runs = s.setdefault("after", [])
        n = len(runs) + 1
        runs.append({"n": n, "started": self.now().isoformat(), "ended": None, "exit_code": None})
        self.event("AFTER", step_id, f"{self.after_title(step_id)} attempt {n} opened")
        return n

    def _after_attempt(self, step_id, attempt):
        return next(a for a in self.step(step_id)["after"] if a["n"] == attempt)

    def after_exited(self, step_id, attempt, code):
        self._after_attempt(step_id, attempt).update(ended=self.now().isoformat(), exit_code=code)
        self.event("EXIT", step_id, f"{self.after_title(step_id)} attempt {attempt}: exited with code {code}")

    def after_launch_failed(self, step_id, attempt, message):
        self._after_attempt(step_id, attempt).update(ended=self.now().isoformat(), error=message)
        self.event("NOLAUNCH", step_id, f"{self.after_title(step_id)} attempt {attempt} could not be opened: "
                                        f"{message}")

    def after_summary(self, step_id):
        """For the end summary: the latest after-program attempt if it did not end with exit code 0, else ""."""
        runs = self.step(step_id).get("after") or []
        if not runs:
            return ""
        last, title = runs[-1], self.after_title(step_id)
        if last.get("error"):
            return f"{title} not opened ({last['error']})"
        if last["ended"] is None:
            return f"{title} still running"
        return "" if last["exit_code"] == 0 else f"{title} not finished (exit code {last['exit_code']})"

    def physio(self, step_id, text):
        """What was sent to the Physio Recorder."""
        self.event("PHYSIO", step_id, text)

    def problem(self, step_id, note):
        note = " ".join(str(note).split())
        if not note:
            raise ValueError("a problem needs a note")
        s = self.step(step_id)
        self._close_attempt(s, PROBLEM)
        s["status"] = PROBLEM
        s["notes"].append(note)
        self.event("PROBLEM", step_id, note)

    def skip(self, step_id, reason):
        reason = " ".join(str(reason).split())
        if not reason:
            raise ValueError("a skip needs a reason")
        s = self.step(step_id)
        self._close_attempt(s, SKIPPED)
        s["status"] = SKIPPED
        s["notes"].append("skipped: " + reason)
        self.event("SKIP", step_id, reason)

    def launch_failed(self, step_id, message):
        self.event("NOLAUNCH", step_id, message)

    def finish(self, reason):
        if self.ended is None:
            self.ended, self.end_reason = self.now(), reason
            self.event("END", None, reason)

    def reopen(self):
        """Back from the end screen: the session goes on."""
        if self.ended is not None:
            self.ended, self.end_reason = None, None
            self.event("REOPEN", None, "back from the end screen")

    def summary(self):
        """One row per step for the end screen: title, status, attempts, first start, last end, notes."""
        rows = []
        for s in self.steps:
            first = s["attempts"][0]["started"][11:16] if s["attempts"] else ""
            ends = [a["ended"] for a in s["attempts"] if a["ended"]]
            notes = s["notes"] + [n for n in [self.after_summary(s["id"])] if n]
            rows.append((s["title"], s["status"], len(s["attempts"]), first, ends[-1][11:16] if ends else "",
                         "; ".join(notes)))
        return rows

    def to_dict(self):
        p = self.protocol
        return {"protocol": p["name"], "protocol_file": Path(p.get("file", "?")).name,
                "order_status": p.get("order_status"), "counterbalance": p.get("counterbalance_result"),
                "time_zero": self.time_zero.isoformat() if self.time_zero else None,
                "demo": self.demo, "mode": self.mode, "heart_signal": p.get("heart_signal"),
                "physio": p.get("physio", True), **self.who, "started": self.started.isoformat(),
                "ended": self.ended.isoformat() if self.ended else None, "end_reason": self.end_reason,
                "devices": self.devices, "run_order": self.run_order(), "steps": self.steps, "events": self.events}


def primary_action(step, state, proc=None, after=None):
    """The step screen's one primary (coloured) button: "start", "done" or None. A checklist step: Done until
    it is done. A task: Start until it has started (and again after a problem). Once started, Done when nothing
    is left to wait for: the program ended with exit code 0, a launcher has started the task, or there is no
    program to watch (opened by hand, a web page, a recording only). None while the program runs or after it
    failed (the red line says what to do). proc: the launched program of the latest attempt, or None.
    after: after_phase of the step's after-program; once done, Done opens it again if it has failed."""
    status = state["status"]
    if step["kind"] == "info":
        return "done" if status != DONE else None
    if status in (NOT_STARTED, PROBLEM):
        return "start"
    if status == DONE and after == "failed":
        return "done"
    if status != STARTED:
        return None
    if proc is None:
        return "done"
    return "done" if proc["code"] == 0 else None


def after_phase(p):
    """The state of a step's after-program (post-task ratings) from its entry in App.afters: None (not opened),
    "running", "ok" (exit code 0) or "failed" (another exit code, or it could not be opened)."""
    if p is None:
        return None
    if p.get("error"):
        return "failed"
    if p["code"] is None:
        return "running"
    return "ok" if p["code"] == 0 else "failed"


def after_text(p, title):
    """(text, colour) for the step screen once Done has opened the after-program."""
    again = AFTER_AGAIN.format(title=title)
    if p.get("error"):
        return (f"{title} could not be opened: {p['error']} Press {again} once it is fixed, or Next to go on "
                "without them.", RED)
    if p["code"] is None:
        return (f"{title} running… (opened at {p['started']:%H:%M}). The next step opens when they close.",
                AMBER)
    if p["code"] == 0:
        return f"{title} finished at {p['ended']:%H:%M}.", GREEN
    return (f"{title} did NOT finish (exit code {p['code']}, at {p['ended']:%H:%M}): quit early, or an error. "
            f"Press {again}, or Next to go on without them.", RED)


def after_note(step, demo=False):
    """The step screen's line before Done: what Done opens (None for a step without an after-program)."""
    after = step.get("after")
    if not after:
        return None
    text = (f"Done then opens the {after['title']} for the participant; the next step opens when they close."
            + (f" The Physio Recorder records them as {after['physio']['recording']}." if after["physio"] else ""))
    return "Real session: " + text if demo else text


CONTROL_TEXT = {   # behind More... on a physio step
    "task": "The task's own triggers start and stop the recording.",
    "start": "Start here starts the recording (once 1 Check signals is done in the Physio Recorder); it stops "
             "by itself when its time is up.",
    "start_stop": "Start here starts the recording (once 1 Check signals is done in the Physio Recorder); Done "
                  "here stops it.",
    "while_running": "Start here opens the program, and the recording starts a few seconds later (once 1 Check "
                     "signals is done in the Physio Recorder); it stops by itself a few seconds after the "
                     "program closes.",
}


def physio_note(step, who, demo=False):
    """One line on a physio step: what the Physio Recorder does. Demo mode: what it would do in a real session
    (nothing is sent to it in demo mode). Physiology off (tutorials only): says it is not recorded. None for a
    step without physio."""
    if step.get("physio_off"):
        return PHYSIO_OFF_NOTE
    physio = step.get("physio")
    if not physio:
        return None
    rec = physio["recording"]
    task = rec if re.fullmatch(r"[A-Za-z0-9]+", rec) else "the task"
    what = {"task": f"starts recording when {task} starts",
            "start": "starts recording at Start; it stops when its time is up",
            "start_stop": "records from Start until Done",
            "while_running": "records from a few seconds after Start until the program closes"}[physio["control"]]
    text = f"the Physio Recorder fills in {who['participant']} / {who['session']} / {rec} and {what}."
    return "Real session: " + text if demo else text[0].upper() + text[1:]


def recorder_pill(status, fresh, session_id, seq, link_error=None):
    """(pill text, level, detail) for the recorder pill at the top: a few words in the pill; the detail (the
    recorder's own line, or what to do) goes under the step. level: ok / wait / bad."""
    if link_error:
        return ("Recorder: values NOT sent", "bad",
                f"Values NOT sent to the Physio Recorder ({link_error}). Type them into it by hand.")
    if status is None or not fresh:
        return ("Recorder: not answering \u2014 is it open?", "bad",
                "Open the Physio Recorder from the desktop. If it still does not answer, type the values into it "
                "by hand.")
    if status.get("session_id") != session_id or (status.get("applied_seq") or 0) < seq:
        return "Recorder: picking up the values ...", "wait", ""
    text, note = status.get("text") or "", status.get("note")
    if note:
        return "Recorder: needs you", "wait", note + ("\n" + text if text else "")
    return "Recorder: has the values", "ok", text


def demo_pill(step, status=None, running=False, after_running=False):
    """(pill text, level) in demo mode: what the real recorder would show. Recording while a physio step's task
    runs (or from Start to Done for a recording started here) or while its after-program with physio runs,
    else holding the values."""
    after = (step or {}).get("after") or {}
    if after_running and after.get("physio"):
        return f"Recorder (demo): recording {after['physio']['recording']}", "ok"
    physio = (step or {}).get("physio")
    if physio and status == STARTED and (running or physio["control"] in ("start", "start_stop")):
        return f"Recorder (demo): recording {physio['recording']}", "ok"
    return "Recorder (demo): has the values", "ok"


# ---------------------------------------------------------------- command-line check (no window)

def tutorial_text(tutorial):
    """A step's "tutorial" for --check: "reminder", or "session 1 full, other sessions reminder"."""
    by_session = [f"session {k} {v}" for k, v in tutorial.items() if k != "default"]
    return ", ".join(by_session + [f"other sessions {tutorial['default']}"]) if by_session else tutorial["default"]


def variant_lines(step):
    """--check's lines under a step: its variants (what each adds), its tutorial level, and a task with no
    short version."""
    lines = []
    variants = step.get("variants") or {}
    if variants:
        lines.append("variants: " + " | ".join(f"{k} {' '.join(variants[k])}" if variants[k] else f"{k} (nothing)"
                                               for k in VARIANT_KEYS if k in variants))
    if step.get("tutorial"):
        lines.append("tutorial: " + tutorial_text(step["tutorial"]))
    if mode_note(step, "test"):
        lines.append("Short test: no short version, runs full length")
    return [f"        {line}" for line in lines]


def check_cli(name):
    """Print what is not set up in a protocol on this PC, and each step's variants; exit code 0 only when
    everything is set up."""
    try:
        protocol = load_protocol(name)
    except ProtocolError as e:
        print(e)
        return 2
    print(f"{protocol['file']}: {protocol['name']}, {len(protocol['steps'])} steps. {protocol['order_status']}")
    cb = protocol["counterbalance"]
    if cb:
        print(f"  Counterbalanced: {cb['steps'][0]} / {cb['steps'][1]}, rule {cb['rule']}")
    bad, pending = 0, []
    for step in protocol["steps"]:
        launch = step["launch"]
        problem = launch_problem(launch)
        if launch is None:
            target = "nothing to open" + (" (checklist)" if step["kind"] == "info" else "")
        elif "open" in launch:
            target = launch["open"] if is_url(launch["open"]) else resolve_open(launch["open"])
        else:
            target = " ".join(launch["command"]) + (f"  (in {launch['cwd']})" if launch.get("cwd") else "")
        if step["physio"]:
            target += f"  [Physio Recorder: {step['physio']['recording']}, {step['physio']['control']}]"
        if problem and launch_pending(launch):
            print(f"  WARN  {step['id']}: {target}")
            print(f"        pending in the protocol: {launch_pending(launch)}")
            pending.append(step["id"])
        else:
            print(f"  {'TODO' if problem else 'ok  '}  {step['id']}: {target}")
            if problem:
                print(f"        {problem}")
                bad += 1
        for line in variant_lines(step):
            print(line)
        after = step["after"]
        if after:   # the program Done opens (post-task ratings): checked like a launch
            launch = after_launch(after)
            problem = launch_problem(launch)
            target = " ".join(launch["command"]) + (f"  (in {launch['cwd']})" if launch.get("cwd") else "")
            if after["physio"]:
                target += f"  [Physio Recorder: {after['physio']['recording']}, {after['physio']['control']}]"
            print(f"  {'TODO' if problem else 'ok  '}  {step['id']} (after Done): {target}")
            if problem:
                print(f"        {problem}")
                bad += 1
    if pending:
        print(f"WARN: {len(pending)} step(s) pending in the protocol, not a failure (launch not known yet; the RA "
              f"opens them by hand or skips them): {', '.join(pending)}")
    print("Everything is set up." if not bad else f"{bad} launch target(s) to fill in or fix.")
    return 1 if bad else 0


# ---------------------------------------------------------------- the window

FONT = ("Segoe UI", 12)
BOLD = ("Segoe UI", 12, "bold")
BIG = ("Segoe UI", 18, "bold")
TITLE = ("Segoe UI", 20, "bold")          # the step title
HEADER_FONT = ("Segoe UI", 14, "bold")    # participant / session / RA line
AT_FONT = ("Segoe UI", 15, "bold")        # the step's scheduled time
PILL_FONT = ("Segoe UI", 11, "bold")
HUGE = ("Segoe UI", 20, "bold")
SMALL = ("Segoe UI", 10)
SMALL_BOLD = ("Segoe UI", 10, "bold")
GREEN, RED, GREY, AMBER = "#1a7f37", "#c62828", "#666666", "#b26a00"
TYPE_BG = "#fff6cc"
PASSED_BG = "#e6f4ea"   # the green box: what the step hands over by itself
CURRENT_BG = "#d6e4f5"
HEADER_BG = "#e8eef7"
AT_FG, AT_BG = "#1a4f8f", "#dbe7f6"
PILL_BG = {"ok": "#1a7f37", "wait": "#b26a00", "bad": "#c62828"}
MODE_TAG_BG = "#6a1b9a"   # TEST RUN / TUTORIALS ONLY at the top: never mistaken for a real session
LINK_FG = "#1a5fb4"
MORE_BG = "#f1f3f6"     # the opened More... box
MORE, LESS = "More…", "Less"
PRIMARY_BG, PRIMARY_ACTIVE, PRIMARY_OFF = "#1a5fb4", "#164f96", "#a9c0e2"   # the one primary button
BUTTON_BG, BUTTON_ACTIVE = "#f6f6f6", "#e6e6e6"                              # every other button
FOCUS_RING = "#e8a317"   # the button the keyboard (Enter / Space) would press
PRIMARY_FONT = ("Segoe UI", 13, "bold")
STATUS_FG = {NOT_STARTED: "black", STARTED: AMBER, DONE: GREEN, PROBLEM: RED, SKIPPED: GREY}
STEP_LIST_WIDTH = 250   # the step list on the left of every step screen (fits a 1366x768 laptop)
LEVEL_FG = {"ok": GREEN, "wait": AMBER, "bad": RED}
TICK_MS = 1000          # the step screen's live lines (task running / ended, Physio Recorder, time zero)
RUN_DELAY_S = 2         # physio "while_running": the recording starts this long after the launch (the app's
#                         LSL outlet is online by then, so its markers are in the recording) ...
STREAM_WAIT_S = 10      # ... or, with "wait_for_stream", as soon as that stream is online (at most this long;
#                         then the recording starts anyway and a warning is logged)
RUN_MARGIN_S = 3        # ... and stops this long after the launched program has exited


class App:
    def __init__(self, root, args):
        import tkinter as tk
        from tkinter import ttk
        self.tk, self.ttk, self.root, self.args = tk, ttk, root, args
        self.session = None
        self.protocol = None
        self.index = 0
        self.ticks = {}            # step id -> [BooleanVar per prompt], kept when going back
        self.device_results = None
        self.scroll_canvas = None  # the step screen's scrolling area (None on other screens)
        self.list_canvas = None    # the step list's scrolling area
        self.link = None           # handoff.RunnerLink: values for the Physio Recorder (protocols with physio)
        self.procs = {}            # step id -> {"proc", "attempt", "returns", "code", "started", "ended"}
        self.afters = {}           # step id -> its after-program (post-task ratings) opened by Done: {"proc",
        #                            "attempt", "code", "started", "ended", "error"[, "run"]}
        self.open_runs = {}        # step id -> run id of a recording the runner started and stops at Done
        self.proto_cache = {}      # protocol name -> loaded protocol (start screen preview), or None
        self.proc_line = self.physio_line = None
        self.primary = None        # the step screen's primary button (Start or Done), or None
        self.tick_error = False
        self.mode = "real"         # the run mode picked on the start screen (MODES)
        self.auto_filled = {}      # start screen field -> the value the mode filled in (cleared on a mode change)
        self.default_log_dir = safe_log_dir(DEFAULT_LOG_DIR)   # test session numbers before a protocol is picked
        root.title("Session Runner" + (" (DEMO)" if args.demo else ""))
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        w, h = min(1240, int(sw * 0.92)), int(sh * 0.85)
        top = (sh - h) // 4
        if sh < 900:   # a 768-pixel laptop screen: every pixel of height, above the taskbar
            h, top = sh - 100, 0
        root.geometry(f"{w}x{h}+{(sw - w) // 2}+{top}")
        self.wrap = w - 60
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.bind_all("<MouseWheel>", self.on_wheel)
        bar = tk.Frame(root, bg=HEADER_BG)
        bar.pack(fill="x")
        if args.demo:
            tk.Label(bar, text="DEMO", font=PILL_FONT, fg="white", bg=AMBER, padx=10,
                     pady=3).pack(side="left", padx=(12, 0))
        self.mode_tag = tk.Label(bar, font=PILL_FONT, fg="white", bg=MODE_TAG_BG, padx=10, pady=3)   # TEST RUN etc.
        self.pill = tk.Label(bar, font=PILL_FONT, fg="white", padx=12, pady=3)   # the Physio Recorder's state
        self.header = tk.Label(bar, font=HEADER_FONT, anchor="w", justify="left", padx=12, pady=9, bg=HEADER_BG,
                               wraplength=w - 420)   # the time since administration wraps, never cut off
        self.header.pack(side="left", fill="x", expand=True)
        self.body = ttk.Frame(root, padding=14)
        self.body.pack(fill="both", expand=True)
        self.show_start()
        root.after(TICK_MS, self.tick)

    # -- helpers
    def clear(self):
        for child in self.body.winfo_children():
            child.destroy()
        self.proc_line = self.physio_line = None
        self.list_canvas = None
        self.update_header()

    def update_header(self):
        self.update_recorder()
        if self.session is None:
            self.header.config(text="Session Runner" + ("  (demo: nothing real is started)" if self.args.demo
                                                        else ""), fg="black")
            return
        tag = MODE_TAGS.get(self.mode)
        if tag and not self.mode_tag.winfo_ismapped():
            self.mode_tag.config(text=tag)
            self.mode_tag.pack(side="left", padx=(12, 0), before=self.header)
        w = self.session.who
        text = f"Participant  {w['participant']}    Session  {w['session']}    RA  {w['initials']}"
        tz = self.session.time_zero
        if tz is not None:
            text += f"    Since administration  {elapsed_text(tz, clock())}  (at {tz:%H:%M})"
        if self.session.log_error:
            text += "\n" + self.session.log_error
        if self.header.cget("text") != text:
            self.header.config(text=text, fg=RED if self.session.log_error else "black")

    def recorder_view(self):
        """(pill text, level, detail), or None when this session hands nothing to the Physio Recorder."""
        if self.session is None or not any(s["physio"] for s in self.protocol["steps"]):
            return None
        if self.args.demo:   # simulated: nothing is sent in demo mode
            step = status = None
            running = after_running = False
            if self.on_step_screen():
                step = self.protocol["steps"][self.index]
                status = self.session.step(step["id"])["status"]
                proc = self.current_proc(step["id"])
                running = proc is not None and proc["code"] is None
                after_running = after_phase(self.current_after(step["id"])) == "running"
            return demo_pill(step, status, running, after_running) + ("",)
        if self.link is None:
            return None
        status, fresh = handoff.recorder_status()
        return recorder_pill(status, fresh, self.session.session_id, self.link.data["seq"], self.link.error)

    def update_recorder(self):
        """The pill at the top, and the detail line on a step screen."""
        view = self.recorder_view()
        if view is None:
            self.pill.pack_forget()
            return
        text, level, detail = view
        if self.pill.cget("text") != text or self.pill.cget("bg") != PILL_BG[level]:
            self.pill.config(text=text, bg=PILL_BG[level])
        if not self.pill.winfo_ismapped():
            self.pill.pack(side="right", padx=12, before=self.header)
        if self.physio_line is not None and self.physio_line.winfo_exists():
            step = self.protocol["steps"][self.index]
            show = detail if (step["physio"] or level != "ok") else ""
            self.set_line(self.physio_line, show, LEVEL_FG[level] if level != "ok" else GREY)

    def status_line(self, parent, font=BOLD, wrap=None):
        """A line under the step that takes no space while it is empty (set_line fills it)."""
        holder = self.tk.Frame(parent)
        holder.pack(fill="x", anchor="w")
        lab = self.tk.Label(holder, text="", font=font, anchor="w", justify="left", wraplength=wrap or self.wrap)
        return lab

    def set_line(self, lab, text, fg="black"):
        if lab.cget("text") != text or lab.cget("fg") != fg:
            lab.config(text=text, fg=fg)
        if text and not lab.winfo_ismapped():
            lab.pack(fill="x", anchor="w", pady=2)
        elif not text and lab.winfo_ismapped():
            lab.pack_forget()

    def label(self, parent, text, font=FONT, fg="black", wrap=None, **kw):
        lab = self.tk.Label(parent, text=text, font=font, fg=fg, anchor="w", justify="left",
                            wraplength=wrap or self.wrap, **kw)
        lab.pack(fill="x", anchor="w", pady=2)
        return lab

    def button(self, parent, text, command, small=False):
        """A plain button (set_button makes it the primary one). Enter or Space presses the focused button."""
        b = self.tk.Button(parent, text=text, command=command, cursor="hand2", relief="solid", bd=1,
                           highlightthickness=2, highlightcolor=FOCUS_RING,
                           highlightbackground=self.root.cget("bg"))
        b.small = small
        b.bind("<Return>", lambda _e: b.invoke())
        self.set_button(b)
        return b

    def set_button(self, b, enabled=True, primary=False, text=None):
        if primary:
            look = dict(font=PRIMARY_FONT, fg="white", bg=PRIMARY_BG if enabled else PRIMARY_OFF,
                        activebackground=PRIMARY_ACTIVE, activeforeground="white", disabledforeground="white",
                        padx=26, pady=6)
        else:
            look = dict(font=SMALL_BOLD if b.small else FONT, fg="black", bg=BUTTON_BG,
                        activebackground=BUTTON_ACTIVE, activeforeground="black", disabledforeground="#a8a8a8",
                        padx=10 if b.small else 14, pady=1 if b.small else 6)
        if text is not None:
            look["text"] = text
        b.config(state="normal" if enabled else "disabled", **look)

    def focus_primary(self):
        """Keyboard focus on the primary button (never presses it, never raises the window over a task)."""
        b = self.primary
        if b is not None and b.winfo_exists() and str(b.cget("state")) == "normal":
            b.focus_set()

    def ask_line(self, title, prompt):
        """A required one-line note; None if cancelled."""
        from tkinter import simpledialog
        while True:
            text = simpledialog.askstring(title, prompt, parent=self.root)
            if text is None:
                return None
            if text.strip():
                return text.strip()

    def error(self, title, message):
        from tkinter import messagebox
        messagebox.showerror(title, message, parent=self.root)

    def values(self):
        """{participant} etc. for this session's launches."""
        return token_values(self.session.who, self.protocol["language"])

    # -- screen 1: start
    def show_start(self):
        tk, ttk = self.tk, self.ttk
        self.clear()
        self.label(self.body, "New session", TITLE)
        self.label(self.body, "Type these once: the tasks and the Physio Recorder get them from here.", fg=GREY)
        form = ttk.Frame(self.body, padding=(0, 10))
        form.pack(anchor="w")
        names = protocol_names()
        self.protocol_var = tk.StringVar(value=self.args.protocol or (names[0] if len(names) == 1 else ""))
        self.vars = [tk.StringVar() for _ in range(3)]
        self.mode_var = tk.StringVar(value="real")
        self.signal_var = tk.StringVar(value=heart_signal_for_mode("real"))
        self.signal_picked = None    # the heart signal the RA clicked (then the mode no longer changes it)
        self.physio_var = tk.BooleanVar(value=False)   # Tutorials only: record physiology (off by default)
        self.start_msg = None
        self.entries = []
        rows = [("Protocol", None), ("Mode", "mode"), ("Heart signal for HRD", "signal"), ("RA initials", self.vars[0]),
                ("Participant ID", self.vars[1]), ("Session number", self.vars[2])]
        for r, (text, var) in enumerate(rows):
            lab = tk.Label(form, text=text, font=BOLD)
            lab.grid(row=r, column=0, sticky="w", padx=(0, 12), pady=6)
            if var is None:
                w = ttk.Combobox(form, textvariable=self.protocol_var, values=names, font=BIG, width=18,
                                 state="readonly")
            elif var == "mode":   # one row of three: there is little room on a 768-pixel screen
                w = tk.Frame(form)
                for mode in MODES:
                    tk.Radiobutton(w, text=MODE_LABELS[mode], variable=self.mode_var, value=mode, font=FONT,
                                   command=self.apply_mode).pack(side="left", padx=(0, 14))
                # Tutorials only: the tick on the same row (apply_mode shows it)
                self.physio_check = tk.Checkbutton(w, text=PHYSIO_TICK, variable=self.physio_var, font=FONT)
            elif var == "signal":   # shown only for a protocol with a step that reads it (update_signal_row)
                w = tk.Frame(form)
                for signal in HEART_SIGNALS:
                    tk.Radiobutton(w, text=HEART_SIGNAL_LABELS[signal], variable=self.signal_var, value=signal,
                                   font=FONT, command=self.pick_signal).pack(side="left", padx=(0, 14))
                self.signal_row = (lab, w)
            else:
                w = tk.Entry(form, textvariable=var, font=BIG, width=20, disabledforeground="#333333")
                self.entries.append(w)
            w.grid(row=r, column=1, sticky="w", pady=6)
            if var is self.vars[0]:
                w.focus_set()
        self.label(self.body, "Participant: 4 digits (e.g. 0007) when the session includes RRST. Session: 1, 2, ... "
                              "Short test: 9999 and the next test session. Tutorials only: session 0.", fg=GREY)
        self.order_choice = tk.IntVar(value=-1)
        self.order_box = ttk.Frame(self.body)
        self.order_box.pack(fill="x", anchor="w")
        self.start_msg = self.label(self.body, "", fg=RED)
        b = self.button(self.body, "Next  >", self.start_next)
        self.set_button(b, primary=True)
        b.pack(anchor="w", pady=10)
        self.root.bind("<Return>", lambda e: self.start_next())
        self.protocol_var.trace_add("write", lambda *_: self.order_choice.set(-1))
        self.protocol_var.trace_add("write", lambda *_: self.apply_mode())   # test numbers come from its log_dir
        self.protocol_var.trace_add("write", lambda *_: self.update_signal_row())
        for var in [self.protocol_var] + self.vars[1:]:
            var.trace_add("write", lambda *_: self.update_order_preview())
        self.update_order_preview()
        self.update_signal_row()

    def update_signal_row(self):
        """The heart signal row: only for a protocol with a step that has a "signal_nonin" variant."""
        name = self.protocol_var.get()
        protocol = self.cached_protocol(name) if name else None
        for w in self.signal_row:
            if protocol and uses_heart_signal(protocol):
                w.grid()
            else:
                w.grid_remove()

    def pick_signal(self):
        """The RA clicked a heart signal: it stays, whatever mode is picked next."""
        self.signal_picked = self.signal_var.get()

    def show_physio_tick(self, shown):
        """The Record physiology tick, on the mode row: only in Tutorials only."""
        if shown and not self.physio_check.winfo_ismapped():
            self.physio_check.pack(side="left", padx=(6, 0))
        elif not shown:
            self.physio_check.pack_forget()

    def start_log_dir(self):
        """Where the picked protocol keeps its session logs (the test session numbers are counted there)."""
        name = self.protocol_var.get()
        protocol = self.cached_protocol(name) if name else None
        return protocol["log_dir"] if protocol else self.default_log_dir

    def apply_mode(self):
        """The mode's fixed start screen fields: filled in and locked (Short test: participant 9999 and the
        next test session; Tutorials only: session 0); the others typed by the RA. A value a mode filled in is
        cleared when another mode no longer fixes it; what the RA typed stays. The heart signal follows the mode
        (heart_signal_for_mode) until the RA clicks one; the Record physiology tick shows in Tutorials only."""
        mode = self.mode_var.get()
        try:
            fixed = mode_fields(mode, self.start_log_dir())
            message = ""
        except ValueError as e:   # test sessions used up: the session stays empty, Next says why
            fixed, message = {"participant": TEST_PARTICIPANT, "session": ""}, str(e)
        for i, field in ((1, "participant"), (2, "session")):
            var, entry, value = self.vars[i], self.entries[i], fixed[field]
            if value is None:
                if field in self.auto_filled and var.get() == self.auto_filled[field]:
                    var.set("")
                self.auto_filled.pop(field, None)
                entry.config(state="normal")
            else:
                var.set(value)
                self.auto_filled[field] = value
                entry.config(state="disabled")
        if self.start_msg is not None:
            self.start_msg.config(text=message)
        self.signal_var.set(heart_signal_for_mode(mode, self.signal_picked))   # Tutorials only: Nonin
        self.show_physio_tick(mode == "tutorial_only")

    def cached_protocol(self, name):
        if name not in self.proto_cache:
            try:
                self.proto_cache[name] = load_protocol(name, demo=self.args.demo)
            except ProtocolError:
                self.proto_cache[name] = None
        return self.proto_cache[name]

    def update_order_preview(self):
        """The counterbalanced order, on the start screen, as soon as it is known."""
        tk = self.tk
        if not self.order_box.winfo_exists():
            return
        for child in self.order_box.winfo_children():
            child.destroy()
        protocol = self.cached_protocol(self.protocol_var.get()) if self.protocol_var.get() else None
        if not protocol or not protocol["counterbalance"]:
            return
        cb = protocol["counterbalance"]
        first, second = cb["steps"], cb["steps"][::-1]
        if cb["rule"] == "ask":
            self.label(self.order_box, "Order of the two tasks today (pick one):", BOLD)
            for i, order in enumerate((first, second)):
                tk.Radiobutton(self.order_box, text=order_text(protocol, order), variable=self.order_choice,
                               value=i, font=FONT, anchor="w").pack(fill="x", anchor="w")
            return
        field = "participant" if cb["rule"] == "participant_parity" else "session"
        who, problems = validate_start("XX", self.vars[1].get(), self.vars[2].get(),
                                       digits_only=protocol["participant_digits_only"], mode=self.mode_var.get())
        if not any(p.lower().startswith(field) for p in problems):
            try:
                order, reason = counterbalance_order(cb, who)
                self.label(self.order_box, f"Order today: {order_text(protocol, order)}  ({reason})", BOLD,
                           fg="#1a5fb4")
                return
            except ValueError:
                pass
        self.label(self.order_box, f"Order of the two tasks: set by the {field} number. Odd: "
                                   f"{order_text(protocol, first)}. Even: {order_text(protocol, second)}.", fg=GREY)

    def start_next(self):
        from tkinter import messagebox
        if not self.protocol_var.get():
            self.start_msg.config(text="Protocol: pick one from the list")
            return
        try:
            protocol = load_protocol(self.protocol_var.get(), demo=self.args.demo)
        except ProtocolError as e:
            self.start_msg.config(text=str(e))
            return
        mode = self.mode_var.get()
        if mode == "test":
            self.apply_mode()   # the test session number counted again just before it is used
        try:
            protocol, who, order_line = session_plan(protocol, [v.get() for v in self.vars], mode,
                                                     self.order_choice.get(), self.signal_var.get(),
                                                     self.physio_var.get())
        except ValueError as e:
            self.start_msg.config(text=str(e))
            return
        steps_line = f"\nSteps: {len(protocol['steps'])} (tutorials only)" if mode == "tutorial_only" else ""
        if protocol["heart_signal"]:
            steps_line += f"\nHeart signal for HRD: {HEART_SIGNAL_LABELS[protocol['heart_signal']]}"
        if mode == "tutorial_only":
            steps_line += f"\nPhysiology: {'recorded' if protocol['physio'] else 'not recorded'}"
        if not messagebox.askyesno("Check", f"Mode: {MODE_LABELS[mode]}\nProtocol: {protocol['name']}\n"
                                   f"RA: {who['initials']}\nParticipant: {who['participant']}\n"
                                   f"Session: {who['session']}{order_line}{steps_line}\n\n"
                                   "Is this correct?", parent=self.root):
            return
        self.root.unbind("<Return>")
        self.protocol = protocol
        self.mode = mode
        self.session = Session(protocol, who, demo=self.args.demo, mode=mode)
        if not self.args.demo and any(s["physio"] for s in protocol["steps"]):
            self.link = handoff.RunnerLink(self.session.session_id, who["participant"], who["session"])
            self.link.values()
            self.session.physio(None, f"participant {who['participant']} and session {who['session']} sent to the "
                                      "Physio Recorder" + (f" (FAILED: {self.link.error})" if self.link.error else ""))
        self.show_devices()

    # -- screen 2: devices
    def show_devices(self):
        ttk = self.ttk
        self.clear()
        self.label(self.body, "Device check", TITLE)
        self.label(self.body, "All green: Continue. A red light: fix it (the line says how), then Check again.",
                   fg=GREY)
        self.dev_frame = ttk.Frame(self.body, padding=(0, 8))
        self.dev_frame.pack(fill="x")
        buttons = self.tk.Frame(self.body)
        buttons.pack(fill="x", pady=10)
        self.btn_dev_ok = self.button(buttons, "Continue  >", self.devices_continue)
        self.btn_dev_ok.pack(side="left", padx=(0, 10))
        self.btn_recheck = self.button(buttons, "Check again", self.run_device_check)
        self.btn_recheck.pack(side="left", padx=(0, 10))
        self.btn_dev_skip = self.button(buttons, "Continue anyway...", self.devices_skip)
        self.btn_dev_skip.pack(side="left")
        if not self.protocol["devices"]:
            self.device_results = {}
            self.label(self.dev_frame, "No devices to check in this protocol.")
            self.set_device_buttons(True)
            return
        self.run_device_check()

    def run_device_check(self):
        for child in self.dev_frame.winfo_children():
            child.destroy()
        self.label(self.dev_frame, "Checking ...", fg=GREY)
        for b in (self.btn_recheck, self.btn_dev_ok, self.btn_dev_skip):
            self.set_button(b, enabled=False, primary=b is self.btn_dev_ok)
        names = list(self.protocol["devices"])
        box = {}

        def work():
            try:
                box["r"] = check_devices(names)
            except Exception as e:  # noqa: BLE001
                box["r"] = {n: (False, f"could not check ({e})") for n in names}

        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        self.root.after(100, self.poll_device_check, thread, box)

    def poll_device_check(self, thread, box):
        if thread.is_alive():
            self.root.after(100, self.poll_device_check, thread, box)
            return
        if not self.dev_frame.winfo_exists():
            return
        tk = self.tk
        for child in self.dev_frame.winfo_children():
            child.destroy()
        self.device_results = box["r"]
        for r, (name, (ok, detail)) in enumerate(self.device_results.items()):
            tk.Label(self.dev_frame, text="●", font=("Segoe UI", 26), fg=GREEN if ok else RED).grid(
                row=r, column=0, padx=(0, 10))
            tk.Label(self.dev_frame, text=DEVICES[name][0], font=BOLD).grid(row=r, column=1, sticky="w")
            tk.Label(self.dev_frame, text=detail, font=FONT, fg="black" if ok else RED, wraplength=600,
                     justify="left").grid(row=r, column=2, sticky="w", padx=12)
        self.set_device_buttons(all(ok for ok, _ in self.device_results.values()))

    def set_device_buttons(self, all_ok):
        """All green: Continue is the primary button. A red light: Check again is (after fixing it)."""
        self.set_button(self.btn_dev_ok, enabled=all_ok, primary=all_ok)
        self.set_button(self.btn_recheck, enabled=bool(self.protocol["devices"]), primary=not all_ok)
        self.set_button(self.btn_dev_skip, enabled=not all_ok)
        (self.btn_dev_ok if all_ok else self.btn_recheck).focus_set()

    def devices_continue(self):
        self.session.record_devices(self.device_results)
        self.show_step(0)

    def devices_skip(self):
        reason = self.ask_line("Continue without all green", "Why continue? (one line, goes into the session log)")
        if reason:
            self.session.record_devices(self.device_results, skip_reason=reason)
            self.show_step(0)

    # -- screen 3: one per step
    def show_step(self, index):
        tk, ttk = self.tk, self.ttk
        self.index = index
        step = self.protocol["steps"][index]
        info = step["kind"] == "info"
        self.clear()
        # buttons first, at the bottom, so a small screen never hides them
        buttons = tk.Frame(self.body)
        buttons.pack(side="bottom", fill="x", pady=(10, 0))
        self.step_buttons = []
        wrap = self.wrap
        if len(self.protocol["steps"]) > 1:
            self.show_step_list()
            wrap = self.wrap - STEP_LIST_WIDTH - 20
        main = self.scroll_area(self.body)
        title_row = tk.Frame(main)   # the time beside the title: one line less on a 768-pixel screen
        title_row.pack(fill="x", pady=(0, 4))
        right = tk.Frame(title_row)
        right.pack(side="right", anchor="ne", padx=(16, 0))
        tk.Label(right, text=f"Step {index + 1} of {len(self.protocol['steps'])}", font=SMALL, fg=GREY).pack(
            anchor="e")
        if step["at"]:
            when = scheduled_time(step["at"], self.session.time_zero)
            tk.Label(right, text=step["at"] + (f"  \u00b7  about {when:%H:%M}" if when else ""), font=AT_FONT,
                     fg=AT_FG, bg=AT_BG, padx=10, pady=2).pack(anchor="e", pady=(2, 0))
        tk.Label(title_row, text=step["title"], font=TITLE, anchor="w", justify="left", wraplength=wrap - 300).pack(
            side="left", fill="x")
        self.label(main, step["instructions"], wrap=wrap)
        more = "\n\n".join(m for m in (step["more"], CONTROL_TEXT.get((step["physio"] or {}).get("control"))) if m)
        if more:
            self.more_toggle(main, more, wrap)
        ticks = self.ticks.setdefault(step["id"], [tk.BooleanVar() for _ in step["prompts"]])
        self.btn_tick_all = None
        if step["prompts"]:
            row = tk.Frame(main)
            row.pack(fill="x", anchor="w", pady=(10, 2))
            tk.Label(row, text="Tick when done:" if info else "Tick before Start:", font=BOLD).pack(side="left")
            if len(step["prompts"]) > 1:
                self.btn_tick_all = self.button(row, "Tick all", self.tick_all, small=True)
                self.btn_tick_all.pack(side="left", padx=14)
            for text, var in zip(step["prompts"], ticks):
                tk.Checkbutton(main, text=text, variable=var, font=FONT, anchor="w", justify="left", bd=0, pady=1,
                               wraplength=wrap - 30, command=self.on_tick).pack(fill="x", anchor="w")
        if step["type_into_task"]:
            box = tk.Frame(main, bg=TYPE_BG, padx=12, pady=6, highlightthickness=1, highlightbackground=AMBER)
            box.pack(fill="x", pady=(10, 4))
            tk.Label(box, text="Type exactly this into the task when it asks:", font=BOLD, bg=TYPE_BG).grid(
                row=0, column=0, columnspan=2, sticky="w")
            for r, (what, value) in enumerate(step["type_into_task"], 1):
                tk.Label(box, text=what, font=FONT, bg=TYPE_BG, bd=0, pady=0).grid(row=r, column=0, sticky="w",
                                                                                   padx=(0, 16))
                tk.Label(box, text=fill(value, self.values()), font=HUGE, bg=TYPE_BG, bd=0, pady=0).grid(
                    row=r, column=1, sticky="w")
        passed = self.passed_lines(step)
        if passed:
            box = tk.Frame(main, bg=PASSED_BG, padx=12, pady=5, highlightthickness=1, highlightbackground=GREEN)
            box.pack(fill="x", pady=(10, 2))
            for text, font in passed:
                tk.Label(box, text=text, font=font, bg=PASSED_BG, anchor="w", justify="left",
                         wraplength=wrap - 40).pack(fill="x", anchor="w")
        problem = launch_problem(step["launch"])
        if problem:
            self.label(main, problem, BOLD, fg=AMBER if launch_pending(step["launch"]) else RED, wrap=wrap)
        note = mode_note(step, self.mode)
        if note:
            self.label(main, note, BOLD, fg=AMBER, wrap=wrap)
        signal = self.protocol.get("heart_signal")
        nonin = heart_signal_note(step, signal)
        if nonin:
            self.label(main, nonin, BOLD, fg=AT_FG, wrap=wrap)
        added = args_note(step_args(step, self.mode, self.session.who["session"], signal), demo=self.args.demo)
        if added:
            self.label(main, added, SMALL, fg=GREY, wrap=wrap)
        then = after_note(step, demo=self.args.demo)
        if then:
            self.label(main, then, SMALL, fg=GREY, wrap=wrap)
        tk.Frame(main, height=6).pack(fill="x")
        self.physio_line = self.status_line(main, SMALL, wrap)
        self.proc_line = self.status_line(main, BOLD, wrap)
        self.step_status = self.status_line(main, BOLD, wrap)
        self.btn_back = self.button(buttons, "<  Back", self.step_back)
        self.btn_back.pack(side="left", padx=(0, 24))
        self.btn_start = self.button(buttons, "Start", self.step_start)
        if not info:   # a checklist step has nothing to start: tick, then Done
            self.btn_start.pack(side="left", padx=(0, 10))
        self.btn_done = self.button(buttons, "Done", self.step_done)
        self.btn_done.pack(side="left", padx=(0, 10))
        self.btn_problem = self.button(buttons, "Problem...", self.step_problem)
        self.btn_problem.pack(side="left", padx=(0, 10))
        self.btn_next = self.button(buttons, "Next  >", self.step_next)
        self.btn_next.pack(side="right")
        self.btn_skip = self.button(buttons, "Skip...", self.step_skip)
        self.btn_skip.pack(side="right", padx=(0, 10))
        if self.link and step["physio"] and self.session.step(step["id"])["status"] not in FINISHED:
            # the recorder switches to this step's recording while the RA does the tick boxes (Check
            # signals with the right recording, e.g. the flow sensor for RRST); only when it changed
            self.link.values(step["id"], step["title"], step["physio"]["recording"])
        self.update_step_buttons()
        self.focus_primary()

    def tick_all(self):
        """Tick every box of this step at once (the RA has done them all); focus moves to Start / Done."""
        for var in self.ticks[self.protocol["steps"][self.index]["id"]]:
            var.set(True)
        self.on_tick()

    def on_tick(self):
        """A box was ticked or unticked. The last tick moves the keyboard focus to Start / Done (never presses it)."""
        self.update_step_buttons()
        if all(v.get() for v in self.ticks[self.protocol["steps"][self.index]["id"]]):
            self.focus_primary()

    def current_proc(self, step_id):
        """The launched program of this step's latest attempt, or None."""
        attempts = self.session.step(step_id)["attempts"]
        p = self.procs.get(step_id)
        return p if p and attempts and attempts[-1]["n"] == p["attempt"] else None

    def current_after(self, step_id):
        """This step's after-program (post-task ratings) opened by its latest Done, or None. Start again (a
        repeat of the task) makes an earlier one no longer current."""
        p = self.afters.get(step_id)
        attempts = self.session.step(step_id)["attempts"]
        return p if p and attempts and p["task_attempt"] == attempts[-1]["n"] else None

    def on_step_screen(self):
        return self.proc_line is not None and self.proc_line.winfo_exists()

    def more_toggle(self, parent, text, wrap):
        """More... under the instructions: the step's longer explanation, collapsed until it is clicked."""
        tk = self.tk
        holder = tk.Frame(parent)
        holder.pack(fill="x", anchor="w")
        link = tk.Label(holder, text=MORE, font=SMALL_BOLD, fg=LINK_FG, cursor="hand2", anchor="w")
        link.pack(anchor="w")
        box = tk.Label(holder, text=text, font=SMALL, fg="#333333", bg=MORE_BG, anchor="w", justify="left",
                       wraplength=wrap - 30, padx=10, pady=6)

        def toggle(_event=None):
            if box.winfo_ismapped():
                box.pack_forget()
                link.config(text=MORE)
            else:
                box.pack(fill="x", anchor="w", pady=(2, 4))
                link.config(text=LESS)

        link.bind("<Button-1>", toggle)
        self.more_link, self.more_box = link, box
        return link

    def passed_lines(self, step):
        """The green box: what this step hands over by itself (participant and session; the Physio Recorder)."""
        lines = []
        w = self.session.who
        if passes_values(step) and not step["type_into_task"]:
            lines.append((f"The task opens with participant {w['participant']}, session {w['session']}.", BOLD))
        note = physio_note(step, w, self.args.demo)
        if note:
            lines.append((note, FONT))
        return lines

    def update_step_buttons(self):
        step = self.protocol["steps"][self.index]
        info = step["kind"] == "info"
        state = self.session.step(step["id"])
        ticked = all(v.get() for v in self.ticks[step["id"]])
        attempts = state["attempts"]
        status = state["status"]
        proc = self.current_proc(step["id"])
        after_p = self.current_after(step["id"]) if status == DONE else None
        phase = after_phase(after_p)
        primary = primary_action(step, state, proc, phase)
        self.primary = {"start": self.btn_start, "done": self.btn_done}.get(primary)
        if info:
            done_ok, problem_ok = ticked and status != DONE, True
        else:
            done_ok, problem_ok = (bool(attempts) and status != DONE) or phase == "failed", bool(attempts)
        self.set_button(self.btn_start, enabled=ticked and phase != "running", primary=primary == "start",
                        text="Start again" if attempts else "Start")
        self.set_button(self.btn_done, enabled=done_ok, primary=primary == "done",
                        text=AFTER_AGAIN.format(title=step["after"]["title"]) if phase == "failed" else "Done")
        self.set_button(self.btn_problem, enabled=problem_ok)
        self.set_button(self.btn_next, enabled=status in FINISHED)
        self.set_button(self.btn_back, enabled=self.index > 0)
        self.set_button(self.btn_skip, enabled=status not in FINISHED)
        if self.btn_tick_all is not None:
            self.set_button(self.btn_tick_all, enabled=not ticked)
        last = attempts[-1] if attempts else None
        if status == NOT_STARTED and info:
            text, fg = ("Tick every box, then Done." if not ticked else "Ready: press Done."), GREY
        elif status == NOT_STARTED:
            text, fg = ("Tick every box, then Start." if not ticked else "Ready: press Start."), GREY
        elif status == STARTED:
            text, fg = ("" if proc else f"Started at {last['started'][11:16]}"
                        + (f" (attempt {last['n']})" if last["n"] > 1 else "")
                        + ". Press Done when it has finished."), AMBER
        elif status == DONE:
            text, fg = f"Done at {last['ended'][11:16] if last and last['ended'] else '?'}.", GREEN
            if step["time_zero"] and self.session.time_zero:
                text += f" Time zero: {self.session.time_zero:%H:%M}. The step list now shows each step's time."
            if after_p is not None:   # the post-task ratings Done opened: their state, in their colour
                more, fg = after_text(after_p, step["after"]["title"])
                text += " " + more
        elif status == PROBLEM:
            text, fg = (f"Problem noted: {state['notes'][-1]}\n"
                        + ("Press Done once it is sorted, or Next to go on." if info else
                           "Start again once it is fixed, or Next to go on.")), RED
        else:
            text, fg = f"Skipped: {state['notes'][-1][len('skipped: '):]}.", GREY
        self.set_line(self.step_status, text, fg)
        self.update_live_lines()
        self.refresh_step_list()
        self.update_header()

    # -- live lines (every TICK_MS): the launched program, the Physio Recorder, time zero
    def tick(self):
        try:
            self.poll_procs()
            self.update_live_lines()
            if self.session is not None:
                self.update_header()
        except Exception:  # noqa: BLE001  (never a crash from the background tick)
            if not self.tick_error:
                write_error(traceback.format_exc(), self.protocol["log_dir"] if self.protocol else None)
            self.tick_error = True
        self.root.after(TICK_MS, self.tick)

    def poll_procs(self):
        """A launched program (a step's task, or its after-program opened by Done) that has exited: log its exit
        code; a non-zero one is shown at once. Physio "while_running": start the recording RUN_DELAY_S after
        the launch (never if the program has exited by then), stop it RUN_MARGIN_S after the exit."""
        from tkinter import messagebox
        failed, exited = [], []
        for after, table in ((False, self.procs), (True, self.afters)):
            for sid, p in list(table.items()):
                if p.get("proc") is None:   # an after-program that could not be opened: nothing to watch
                    continue
                run = p.get("run")
                if p["code"] is None:
                    code = p["proc"].poll()
                    if code is not None:
                        p["code"], p["ended"] = code, clock()
                        if run:
                            run["stop_at"] = p["ended"] + datetime.timedelta(seconds=RUN_MARGIN_S)
                            if run["state"] == "waiting":   # exited before the recording started (refused): none
                                run["state"] = "dropped"
                        if after:
                            self.session.after_exited(sid, p["attempt"], code)
                        else:
                            self.session.exited(sid, p["attempt"], code, p["returns"])
                        exited.append((sid, p, after))
                        if code != 0:
                            failed.append((sid, p, after))
                now = clock()
                if run and run["state"] == "waiting" and (run["looked"] if run.get("stream") else now >= run["at"]):
                    if run.get("stream") and not run["found"]:
                        self.session.physio(sid, f"WARNING: the {run['stream']} stream was not online within "
                                                 f"{STREAM_WAIT_S} s ({run.get('error') or 'not found'}): recording "
                                                 f"started anyway; its markers may be missing from the recording")
                    self.start_physio_run(sid, run["id"], after=after)
                    run["state"] = "started"
                if run and run["state"] == "started" and p["code"] is not None and now >= run["stop_at"]:
                    self.stop_open_runs(sid + AFTER_RUN if after else sid)
                    run["state"] = "stopped"
        for sid, p, after in exited:
            (self.after_exited if after else self.proc_exited)(sid, p)
        if failed:
            self.update_live_lines()
        for sid, p, after in failed:
            self.root.bell()
            spec = next(s for s in self.protocol["steps"] if s["id"] == sid)
            if after:
                title = spec["after"]["title"]
                messagebox.showerror(f"{spec['title']}: {title} did not finish", after_text(p, title)[0],
                                     parent=self.root)
            else:
                messagebox.showerror(f"{spec['title']}: did not start or ended with an error",
                                     proc_text(p)[0] + "\n\nPress Problem... on that step to note what happened.",
                                     parent=self.root)

    def proc_exited(self, sid, p):
        """A launched program has ended: refresh the step on screen. Exit code 0 of the task program itself (not
        of a launcher, whose task still runs) makes Done the primary button and moves the keyboard focus to it;
        the RA still presses it."""
        if not self.on_step_screen() or self.protocol["steps"][self.index]["id"] != sid:
            return
        self.update_step_buttons()
        if p["code"] == 0 and p["returns"] == "end":
            self.focus_primary()

    def after_exited(self, sid, p):
        """A step's after-program (post-task ratings) has closed. Exit code 0 while that step is on screen and
        still done: the next step opens, as Done would have done. Otherwise the step stays (a failure shows in
        red, and Done opens the program again); a step the RA has left is not brought back."""
        here = self.on_step_screen() and self.protocol["steps"][self.index]["id"] == sid
        if not here:
            return
        if p["code"] == 0 and self.session.step(sid)["status"] == DONE and self.current_after(sid) is p:
            self.advance()
        else:
            self.update_step_buttons()

    def update_live_lines(self):
        if self.session is None or self.proc_line is None or not self.proc_line.winfo_exists():
            return
        step = self.protocol["steps"][self.index]
        attempts = self.session.step(step["id"])["attempts"]
        p = self.procs.get(step["id"])
        text, fg = proc_text(p) if p and attempts and attempts[-1]["n"] == p["attempt"] else ("", "black")
        self.set_line(self.proc_line, text, fg)

    def scroll_area(self, parent):
        """A frame that gets a scroll bar only when its content is taller than the window (a step with many
        lines on a 768-pixel screen), so nothing is ever cut off unseen."""
        tk, ttk = self.tk, self.ttk
        outer = ttk.Frame(parent)
        outer.pack(side="left", fill="both", expand=True)
        canvas = tk.Canvas(outer, highlightthickness=0, bd=0, yscrollincrement=20)
        bar = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=bar.set)
        canvas.pack(side="left", fill="both", expand=True)
        inner = ttk.Frame(canvas)
        item = canvas.create_window(0, 0, window=inner, anchor="nw")

        def layout(_event=None):
            canvas.itemconfigure(item, width=canvas.winfo_width())
            canvas.configure(scrollregion=(0, 0, canvas.winfo_width(), inner.winfo_reqheight()))
            if inner.winfo_reqheight() > canvas.winfo_height() + 2:
                if not bar.winfo_ismapped():
                    bar.pack(side="right", fill="y", before=canvas)
            elif bar.winfo_ismapped():
                bar.pack_forget()
                canvas.yview_moveto(0)

        inner.bind("<Configure>", layout)
        canvas.bind("<Configure>", layout)
        self.scroll_canvas, self.scroll_bar = canvas, bar
        return inner

    def on_wheel(self, event):
        lc = self.list_canvas
        if lc is not None and lc.winfo_exists():
            under = self.root.winfo_containing(event.x_root, event.y_root)
            if under is not None and str(under).startswith(str(lc)):
                if self.list_bar.winfo_ismapped():
                    lc.yview_scroll(-1 if event.delta > 0 else 1, "units")
                return
        canvas = self.scroll_canvas
        if canvas is not None and canvas.winfo_exists() and self.scroll_bar.winfo_ismapped():
            canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def show_step_list(self):
        """Every step with its status, on the left; clicking one opens it (any order). The current one is
        highlighted. The protocol's order is the default; this is for doing the steps in another order.
        A long protocol scrolls (mouse wheel over the list); the current step is scrolled into view."""
        tk, ttk = self.tk, self.ttk
        panel = tk.Frame(self.body, width=STEP_LIST_WIDTH)
        panel.pack(side="left", fill="y", padx=(0, 20))
        panel.pack_propagate(False)
        tk.Label(panel, text="All steps (click one to open it)", font=SMALL, fg=GREY, anchor="w").pack(fill="x")
        canvas = tk.Canvas(panel, highlightthickness=0, bd=0, yscrollincrement=20)
        bar = ttk.Scrollbar(panel, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=bar.set)
        canvas.pack(side="left", fill="both", expand=True)
        inner = tk.Frame(canvas)
        item = canvas.create_window(0, 0, window=inner, anchor="nw")

        def layout(_event=None):
            canvas.itemconfigure(item, width=canvas.winfo_width())
            canvas.configure(scrollregion=(0, 0, canvas.winfo_width(), inner.winfo_reqheight()))
            if inner.winfo_reqheight() > canvas.winfo_height() + 2:
                if not bar.winfo_ismapped():
                    bar.pack(side="right", fill="y", before=canvas)
            elif bar.winfo_ismapped():
                bar.pack_forget()
                canvas.yview_moveto(0)

        inner.bind("<Configure>", layout)
        canvas.bind("<Configure>", layout)
        self.list_canvas, self.list_bar, self.list_inner = canvas, bar, inner
        self.step_buttons = []
        for i in range(len(self.protocol["steps"])):
            b = tk.Button(inner, anchor="w", justify="left", wraplength=STEP_LIST_WIDTH - 40, padx=8, pady=2,
                          cursor="hand2", command=lambda i=i: self.step_goto(i))
            b.pack(fill="x", pady=1)
            self.step_buttons.append(b)
        self.refresh_step_list()
        self.root.after(80, self.scroll_list_to_current)

    def scroll_list_to_current(self):
        canvas = self.list_canvas
        if canvas is None or not canvas.winfo_exists() or not self.step_buttons:
            return
        total = max(1, self.list_inner.winfo_reqheight())
        b = self.step_buttons[self.index]
        top, bottom = canvas.yview()
        y0, y1 = b.winfo_y() / total, (b.winfo_y() + b.winfo_height()) / total
        if y0 < top or y1 > bottom:
            canvas.yview_moveto(max(0.0, y0 - (bottom - top) / 3))

    def refresh_step_list(self):
        tz = self.session.time_zero
        for i, (b, step) in enumerate(zip(self.step_buttons, self.protocol["steps"])):
            status = self.session.step(step["id"])["status"]
            current = i == self.index
            title = step["title"]
            if step["kind"] == "info":
                title = ("[x] " if status == DONE else "[  ] ") + title
            second = status
            if step["at"]:
                when = scheduled_time(step["at"], tz)
                second = f"{step['at']}" + (f" ({when:%H:%M})" if when else "") + f"  -  {status}"
            b.config(text=f"{i + 1}. {title}\n     {second}", fg=STATUS_FG[status],
                     font=SMALL_BOLD if current else SMALL, relief="sunken" if current else "raised",
                     bg=CURRENT_BG if current else "#f4f4f4", activeforeground=STATUS_FG[status])

    def step_goto(self, index):
        if index == self.index:
            return
        steps = self.protocol["steps"]
        self.session.goto(steps[self.index]["id"], steps[index]["id"])
        self.show_step(index)

    def start_physio_run(self, sid, run_id, after=False):
        """Ask the Physio Recorder to start the step's recording (after: its after-program's recording)."""
        step = next(s for s in self.protocol["steps"] if s["id"] == sid)
        physio = step["after"]["physio"] if after else step["physio"]
        title = f"{step['title']}: {step['after']['title']}" if after else step["title"]
        self.link.start_run(run_id, sid, title, physio["recording"])
        if physio["control"] != "start":   # the runner stops it (Done, or the program's exit)
            self.open_runs[sid + AFTER_RUN if after else sid] = run_id
        self.session.physio(sid, f"asked the Physio Recorder to start {physio['recording']} (run {run_id})")

    def stop_open_runs(self, step_id=None):
        """Recordings the runner started and stops (web tasks, programs while they run): stop this one (a step
        id, or "<step id>:after" for its after-program's recording) or every open one."""
        for key, run_id in list(self.open_runs.items()):
            if step_id is None or key == step_id:
                self.link.stop_run(run_id)
                self.session.physio(key.split(AFTER_RUN)[0], f"asked the Physio Recorder to stop the recording "
                                                             f"{run_id}")
                del self.open_runs[key]

    def step_start(self):
        from tkinter import messagebox
        step = self.protocol["steps"][self.index]
        sid = step["id"]
        state = self.session.step(sid)
        if state["attempts"] and not messagebox.askyesno(
                "Start again?", f"{step['title']} was already started at {state['attempts'][-1]['started'][11:16]}.\n\n"
                "Start it again? Only if the task has closed or failed. It is logged as a repeat.", parent=self.root):
            return
        physio = step["physio"]
        if self.link and physio:
            self.stop_open_runs()   # a web task's recording still running would block this step's recording
            if physio["control"] == "task":   # before the task opens, so the recorder is ready for its markers
                self.link.values(sid, step["title"], physio["recording"], force=True)
                self.session.physio(sid, f"sent participant {self.session.who['participant']}, session "
                                         f"{self.session.who['session']}, recording {physio['recording']}")
        by_hand, proc = False, None
        extra = launch_args(step, self.mode, self.session.who["session"], self.args.demo,
                            self.protocol.get("heart_signal"))
        if step["launch"] is not None:
            try:
                proc = start_launch(step["launch"], self.values(), extra)
            except OSError as e:
                self.session.launch_failed(sid, str(e))
                if not messagebox.askyesno("Could not start the task", f"{e}\n\nOpen the task from its desktop "
                                           "shortcut now. Click Yes once it is open: this step goes on (logged as "
                                           "opened by hand). No: stay on this screen.", icon="warning",
                                           parent=self.root):
                    self.update_step_buttons()
                    return
                by_hand = True
        launched = step["launch"] is not None and not by_hand
        n = self.session.start(sid, by_hand=by_hand, extra_args=extra if launched else None)
        now = clock()
        if proc is not None:
            self.procs[sid] = {"proc": proc, "attempt": n, "returns": step["launch"].get("returns", "end"),
                               "code": None, "started": now, "ended": None}
        if self.link and physio and physio["control"] != "task":
            run_id = f"{sid}-{n}"
            if physio["control"] == "while_running" and proc is not None:
                # started by poll_procs once the program's LSL outlet is up; stopped after it exits
                run = {"id": run_id, "state": "waiting", "stream": physio["wait_for_stream"], "looked": False,
                       "found": None, "at": now + datetime.timedelta(seconds=RUN_DELAY_S), "stop_at": None}
                self.procs[sid]["run"] = run
                if run["stream"]:
                    threading.Thread(target=look_for_stream, args=(run,), daemon=True).start()
            else:   # "start", "start_stop"; "while_running" opened by hand: Done stops it
                self.start_physio_run(sid, run_id)
        self.update_step_buttons()
        self.body.focus_set()   # off Start: a stray Enter / Space while the task runs presses nothing

    def step_done(self):
        """Done: the step is finished. A step with an after-program (post-task ratings) then opens it and stays
        on screen; the next step opens when it closes with exit code 0 (after_exited). Once it has failed, Done
        (shown as "<title> again") opens it again, without marking the task done a second time."""
        step = self.protocol["steps"][self.index]
        sid = step["id"]
        phase = after_phase(self.current_after(sid)) if self.session.step(sid)["status"] == DONE else None
        if phase == "running":   # the ratings are on screen: nothing to do until they close
            return
        if phase == "failed":
            self.start_after(step)
            return
        if step["kind"] == "info" and not self.session.step(sid)["attempts"]:
            self.session.start(sid)   # a checklist step: one click, logged as START + DONE
        self.session.done(sid)
        if self.link:
            self.stop_open_runs(sid)
        if step["after"]:
            self.start_after(step)
            return
        self.advance()

    def start_after(self, step):
        """Open the step's after-program with the session's values (a numbered attempt in the log). Its physio
        recording, if any, starts like a "while_running" one (poll_procs) and stops after the program exits."""
        sid, after = step["id"], step["after"]
        n = self.session.after_start(sid)
        now = clock()
        entry = {"proc": None, "attempt": n, "task_attempt": self.session.step(sid)["attempts"][-1]["n"],
                 "code": None, "started": now, "ended": None, "error": None}
        self.afters[sid] = entry
        try:
            entry["proc"] = start_launch(after_launch(after), self.values())
        except OSError as e:
            entry.update(error=str(e), ended=now)
            self.session.after_launch_failed(sid, n, str(e))
            self.update_step_buttons()
            self.error(f"{after['title']} could not be opened", after_text(entry, after["title"])[0])
            return
        if self.link and after["physio"]:
            self.stop_open_runs()   # nothing else may still be recording (the recorder starts it once free)
            run = {"id": f"{sid}-after-{n}", "state": "waiting", "stream": after["physio"]["wait_for_stream"],
                   "looked": False, "found": None, "at": now + datetime.timedelta(seconds=RUN_DELAY_S),
                   "stop_at": None}
            entry["run"] = run
            if run["stream"]:
                threading.Thread(target=look_for_stream, args=(run,), daemon=True).start()
        self.update_step_buttons()
        self.body.focus_set()   # off Done: a stray Enter / Space while the ratings run presses nothing

    def step_problem(self):
        note = self.ask_line("Problem", "What went wrong? (one line, goes into the session log)")
        if note:
            sid = self.protocol["steps"][self.index]["id"]
            self.session.problem(sid, note)
            if self.link:
                self.stop_open_runs(sid)
            self.update_step_buttons()

    def step_skip(self):
        reason = self.ask_line("Skip step", "Why skip this step? (one line, goes into the session log)")
        if reason:
            sid = self.protocol["steps"][self.index]["id"]
            self.session.skip(sid, reason)
            if self.link:
                self.stop_open_runs(sid)
            self.advance()

    def advance(self):
        """After Done / Skip: the next unfinished step in the protocol's order (finished ones are passed over),
        or the end screen when every step is finished. Next / Back still move one step."""
        nxt = self.session.next_open(self.protocol["steps"][self.index]["id"])
        if nxt is None:
            self.show_end()
        else:
            self.show_step(self.session.position(nxt))

    def step_back(self):
        if self.index > 0:
            self.show_step(self.index - 1)

    def step_next(self):
        if self.index + 1 < len(self.protocol["steps"]):
            self.show_step(self.index + 1)
        else:
            self.show_end()

    # -- screen 4: end
    def show_end(self):
        ttk = self.ttk
        self.session.finish(self.session.completion())
        if self.link:
            self.link.end()
        self.clear()
        buttons = self.tk.Frame(self.body)   # first, at the bottom: never hidden by a long table
        buttons.pack(side="bottom", fill="x", pady=(10, 0))
        self.button(buttons, "<  Back", self.end_back).pack(side="left", padx=(0, 24))
        close = self.button(buttons, "Close", self.root.destroy)
        self.set_button(close, primary=True)
        close.pack(side="left")
        close.focus_set()
        self.label(self.body, "Session finished", TITLE)
        d = self.session.devices or {}
        dev = "all green" if d.get("all_ok") else f"continued without all green: {d.get('skip_reason')}"
        self.label(self.body, f"Started {self.session.started:%H:%M}, finished {self.session.ended:%H:%M}. "
                              f"Device check: {dev}."
                   + (f" Time zero (administration): {self.session.time_zero:%H:%M}." if self.session.time_zero
                      else ""))
        cb = self.protocol.get("counterbalance_result")
        if cb:
            self.label(self.body, f"Counterbalanced order: {order_text(self.protocol, cb['order'])} ({cb['reason']})")
        ttk.Style().configure("Treeview", font=FONT, rowheight=30)
        ttk.Style().configure("Treeview.Heading", font=BOLD)
        cols = ("Step", "Status", "Attempts", "Started", "Ended", "Notes")
        frame = ttk.Frame(self.body)
        frame.pack(fill="x", pady=10)
        table = ttk.Treeview(frame, columns=cols, show="headings", height=min(len(self.session.steps), 9))
        for c, w in zip(cols, (260, 90, 80, 70, 70, 400)):
            table.heading(c, text=c)
            table.column(c, width=w, anchor="w")
        for row in self.session.summary():
            table.insert("", "end", values=row)
        if len(self.session.steps) > 9:
            bar = ttk.Scrollbar(frame, orient="vertical", command=table.yview)
            table.configure(yscrollcommand=bar.set)
            bar.pack(side="right", fill="y")
        table.pack(side="left", fill="x", expand=True)
        titles = {s["id"]: s["title"] for s in self.protocol["steps"]}
        order = self.session.run_order()
        if self.session.started_out_of_order():   # the protocol's order needs no line (end screen fits 768 px)
            self.label(self.body, "Started out of the protocol's order: " + ",  ".join(titles[i] for i in order))
        problems = [r for r in self.session.summary() if r[1] in (PROBLEM, SKIPPED, NOT_STARTED, STARTED)]
        if problems:
            self.label(self.body, "Some steps were not done: tell the researcher (the log has the details).", BOLD,
                       fg=RED)
        self.label(self.body, f"Session log: {self.session.txt_path}", fg=GREY)

    def end_back(self):
        self.session.reopen()
        if self.link:
            self.link.end(False)
        self.show_step(self.index)

    # -- closing and errors
    def on_close(self):
        from tkinter import messagebox
        if self.session is not None and self.session.ended is None:
            if not messagebox.askyesno("Close?", "Close the Session Runner before the end?\n\nThe session log so far is "
                                       "kept. Tasks that are running keep running.", parent=self.root):
                return
            step = self.protocol["steps"][self.index]["id"]
            self.session.finish(f"closed by the RA before the end (at step {step})")
        if self.link:
            self.link.end()
        self.root.destroy()

    def tk_error(self, exc, value, tb):
        """Any unexpected error: a plain message on screen, details to a file. Never a traceback window."""
        text = "".join(traceback.format_exception(exc, value, tb))
        where = write_error(text, self.protocol["log_dir"] if self.protocol else None)
        if self.session is not None:
            self.session.event("ERROR", None, f"{exc.__name__}: {value} (details: {where})")
        self.error("Something went wrong", f"The Session Runner hit an unexpected error: {value}\n\n"
                   f"The session log is kept. Details for the researcher: {where}")


def find_stream(name, timeout):
    """True once an LSL stream with this name is online (waits at most timeout seconds)."""
    import lsl_quiet  # noqa: F401  (must precede pylsl)
    from pylsl import resolve_byprop
    return bool(resolve_byprop("name", name, minimum=1, timeout=timeout))


def look_for_stream(run, timeout=None):
    """Background thread for a "while_running" recording: sets run["found"], then run["looked"] (read by
    the Tk thread's poll_procs, which then starts the recording)."""
    try:
        run["found"] = find_stream(run["stream"], STREAM_WAIT_S if timeout is None else timeout)
    except Exception as e:  # noqa: BLE001  (no LSL here: record anyway, with a warning)
        run["found"], run["error"] = False, f"could not look for it: {e}"
    run["looked"] = True


def proc_text(p):
    """(text, colour) for a launched program: running, ended, or failed (exit code). returns "started": a
    launcher that closes once it has started the task (its exit does not mean the task has finished)."""
    started = p["started"].strftime("%H:%M")
    launcher = p["returns"] == "started"
    if p["code"] is None:
        return ((f"Starting the task (launcher opened at {started}) ..." if launcher else
                 f"Task running (opened at {started})."), AMBER)
    ended = p["ended"].strftime("%H:%M")
    if p["code"] == 0:
        return ((f"The launcher started the task at {ended}. Press Done when the task has finished." if launcher
                 else f"Task closed at {ended} (exit code 0). If it finished, press Done."), GREEN)
    return ((f"The launcher REFUSED to start the task (exit code {p['code']}, at {ended}). Read its message, press "
             "Problem..., fix it, then Start again." if launcher else
             f"The task did not start or ended with an ERROR (exit code {p['code']}, at {ended}). Read its message, "
             "press Problem..., then Start again once it is fixed."), RED)


def write_error(text, log_dir=None):
    """Append a traceback to session-runner_errors.txt in the log folder; returns the path (or a note)."""
    folder = Path(log_dir) if log_dir else ROOT / DEFAULT_LOG_DIR
    path = folder / "session-runner_errors.txt"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"--- {clock().isoformat()}\n{text}\n")
        return str(path)
    except OSError as e:
        return f"(could not write {path}: {e})"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--protocol", help="a protocol name in protocols/ (full-battery) or a .json path")
    ap.add_argument("name", nargs="?", help="same as --protocol")
    ap.add_argument("--demo", action="store_true", help="every launch opens Notepad; log files end in _demo")
    ap.add_argument("--check", metavar="PROTOCOL", help="no window: list launch targets still to fill in")
    args = ap.parse_args(argv)
    args.protocol = args.protocol or args.name
    if args.check:
        return check_cli(args.check)
    if not app_start.single_instance(app_start.RUNNER_DEMO if args.demo else app_start.RUNNER):
        return 0   # one copy per Windows user: the open one was brought to the front, or a message said so
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass
    import tkinter as tk
    root = tk.Tk()
    app_start.set_icon(root, app_start.RUNNER_DEMO if args.demo else app_start.RUNNER)
    try:
        app = App(root, args)
    except Exception:  # noqa: BLE001
        where = write_error(traceback.format_exc())
        from tkinter import messagebox
        messagebox.showerror("Session Runner", f"The Session Runner could not start. Details: {where}")
        return 1
    root.report_callback_exception = app.tk_error
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
