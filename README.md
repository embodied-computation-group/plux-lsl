# Physio Recorder (PLUX + flow, LSL)

Records PLUX biosignals (ECG, respiration belt) and, for RRST, the airflow sensor, together
with task triggers, into one `.xdf` file per recording. No OpenSignals needed.

Data: `plux-lsl\data\sub-<ID>\ses-<N>\sub-<ID>_ses-<N>_task-<recording>_physio.xdf`
(a repeat never overwrites; it gets `_run-2`, `_run-3`, ...). Logs for troubleshooting: `plux-lsl\logs\`.

---

## Session Runner (the whole session, step by step)

A second, small window that walks you through the session in the protocol's order and opens each task
for you. You type the participant, session and your initials **once**, on its first screen: in every
protocol each task gets them from the Session Runner (no ID dialog to fill in), and so does the
Physio Recorder (participant, session and the recording type for each step). The Session Runner does
not record anything itself: keep the Physio Recorder open beside it. Tasks with their own triggers (HRD,
RRST, effort task) start and stop the recording by themselves, as in the checklists below; for the steps
without triggers of their own for the recorder (rest, rest + body ratings, PVT) the Session Runner starts it (and, for rest + body ratings and the PVT, stops it a few seconds after the program closes). The checklists below
have the details for each task.

Open **Session Runner** (desktop shortcut, or `windows\session_runner.bat`).

**Screen 1: New session.**
1. **Protocol**: the list of tasks for today (*Full battery*, *Physio, HRD, RRST* or *RRST only*;
   usually already picked).
2. **RA initials** (2 to 4 letters), **Participant ID** and **Session number** (1, 2, ...; type `1`,
   not `01`). The participant ID is **exactly 4 digits** (`0001` to `9999`, e.g. `0007`, never `7`)
   whenever the protocol includes RRST: RRST names its files with 4 digits, so every task must get the
   same 4-digit ID. Otherwise letters and digits, no dashes or spaces.
3. In *Full battery* and *Physio, HRD, RRST*, the order of HRD and RRST is shown in blue under the fields as soon as the
   participant ID is complete, e.g. *Order today: RRST first, then HRD (participant 0008 is even)*. (If the
   protocol says the RA picks the order, two buttons appear instead: pick one.)
4. **Mode**: *Real session* (the default; a participant's visit), *Short test* (trying the laptop out:
   participant `9999` and the next free test session, `901`, `902`, ..., are filled in for you; each task
   runs its short version) or *Tutorials only* (training day: type the participant; session is `0`; only
   the tasks' tutorials are shown, nothing else). A purple **TEST RUN** or **TUTORIALS ONLY** tag then
   stays at the top of every screen. In a short test, a task without a short version says *No short
   version: runs full length.* In *Tutorials only* a tick box **Record physiology (Physio Recorder)**
   appears on the same row, unticked: then nothing is sent to the Physio Recorder, the device check does
   not need it, and each step says *Physiology is not recorded*. Tick it to record as in a real session.
5. **Heart signal for HRD** (protocols with HRD): *ECG (PLUX)* (the default) or *Pulse oximeter (Nonin)*
   (HRD then reads the pulse from the Nonin finger clip; the HRD screen says so). *Tutorials only* picks
   Nonin for you, other modes ECG; once you click one yourself, it stays when you change the mode.
6. Click **Next**, check the summary (it includes the mode, the order, the heart signal and, in tutorials
   only, whether physiology is recorded), click **Yes**. A red line under
   the fields says what to fix.

From now on the participant, session and your initials are shown at the top of every screen, with a
coloured **Recorder** pill on the right (protocols with Physio Recorder steps): green *Recorder: has the
values*, amber *picking up the values* or *needs you* (the line under the step says what to do), red
*Recorder: not answering — is it open?* (open it from the desktop; type the values into it by hand if it
still does not answer).

**Screen 2: Device check.** One light per device the protocol needs:
- **Physio Recorder is open**: open it from the desktop if red.
- **RRST device (USB)** and **Flow sensor SensorBridge (USB)**: plug in the USB cable if red. The RRST device goes straight into a USB port on the laptop: through the USB hub or extender it is not found (seen on 2 units, 1 Dec 2026).

Fix a red light, then **Check again**. **Continue** works only when all are green (it is then the blue
button). If a device is
really not needed today, **Continue anyway** asks for a one-line reason, which goes into the session log.

**Screen 3, 4, ...: one screen per step.** The title is large; its time (e.g. *+60 min · about 11:22*,
or *after effort*) is in the blue box on the right. The **blue button** is always the one to press next
(Start, or Done).
1. Read the one or two lines of instructions. **More…** under them opens a longer explanation (closed
   by default).
2. Do what the tick boxes say and tick each one, or **Tick all** once they are all done. **Start** stays
   grey until every box is ticked; the last tick puts the keyboard focus on Start (or Done).
3. A green box says the task opens with this participant and session (e.g. *The task opens with participant
   0007, session 1*); its second
   line says what the Physio Recorder does, e.g. *The Physio Recorder fills in 0007 / 1 / HRD and starts
   recording when HRD starts* (its fields change by themselves, and a blue line under them says *Filled
   in by the Session Runner*). A yellow box (a protocol that opens a task from a desktop shortcut) says
   **what to type into the task when it asks**: type exactly that.
4. Click **Start**. The task opens. The Session Runner stays usable while the task runs. Under the
   instructions it shows:
   - *Task running* / *Task closed (exit code 0)*. When the task program closes with exit code 0,
     **Done** turns blue and gets the keyboard focus; it is still you who presses it. For RRST: *The
     launcher started the task* (MATLAB then runs RRST in its own window; Done is blue, but press it only
     when RRST has finished).
   - In red, with a message box: *The task did not start or ended with an ERROR* / *The launcher REFUSED to
     start the task* (exit code not 0), e.g. HRD refusing because this participant and session already has
     a folder, or RRST because the device is not plugged in. Read the task's own message, press
     **Problem...**, fix it, then **Start again**.
   - Under physio steps, the Physio Recorder's own line (what it is doing, or what it needs from you).
   - *Could not start the task* (or a red line on the screen saying the launch target is not set up):
     open the task from its desktop shortcut, then click **Yes**; the log notes it was opened by hand.
     Tell the researcher. A step whose launch is not known yet (`pending`) says so in amber: open it by
     hand if the researcher has told you how, otherwise **Skip...**.
5. When the task has finished and the Physio Recorder shows PASS, click **Done**: the next step that is
   not finished yet opens (finished ones are passed over), or the end screen once every step is
   finished. The Session Runner never presses Done or Start for you.
   - **HRD and RRST: post-task ratings.** On these two steps, Done first opens the post-task ratings
     (twelve sliders, see *VAS ratings* below) for the participant, and the step shows *Post-task
     ratings running…*. Hand over the mouse. When the ratings close normally, the next step opens by
     itself. If they are quit with Esc or fail, a message says so and the step stays: the Done button
     now reads **Post-task ratings again** (opens them again), or press **Next** to go on without them.
     **Problem...** and **Skip...** open no ratings. Not in *Tutorials only*; in a *Short test* they run
     too, so the whole flow is tried out.
   - Something went wrong: click **Problem...** and type one line. Then **Start again** once it is fixed
     (it asks first, and is logged as a repeat), or **Next** to go on.
   - Not doing this step today: **Skip...** asks for a reason, then moves on like Done.
   - **Back** and **Next** move one step (to repeat one, for example).
6. **All steps** (the list on the left) shows every step with its status: *not started*, *started*,
   *done*, *problem* or *skipped*; the step on screen is highlighted. Click any step to open it, in any
   order (for example when today's order differs from the protocol's). Opening a step out of order is
   logged (`GOTO`). A long list scrolls with the mouse wheel.

**Checklist steps** (marked `[  ]` in the list: blood samples, questionnaires, tests, administration)
open nothing: tick each item as it is done (or **Tick all**), then **Done** (there is no Start). In the
full battery the questionnaires of each time point are one tick (*Questionnaires done (DEQ, CAES,
STICSA)*: one Qualtrics battery); each blood tube has its own tick. Something missing: **Problem...**
with a note.

**Administration (time zero).** Press **Done** on *THC or placebo administration* right after the
participant has finished. From then on the top line shows *Since administration 0:42 (at 10:22)*, and the
list shows the clock time of every step, e.g. *+60 min (11:22)*. It only shows the times; there are no
alarms.

**Last screen: Session finished.** A table of every step: done, skipped or problem, attempts, times
and notes (and the order the steps were started in, when it was not the protocol's). A step never opened
shows *not started*. A red line
means some steps were not done: tell the researcher. **Close** when finished.

Closing the window early asks first; the log so far is kept, and tasks that are running keep running.
**DEMO** at the top means nothing real is opened (every Start opens Notepad) and nothing is sent to the
Physio Recorder; never use it with a participant. The demo still shows how the two work together: the
Recorder pill is simulated (*Recorder (demo): has the values*, *recording HRD* while the task runs), and
physio steps say what a real session does, e.g. *Real session: the Physio Recorder fills in 0007 / 1 /
HRD and starts recording when HRD starts*.

The session log (plain text and JSON) is in `plux-lsl\logs\session_runner\`, one pair per session:
`session-runner_sub-<ID>_ses-<N>_<date>-<time>.txt` / `.json`. It lists every click with its time:
device check, Start, repeats, Done, problems, skips. If the top of the screen turns red with *SESSION
LOG NOT SAVED*, write things down on paper and tell the researcher.

### Session Runner: protocol files (researchers)

One file per protocol in `protocols\`, named by content: `full-battery.json` (one visit: checklist steps
for tests, blood samples, questionnaires and administration; rest + body ratings, PVT 1-3, effort task,
HRD and RRST counterbalanced; every task launched with the values passed in), `physio-hrd-rrst.json`
(rest, then HRD and RRST counterbalanced), `hrd-rrst.json` (tasks only: HRD and RRST counterbalanced; no checklist,
questionnaire or sample steps) and `rrst-only.json` (one RRST step). All four launch the tasks
with the same command lines and drive the Physio Recorder the same way; none has a yellow "type this" box. Keys starting with `_` are notes and are ignored; any other unknown key is an
error (catches typos).

The order of the objects in `steps` is the default order, and the protocol file is the only place it is
set: to change the order, reorder the steps in the protocol JSON. (On the day, the RA can still open any
step from the step list.)

```json
{
  "name": "Physio, HRD, RRST",
  "order_status": "Step order PROVISIONAL - confirm with Micah",
  "log_dir": "logs/session_runner",
  "devices": ["physio_recorder", "rrst_teensy", "sensorbridge"],
  "participant_digits_only": true,
  "steps": [
    {
      "id": "hrd",
      "title": "HRD (heart rate discrimination)",
      "instructions": "Press Start: HRD opens. Type the values below when it asks.",
      "more": "In the Physio Recorder pick HRD, click 1 Check signals and wait for green first.",
      "prompts": ["Physio Recorder: HRD picked, every channel title green"],
      "launch": {"open": "HRD (Heart Rate Discrimination).lnk"},
      "type_into_task": [["HRD > Participant (letters and digits)", "{participant}"],
                         ["HRD > Session (letters and digits)", "{session}"]]
    }
  ]
}
```

- `devices`: any of `physio_recorder` (a window titled *Physio Recorder*), `rrst_teensy` (USB
  16C0:0483), `sensorbridge` (USB 0403:7168). Read-only checks.
- `launch`: `null` (nothing to open); `{"open": "<file name>"}`, a shortcut on the current user's
  Desktop (`%USERPROFILE%\Desktop\<file name>`: a `.lnk` shortcut or a `.url` internet shortcut),
  opened as a double-click would; `{"open": "<path>"}` with a folder (a `.lnk`, `.url`, `.bat` or
  `.exe` anywhere); or `{"command": ["<program>", "arg", ...],
  "cwd": "<folder>"}`. `%VARS%` are expanded. The shipped protocols use the laptops' shortcuts
  `HRD (Heart Rate Discrimination).lnk`, `RRST (MATLAB).lnk` and `Effort task (dynamometer).lnk`. A
  missing target (or a value containing `FILL IN`) shows a red line on the step, and the RA opens the
  task by hand.
- `participant_digits_only`: `true` in every protocol with RRST; the start screen then accepts only a
  participant ID of exactly 4 digits (`0001` to `9999`). RRST reads the subject ID as a number and
  names its files `RRST_%04d`, so `1` and `0001` would not match the Physio Recorder's and HRD's files.
- `instructions`: at most two short lines (200 characters, checked by the tests): what the RA does now.
  Safety points (hub off the charger, tube in, flow arrow) are `prompts` (tick boxes), not prose.
- `more` (optional): the longer explanation, behind **More…** on the step screen.
- `type_into_task`: `[what the task asks, value]` pairs; `{participant}`, `{session}`, `{initials}` are
  replaced by what the RA entered. Only for values the task still asks for.
- `log_dir`: relative to the plux-lsl folder (default `logs/session_runner`); never inside a `data` folder.
- `.venv\Scripts\python.exe session_runner.py --check full-battery`: no window; lists each step's
  launch target as `ok` or `TODO` (placeholder or missing file) and ends with *Everything is set up.*
  when all are found. Run it on every laptop, signed in as the account the RA uses.
- `windows\session_runner.bat full-battery` opens with that protocol picked; with no argument the RA
  picks it from the list. `windows\session_runner.bat --demo` opens the demo (every Start opens
  Notepad, log names end in `_demo`).

**Passing the values to the tasks.** In a `"command"` launch, `{participant}`, `{session}`, `{ra}` (same as
`{initials}`) and `{language}` (the protocol's `"language"`, default `english`) are replaced in every
argument and in `"cwd"`. An `"open"` value starting with `http://` or `https://` is a web address, opened
in the default browser, with the values URL-encoded:

```json
"launch": {"command": ["C:\\cannabodies\\cardioception\\.venv\\Scripts\\pythonw.exe", "hrd_launcher.py",
                       "--participant", "{participant}", "--session", "{session}", "--language", "{language}"],
           "cwd": "C:\\cannabodies\\cardioception"},
"launch": {"open": "https://example.org/pvt?participant={participant}&session={session}"}
```

- The step screen shows the green box (*The task opens with participant …, session …*) for a launch
  containing `{participant}` and no
  `type_into_task`.
- `"returns": "started"` (optional): the program exits once it has started the task (Start-RRST.ps1 starts
  MATLAB and returns), so exit code 0 is shown as *the launcher started the task*, not as the end of the
  task. Default `"end"`.
- `"pending": "<why>"` (optional): the launch is not known yet (e.g. the PVT's web address). The step
  says so in amber and `--check` lists it as `WARN` (exit code still 0), not as `TODO`. Remove the key
  once the real address is in.
- `--check` also looks for the script files a command names (`.py`, `.ps1`, `.bat`, `.cmd`, `.m`; relative
  ones in `"cwd"`), e.g. `hrd_launcher.py` and `Start-RRST.ps1`.

**Counterbalancing.** Two steps can swap places by a rule:

```json
"counterbalance": {"steps": ["hrd", "rrst"], "rule": "participant_parity"}
```

- `participant_parity`: odd participant numbers (by the last digit) get the steps in the listed order
  (`hrd` first), even ones the reverse. `session_parity`: the same by session number. `ask`: the RA picks
  the order on the start screen. Changing the rule is changing that one word.
- The two steps stay where they are in `steps`; only which of them is at each place changes. Each place
  keeps its `"at"`, so whichever task comes first is at the first place's time.
- The order is shown on the start screen and in the confirmation, and logged: `ORDER` in the text log,
  `"counterbalance": {"rule", "steps", "order", "reason"}` in the JSON log.

**Checklist steps, times and time zero.**
- `"kind": "info"`: a checklist step (launch `null`, no `physio`): tick boxes and Done, no Start.
- `"at"`: a short text shown in the step list and on the step, e.g. `"+20 min"`, `"-60 min"`,
  `"+10-15 min"` or `"after effort"`. The ones of the form `+N min` / `-N min` get a clock time once time
  zero is set.
- `"time_zero": true` on one step (administration): its Done sets time zero (`TIMEZERO` in the log,
  `"time_zero"` in the JSON).

**Run modes, variants and tutorial levels.** The start screen's mode decides which extra arguments
each step's command gets. A step lists them in `"variants"` (all optional), and its tutorial level in
`"tutorial"`:

```json
"variants": {"test": ["--test-trials", "5"], "tutorial_only": ["--tutorial-only"],
             "tutorial_full": ["--tutorial", "full"], "tutorial_reminder": ["--tutorial", "reminder"],
             "tutorial_off": ["--tutorial", "off"]},
"tutorial": "reminder"
```

- The variant's arguments are added at the end of the `"command"`, after `{participant}` etc. are filled
  in, as written (no `{tokens}` in them). Only for `"command"` launches; `"variants"` or `"tutorial"` on
  any other step is an error. `[]` adds nothing.
- *Real session*: the step's `"tutorial"` level picks `tutorial_full`, `tutorial_reminder` or
  `tutorial_off`. `"tutorial"` is one level for every session, or by session number with a default:
  `{"1": "full", "default": "reminder"}`. No `"tutorial"`, or no variant for that level: nothing is added.
- *Short test*: participant `9999`, session `900 + n` (n = 1 + the highest `sub-9999_ses-9NN` session
  log in the protocol's `log_dir`, demo runs included; `901` when there is none), and each step's `"test"`
  variant. A task with no `"test"` variant runs unchanged. When 901-999 are all used, the start screen
  says so: move old test logs out of the log folder.
- *Tutorials only*: session `0`; only the steps with a `"tutorial_only"` variant are in the session (the
  counterbalanced order still applies); every other step, checklists included, is left out.
- The session log says the mode (`mode test (TEST RUN)` on its first line, `"mode"` in the JSON), and
  each `START` line the arguments that were added (`"extra_args"` in the JSON attempt). `--demo` adds no
  arguments (Notepad opens as always); the step screen shows what a real session would add.
- `--check` lists each step's variants and tutorial level, and the tasks with no short version.
- Shipped: HRD and RRST have all five variants, tutorial level `reminder` (RRST's short test is
  `-Trials 4`: it takes even trial counts only). Full battery: rest + body ratings 10 s in a short test,
  the PVT's practice in a short test, PVT 1's practice in tutorials only; the effort task has no variants.
- `"signal_nonin"`: added after the mode's variant, in every mode, when the RA picks *Pulse oximeter
  (Nonin)* as the heart signal for HRD. The start screen shows the heart signal row only for a protocol
  with a step that has this variant. Shipped: HRD has `["--signal", "nonin"]` (after the command's own
  `--signal plux`; the last one counts). Change the value here only. The log says `heart signal nonin` on
  its first line and `"heart_signal"` in the JSON (`null` when no step uses it).
- *Tutorials only* without *Record physiology*: every step's `"physio"` (and its after-program's) is
  dropped for that session and `physio_recorder` leaves the device check; the log has `PHYSIO off
  (tutorials only)` and `"physio": false` (`true` otherwise). The Physio Recorder is left alone: if it is
  open it still shows the PLUX signals, and HRD with *ECG (PLUX)* still needs its PLUX stream.

**The Physio Recorder from the protocol.** `"physio": {"recording": "<recording type>", "control": ...}` on
a step sends participant, session and that recording type to the Physio Recorder (see *Values from the
Session Runner* below). `"recording"` is one of the Physio Recorder's recording types. `"control"`:
- `task` (default): only the values; the task's triggers start and stop the recording (HRD, RRST,
  effort task).
- `start`: Start here starts a fixed-length recording (Rest - baseline / Rest - peak); it stops when its
  time is up.
- `start_stop`: Start here starts a recording with no fixed length (a web task); Done, Problem or
  Skip here stops it.
- `while_running`: for a `"command"` launch (Rest + VAS, PVT 1/2/3): the recording starts just after the program
  has opened and stops 3 s after it has closed (Done also stops it). With `"wait_for_stream": "VAS"` it
  starts as soon as that LSL stream is online, so the program's markers are in the recording (at most
  10 s; then it starts anyway and the log says `WARNING: the VAS stream was not online`).

The values are sent when a step with `physio` is shown (not yet finished) and again at Start, so the
Physio Recorder already shows that step's recording while the RA does the tick boxes (for RRST its flow
sensor connects then). `--demo` sends nothing. A protocol without `physio` never writes to the Physio
Recorder.

**After-programs (post-task ratings).** `"after"` on a task step names a program that **Done** opens
before the next step:

```json
"after": {
  "title": "Post-task ratings",
  "command": ["C:\\cannabodies\\plux-lsl\\.venv\\Scripts\\pythonw.exe", "vas_ratings.py", "--participant",
              "{participant}", "--session", "{session}", "--set", "post-task", "--label", "after-hrd"],
  "cwd": "C:\\cannabodies\\plux-lsl",
  "physio": {"recording": "Post-task ratings HRD", "control": "while_running", "wait_for_stream": "VAS"}
}
```

- `command` (required) and `cwd` take the same `{tokens}` as a launch; `title` (default *Post-task
  ratings*) is shown as *<title> running…*; `physio` (optional) must be `while_running`. No `open`, no
  `returns`, no variants: the program must close when it is finished.
- Done marks the task done (`DONE` in the log, at the task's end), then opens the program (`AFTER`,
  numbered attempts in the step's `"after"` list in the JSON log). Exit code 0: the next step opens by
  itself (only if the RA is still on that step). Any other exit code, or a program that cannot be
  opened (`NOLAUNCH`): a message, the step stays, and Done reads *<title> again*; **Next** goes on
  without it. Each exit is logged (`EXIT ... <title> attempt N: exited with code C`), and the end
  summary notes a step whose ratings did not finish.
- Its recording is started under run id `<step>-after-<n>` once the step's own recording is saved (the
  Physio Recorder starts a requested recording only while checking signals), and stops 3 s after the
  program closes. HRD and RRST stop their own recordings on their end markers, so the two never overlap.
- Problem / Skip never open it. *Tutorials only* leaves it out; *Short test* runs it unchanged; `--demo`
  opens Notepad. It moves with its step when the step is counterbalanced. `--check` lists it as
  `<step> (after Done)`, `ok` or `TODO` like a launch.
- Shipped: every `hrd` and `rrst` step runs `vas_ratings.py --set post-task --label after-hrd` /
  `after-rrst`, recorded as *Post-task ratings HRD* / *Post-task ratings RRST*.

**Adding a web task (internet shortcut on the Desktop).** A task that runs in the browser is opened from
a `.url` file on the Desktop, exactly like the `.lnk` shortcuts:
1. On every laptop, signed in as the RA's account, put the internet shortcut on the Desktop (in the
   browser, drag the padlock left of the address onto the Desktop; or right-click the Desktop > New >
   Shortcut, paste the address, and give it a name). Windows hides the `.url` ending, but the protocol
   file needs the full name, e.g. `Web task (browser).url`.
2. Add a step to the protocol file at the place in the order where it belongs:
   ```json
   {
     "id": "webtask",
     "title": "Web task (browser)",
     "instructions": "Press Start: the task opens in the browser. Type the values below when it asks. Press Done when it has finished.",
     "prompts": ["Participant seated in front of the laptop"],
     "launch": {"open": "Web task (browser).url"},
     "type_into_task": [["Web task > Participant", "{participant}"],
                        ["Web task > Session", "{session}"]]
   }
   ```
3. Run `.venv\Scripts\python.exe session_runner.py --check <protocol>`: the new step must say `ok`. A
   shortcut that is not on the Desktop yet says `TODO`, so add the step only once the shortcut exists on
   every laptop.

The Session Runner does not see what happens in the browser: the RA presses **Done** when the task has
finished.

---

## Values from the Session Runner

When a Session Runner session uses a protocol with Physio Recorder steps, the Physio Recorder fills in
**Participant**, **Session** and **Recording** by itself (within a second), and a blue line under the
fields says *Filled in by the Session Runner at 10:42:05 for the step HRD ...*. The banner says
*Session Runner: participant 0007, session 1, recording HRD filled in.*
- You can still change the fields by hand; the Session Runner fills them in again only for the next step.
- It **never** changes them while a recording starts, runs or is saved: new values wait until the
  recording has been saved.
- Recordings without task triggers are started by the Session Runner's Start only when the Physio
  Recorder is checking signals (**1 Check signals** done). If it is not, the banner asks you to click
  **1 Check signals**; after 60 s the request is dropped and the Session Runner's step screen says
  *... NOT started*: click 1 Check signals, then Start again in the Session Runner.
- Without the Session Runner (or after its session has ended, or with a file older than 8 hours) nothing
  changes: use the Physio Recorder by hand as before.

How (researchers): the Session Runner writes `logs\session_link\runner.json` (participant, session, the
step's recording type, recordings to start and stop); the Physio Recorder reads it every 200 ms and writes
`logs\session_link\recorder.json` every 2 s (what it is doing), which the Session Runner shows. Same PC,
same user; no network. Code: `handoff.py`.

New recording types: **Rest + VAS** (the rest + body ratings step: no fixed length, records while the
ratings app runs, with its `VAS` markers) and **PVT 1**, **PVT 2**, **PVT 3** (the 3-minute PVT,
`C:\cannabodies\pvt\pvt.py` run with the HRD environment's Python: no fixation screen; records while the PVT
runs, with its `PVT` markers; its files go to `data\sub-P\ses-S\` next to the recordings). The 15-minute rest types are unchanged.
**Post-task ratings HRD** and **Post-task ratings RRST** (`task-posttaskhrd` / `task-posttaskrrst`): the
post-task ratings opened by Done on HRD / RRST, recorded while the ratings app runs, with its `VAS`
markers. One type per task, so the two recordings of a session get their own file names.

---

## VAS ratings (body sensations after the resting recording)

Right after the resting ECG recording, the participant rates six body sensations (heartbeat, breathing,
stomach, sweaty palms, feeling high, pleasant/euphoric feeling) on lines from *Not at all* to *Extremely*.
Full screen, mouse only, about a minute.

1. Open it with the participant's values (the participant ID is **exactly 4 digits**, e.g. `0007`; session
   `1`, not `01`):
   `windows\vas_ratings.bat --participant 0007 --session 1 --set rest-body`
   (with no values, a small window asks for them: for testing).
2. Hand the mouse to the participant. They read the instruction screen and click **Start**.
3. One question per screen. There is no marker until they click on the line; **Continue** stays grey until
   then. They can click again or drag to adjust it, and **Back** returns to the previous question. No
   number is shown.
4. After the last question a *Thank you* screen shows and closes by itself after 3 s (or on a click).
   The ratings are saved.

To stop early: press **Esc**, then **Yes** at *Quit ratings?*. What was answered so far is saved, and the
file is marked *aborted*. Tell the researcher.

**With a rest first** (`--rest-seconds 300`, e.g. `windows\vas_ratings.bat --participant 0007 --session 1
--set rest-body --rest-seconds 300`): a first screen says *Please sit back, relax and keep your eyes open,
looking at the cross. This takes 5 minutes.* The RA clicks **Start**: only a fixation cross shows (no
countdown, no mouse pointer) for the 300 s, then the instruction screen and the questions follow. **Esc**
during the rest asks *Quit?*; **Yes** stops it (file marked *aborted*, `rest_completed` false). The sidecar
records `rest_seconds`, `rest_completed`, `rest_start` / `rest_end` (wall clock and LSL time) and
`rest_duration_s`.

**Post-task ratings** (`--set post-task`, `vas\post-task.json`): twelve state items after HRD and after
RRST, opened by the Session Runner's Done on those steps: DEQ 1-5 (feel a drug effect, high, dislike,
like, want more), heartbeat, breathing and stomach (the same wording as `rest-body`), clammy palms,
pleasant body sensations, anxious, sleepy; each with its own anchors. By hand:
`windows\vas_ratings.bat --participant 0007 --session 1 --set post-task --label after-hrd`.
`--label` (lower-case letters, digits and dashes) goes into the file names, a `label` CSV column and the
JSON sidecar, so the two runs of one session never share a name and say which task they followed:
`sub-0007_ses-1_vas-post-task_after-hrd_<YYYYMMDD-HHMMSS>.csv` and `..._vas-post-task_after-rrst_...`. A
repeat of the same label gets its own time stamp (or a `-2` suffix in the same second). Without
`--label`, the names are as below and `label` is empty (`null` in the JSON).

**Files** (in the participant's data folder, beside the Physio Recorder's recordings; a new time stamp per
run, never overwritten):
- `data\sub-0007\ses-1\sub-0007_ses-1_vas-rest-body_<YYYYMMDD-HHMMSS>.csv`: one row per item:
  `rating` (0 = left anchor to 100 = right anchor, one decimal; empty = not answered), `rt_s` (onset to
  Continue), `n_changes` (marker placements: the first click counts 1, each later click or drag 1),
  `onset_time` and `onset_lsl`, plus `n_visits`, `first_rating` and `time_on_item_s` for items changed after
  **Back**.
- `...json` beside it: status (`complete`, `aborted`, `error`), the item texts used, the item set file's
  SHA-256, the app version (git short hash) and what every column means.

Both files are rewritten after every answer, so a crash keeps the answers given so far. Errors go to
`logs\vas_ratings\vas-ratings_errors.txt`. Exit code 0 when every item was answered, 1 when aborted,
cancelled or on an error (from `vas_ratings.bat` the exit code is not passed on: it starts the app and
returns).

**LSL markers.** At start-up (before the rest screen) the app opens a marker stream `VAS` (type `Markers`)
and sends `rest_start`, `rest_end` (or `rest_aborted`) when there is a rest, then `vas_start`,
`item_<id>_onset`, `item_<id>_response_<rating>` (e.g. `item_heart_response_62.3`), and `vas_end` or
`vas_aborted`. The Physio Recorder records a marker stream only if it is already online when the
recording starts, so the markers are in an `.xdf` file only if the ratings app was opened before the
recording started. The CSV and JSON never depend on it: the ratings work without
LSL or without a recording.

**Item sets (researchers).** One JSON file per set in `vas\` (`vas\rest-body.json`), named with lower-case
letters, digits and dashes (the name goes into the output file names). Items are shown in the order listed.
Keys starting with `_` are notes and are ignored; any other unknown key is an error.

```json
{
  "_note": "who approved the wording, when",
  "title": "Body sensations after the resting recording",
  "instructions": "Please answer six short questions ...",
  "thank_you": "Thank you.",
  "items": [
    {"id": "heart", "question": "How strongly do you feel your heartbeat right now?",
     "left_anchor": "Not at all", "right_anchor": "Extremely"}
  ]
}
```

`id`: lower-case letters and digits, unique (used in the CSV and the LSL markers). If you add or remove
items, change the number in `instructions` too. The file's hash goes into every JSON sidecar, so any edit
to the wording can be traced to the runs that used it. `--windowed` shows a 1366x768 window instead of
full screen (to check the layout of a new set on a large monitor).

---

## RA checklist: resting recording (15 min, baseline or peak)

1. **Hub off the charger, then on.** Unplug the charger first: never put sensors on anyone, or record,
   while the hub is on the charger. Press the button on the biosignalsplux hub; its light blinks.
   Battery shows in the app (a red `battery unknown: UNPLUG THE HUB FROM THE CHARGER ...` usually means
   it is still on the charger).
2. **Sensors on the participant.** Respiration belt around the lower chest, snug but comfortable.
   ECG electrodes on clean, dry skin, leads clipped on (see *ECG electrode placement* below):
   **red under the right collarbone, black on the lower left ribs, white on a bony spot** (left
   collarbone or hip bone). Cables into the hub: **belt in port 1, ECG in port 2**.
3. Open **Physio Recorder** (desktop shortcut).
4. Fill in **Participant** and **Session**, and pick **Rest - baseline** or **Rest - peak**
   (15 min is filled in).
5. Click **1 Check signals**. Wait about 15 s.
   - Every channel title should turn **green** (e.g. `ECG2 HR 68 bpm`, `RESP1 14 breaths/min`).
   - Amber or red means fix it first. See *What the warnings mean* below.
6. Click **2 Start recording**. The screen turns grey with instructions for the participant.
   - If this participant, session and recording were already recorded, the app first asks
     *... was already recorded at HH:MM (file). Record again as a new file?* **No** unless you mean to
     repeat it (a repeat is saved as a new `_run-2` file, never over the first).
7. Read or explain the instructions, then **press Space**. A fixation cross shows for 15 minutes.
   - To stop early: press **Esc twice**, then **Y**.
8. When it says *Finished*, check the **Last recording** panel on the right:
   - **PASS**: done.
   - **CHECK**: lines marked `!` say what went wrong. Note it in the session log and tell the researcher.

## RA checklist: RRST (with flow sensor)

1. Plug the **RRST device** straight into the laptop (not the USB hub), plug in the **SensorBridge** (flow sensor) and switch on the **PLUX hub**.
2. Sensors on the participant (belt, ECG) as above. Mouthpiece and circuit connected, with the
   flow sensor arrow **pointing toward the participant**.
3. Open **Physio Recorder**, fill in Participant/Session, pick **RRST**.
4. Click **1 Check signals**. The flow sensor connects automatically ("Flow sensor: connected" in the
   status line). Ask the participant for **one or two test breaths through the mouthpiece**:
   the Flow trace should show the breaths and its title should go green.
5. **Start RRST** in MATLAB, from `Desktop\cannabodies\rrst-toolkit`:
   `cfg = pilotConfig(); cfg.device.port = "COM7"; runRRST(cfg)`.
   **Recording starts by itself** as soon as RRST is running (the app beeps and says
   *Recording started AUTOMATICALLY*); RRST waits until the recorder receives its triggers.
   Run the task as normal.
   - If it doesn't start (red banner, e.g. flow sensor not connected, Participant not filled in): fix it,
     and recording starts by itself. Or click **2 Start manually** to record without the flow sensor.
6. **Recording stops by itself** a few seconds after RRST finishes (*Recording stopped AUTOMATICALLY:
   RRST ended (session_end_...)*). Only if it doesn't stop: click **Stop recording**, then confirm.
7. Check the **Last recording** panel: PASS / CHECK. `RRST triggers: N (k onsets)`: each trial sends
   about 9 triggers, 2 of them onsets (one per breath). The pilot's 100 trials give about 900 triggers
   and 200 onsets, plus a few more for repeated trials. A shorter or aborted run gives fewer.

## RA checklist: effort task (dynamometer)

1. **Hub on.** Press the button on the biosignalsplux hub; its light blinks.
2. Sensors on the participant (belt, ECG) as above: belt in port 1, ECG in port 2. No flow sensor.
3. Open **Physio Recorder**, fill in Participant/Session, pick **Effort task (dynamometer)**.
4. Click **1 Check signals**. Wait about 15 s: every channel title should turn **green**.
5. **Start the effort task** (PsychoPy). **Recording starts by itself** as soon as the task is running
   (the app beeps and says *Recording started AUTOMATICALLY*); the task waits until the recorder receives
   its triggers. Run the task as normal. The state line counts the `EffortReward markers` as they come in.
   - If it doesn't start (red banner): fix what it says, and recording starts by itself. Or click
     **2 Start manually**.
6. **Recording stops by itself** a few seconds after the task finishes (*Recording stopped AUTOMATICALLY:
   EffortReward ended (task_end)*). Only if it doesn't stop: click **Stop recording**, then confirm.
7. Check the **Last recording** panel: PASS / CHECK. `EffortReward triggers: N` should be well above 0;
   `0`, or no `EffortReward` line at all, means the task's triggers were not recorded: note it and tell
   the researcher.

## RA checklist: HRD (heart rate discrimination)

The ECG and breathing belt are recorded during HRD whichever heart signal HRD uses (PLUX ECG or the
Nonin backup), so the PLUX hub and sensors go on in both cases.

1. **Hub off the charger, then on.** Sensors on the participant as above (belt in port 1, ECG in port 2).
   With the Nonin backup: Nonin plugged in, finger in, as well.
2. Open **Physio Recorder**, fill in Participant/Session, pick **HRD**. Click **1 Check signals**; wait
   until every channel title is **green**.
3. Open **HRD** (desktop shortcut), fill in its dialog. **Recording starts by itself** when HRD starts
   (the app beeps and says *Recording started AUTOMATICALLY*). Run the task as normal.
4. **Recording stops by itself** a few seconds after HRD finishes (*Recording stopped AUTOMATICALLY:
   HRD ended (HRD_end)*). Only if it doesn't stop: click **Stop recording**, then confirm.
5. Check the **Last recording** panel: PASS / CHECK, and `HRD triggers: N` above 0.

Needs an HRD launcher that sends the `HRD` trigger stream; with an older launcher the recording does not
start or stop by itself (click **2 Start manually** after HRD has started, **Stop recording** when it ends).

**All three tasks:** the recording also stops by itself if the task crashes or is closed (its trigger
stream gone for about 15 s): *Recording stopped AUTOMATICALLY: ... closed before it finished. Recording
saved.* Note it and tell the researcher. If you click **2 Start manually** for a task that was already
recorded for this participant and session, the app asks first (answer **No** unless you mean to repeat
it). A repeat that starts by itself is recorded without asking. Either way a repeat is a new file, and
the banner names both files: *REPEAT: ... was already recorded at 10:12 (earlier file). This recording
is a new file: ..._run-2_physio.xdf*.

## Devices on this PC

The **Devices** tick boxes say which devices this PC has: **PLUX hub** and **Flow sensor**. They are
remembered (in `devices.json`) and can be changed only while disconnected. An unticked device is not
started, not waited for, and not expected in the summary. RRST then records with whatever is ticked:
hub + flow, hub only, flow only, or task triggers only. Rest recordings need the PLUX hub.

**Hub: 00:07:80:xx:xx:xx [Change]** next to the tick boxes is this PC's own PLUX hub (each site has its
own). Its MAC is printed on the hub's label.
- The first time, it says *not set yet*: **Check signals** finds the hub paired with this PC and keeps it.
  If several hubs are paired, a window asks which one; pick the one whose MAC is on your hub's label.
- To use another hub: **Disconnect**, click **Change**, pick it from the list or type its MAC
  (six pairs such as `00:07:80:4D:33:82`), then **OK**.
- A new hub must first be paired in **Windows Settings > Bluetooth & devices > Add device** (hub switched
  on). Right after pairing the hub may not be found yet: wait a minute, then *Check signals* again.

**ECG electrode placement** (lab ECG sensor, checked 2026-11-27 on a test recording: R and T waves
upright, HR 84):

| Lead | Where |
|---|---|
| **Red** | just under the **right** collarbone |
| **Black** | **left** side, on the lower ribs |
| **White** (reference) | a bony spot away from the heart: left collarbone or hip bone |

In *Check signals*, the ECG trace must show tall, sharp spikes pointing **up**, each followed by a
smaller rounded bump (also up). Spikes pointing **down** mean red and black are swapped: swap them
and *Check signals* again. With this placement the R peaks are large (in the test, close to the top
of the hub's range); if the ECG title says `CLIPPING`, move red and black a little closer together.

**Sensor cables:** belt in **port 1**, ECG in **port 2** of the hub (the lab's standard wiring). Sensors
with an ID chip are recognised on any port. Sensors **without** an ID chip are not: the app then assumes
the standard wiring, and the hub line says *sensors have no ID chip, assuming breathing belt (RESP) on
port 1, ECG on port 2*. If a channel then says `FLAT`, check the cable is in the right port. A site that
wires differently: the researcher sets `"ports"` in `devices.json`, e.g. `"ports": {"1": "RESP", "2": "ECG"}`.

## What the window shows

- The line under the hub status says what is happening, at a glance:
  `RECORDING sub-01 ses-1 since 10:39 (4:12), 57 RRST markers, last: trial_5_go` while a task is recorded
  (the time ticks; the marker count grows as the task runs), `SAVING the recording ...` after it stops,
  and `Not recording` otherwise.
- The window never hides itself during a recording: the task runs on the participant screen, the app
  stays where it is.
- The large banner below it says what to do next, or what is wrong. Important lines (a task that could
  not start recording, *Recording stopped AUTOMATICALLY*, *REPEAT*) stay at the top of the banner until
  they no longer apply, the next recording starts, or you change Participant, Session or Recording.
- Participant, Session and Recording cannot be changed while a recording starts, runs or is saved.

## What the warnings mean

| Message | What to do |
|---|---|
| The Physio Recorder window seems to have vanished | It does not close or hide itself during a recording. Look on the taskbar / the other screen (it may be behind the task). The state line says whether it is still recording. |
| `Internal error: see logs\app_<date>-<time>.log` (banner) | Something unexpected went wrong inside the app; the details are in that log. Recording usually goes on: check the state line, then tell the researcher and send the log. |
| `RECORDING ..., 0 RRST markers, last: none yet` for minutes | The task is not sending triggers: is it waiting at a prompt in MATLAB? Was it restarted after the recording started? Then the recording stops by itself about 20 s later and the new task run starts recording by itself; if not, Stop, and the new run is picked up. |
| `Recording stopped AUTOMATICALLY: RRST ended (session_end_...)` (or `HRD ended`, `EffortReward ended`) | Normal: the task sent its end marker; the recording went on 5 s more, then stopped. Check the summary. |
| `Recording stopped AUTOMATICALLY: ... closed before it finished. Recording saved.` | The task closed or crashed without its end marker. The data up to then is saved. Note it and tell the researcher. A restarted task starts a new recording by itself. |
| `... was already recorded at HH:MM (...). Record again as a new file?` | This participant, session and recording already has a file. **No** if you clicked Start by mistake; **Yes** to repeat it (saved as `_run-2`, `_run-3`, ...). |
| `REPEAT: ... was already recorded at ... This recording is a new file: ...` (banner) | This recording repeats an earlier one (confirmed by you, or the task was started again and recorded by itself). Both files are kept; note which is which in the session log. |
| `<task> started - NOT RECORDING: fill in the form (...)` (red, top of the banner) | The task is running but the form is incomplete. Fill in Participant/Session: recording starts by itself a few seconds after you stop typing. |
| `RRST: running, already recorded` (hub line) | This task run was already recorded, then stopped. Click Start manually to record it again, or restart the task (a new run starts recording by itself). |
| `RRST: no task markers recorded` (summary) | The task was not running while recording, or was still waiting at its start prompt. |
| `EffortReward triggers: 0` (summary) | The effort task was not running while recording, or was still at its first screen. |
| `battery unknown: UNPLUG THE HUB FROM THE CHARGER ...` (hub line, red) | The hub is probably on the charger. Unplug it before sensors touch the participant; *Disconnect* and *Check signals* again, and the battery then shows. |
| `Could not connect to the hub 00:07:80:...` | Hub switched on? Charged? Within a few metres? OpenSignals closed? Is it **this PC's hub** (MAC on its label = the one shown)? If not, *Change*. Then *Check signals* again. |
| `No PLUX hub found` | The hub is not paired with this PC: switch it on, pair it in Windows Bluetooth settings (see *Devices on this PC*), then *Check signals* again. Or *Change* and type the MAC from its label. |
| `sensors have no ID chip, assuming ...` (hub line) | Normal for some sensors. Belt must be in port 1, ECG in port 2; a channel that stays `FLAT` is probably in the wrong port. |
| `NO DATA` / `Lost the hub` | Hub turned off, out of range or battery empty. Recording up to that point is saved. |
| `FLAT - sensor not connected or not on the body` | Sensor cable not plugged into the hub, or sensor not on the participant. |
| `CLIPPING` | Signal too large: check placement, ask the participant to keep still. |
| `50 Hz mains noise - check electrodes...` | ECG electrodes not on skin, dried out, or leads unclipped. Replace electrodes / re-clip. |
| `no clear heartbeat - check electrodes and lead colours` | Electrodes on but no clean beat: check positions and lead colours. |
| `no clear breathing - check belt tension / position` | Belt too loose or too high/low. Tighten slightly, move to the lower chest. |
| Flow: `no breaths through the circuit` | Normal between RRST trials. During setup: mouthpiece in? Circuit sealed? |
| Flow: `REVERSE FLOW` | Flow sensor mounted backwards: arrow must point toward the participant. |
| Flow: `CONSTANT FLOW` | Air moving all the time: leak in the circuit or a draught. |
| Flow: `NOT CONNECTED` / `SensorBridge not found` | USB cable, or close SEK-ControlCenter (only one program can use the bridge). Then *Retry flow sensor*. |
| SensorBridge broken, a spare **Sensirion RS485-USB sensor cable** at hand | Plug the SFM3019 into the cable and the cable into the laptop, with the SensorBridge unplugged. flow_lsl.py uses the cable by itself (scc1_cable.py; bench-tested 1000 Hz, 0 gaps). Unplug the Nonin first: both cables have the same USB ID. Kit check and the runner device check still look only for the SensorBridge: use *Continue anyway*. A new cable: run `scc1_probe.py` once. |
| `Task triggers not found` (RRST) | RRST isn't running: start it in MATLAB; recording then starts by itself. |
| `RRST is waiting for the recorder, but the flow sensor is not connected` | *Retry flow sensor* (USB cable, SEK-ControlCenter closed); recording then starts by itself. Or click Start manually to record without flow. |
| `Dropped samples` > 0 | Bluetooth dropouts: keep the hub close to the laptop and charged. |

## For researchers

- `record.py`: command-line recorder (`--sub 01 --ses 1 --minutes 5`, or `--task rrst` to record until Ctrl+C).
- `check_xdf.py <file>`: the PASS/CHECK summary for any recording.
- Logs are never overwritten: the app writes `logs\app_YYYYMMDD-HHMMSS.log` per start (the hub and flow
  streamers their own `logs\hub_...` / `logs\flow_...`), and LabRecorder writes
  `<recording>_physio_YYYYMMDD-HHMMSS.labrecorder.log` next to each recording.
- `rrst_figures.py <file> [--out <folder>]`: the RRST figures (task or bench), run by the app after Stop.
- Tests: `.venv\Scripts\python.exe -m pytest` (in `tests\`).
- `epoch.py <file> --stream Flow --events "interval\d_onset_" --pre 1 --post 3 --groups load null`:
  per-trial epochs + averages (RRST markers: see the rrst-toolkit README, "Event markers (LSL)").
- `segments.py <file> --start "level_(\w+)_ready" --end "level_{}_done"`: variable-length segments
  (wedge-level bench test).
- `plux_lsl.py --list` / `flow_lsl.py --list`: check that a device connects; prints the sensors detected.
- `plux_lsl.py --find`: the biosignalsplux hubs paired with this PC (their MACs); the app uses the same search.
  `plux_lsl.py --mac 00:07:80:xx:xx:xx` picks the hub (the command-line default is the original lab hub; the app
  always passes this PC's hub from `devices.json`).
- `devices.json` (per PC, not in git): `{"plux": true, "flow": true, "hub": "00:07:80:...", "ports": {"1": "RESP",
  "2": "ECG"}}`. `ports` is the sensor kind per hub port for sensors without an ID chip (missing = this standard
  wiring); the app passes it as `plux_lsl.py --port-kinds 1=RESP,2=ECG`. Chip sensors keep the chip's kind;
  with no sensor detected at all, the ports in the map are recorded. Assumed kinds are noted in the PLUX
  stream's metadata (`kinds_from_port_map`).
- Streams: `PLUX` (raw ADC counts, int32; column 0 `nSeq`), `Flow` (slm, degC; column 0 `nSeq`),
  `SessionMarkers` (`<task>_start` / `<task>_end` / `<task>_end_early`), task markers (e.g. `RRST`, `EffortReward`).
- Software: Python 3.13 venv in `.venv` (PLUX's API has no 3.11 build), LabRecorder 1.18 in `LabRecorder\`,
  PLUX API binaries in `vendor\plux\`.

## Setting up a new PC

1. Install Python 3.13 (64-bit) for the current user. It doesn't need to be on PATH.
2. From this folder: `py -3.13 -m venv .venv`, then `.venv\Scripts\python.exe -m pip install -r requirements.txt`.
3. Download LabRecorder 1.18.0 for Windows (github.com/labstreaminglayer/App-LabRecorder, releases)
   and unzip it into `LabRecorder\`, so that `LabRecorder\LabRecorderCLI.exe` exists.
4. Pair this site's PLUX hub in Windows Bluetooth settings. Then check it: `.venv\Scripts\python.exe plux_lsl.py --find`
   shows its MAC, and `.venv\Scripts\python.exe plux_lsl.py --mac <MAC> --list` connects and prints the sensors.
5. Open the app and set **Devices** for this PC. Click **Check signals** once: it finds the hub and remembers it
   (**Hub:** line). If the sensors have no ID chip and the wiring is not belt 1 / ECG 2, set `"ports"` in `devices.json`.

Recordings in `data\` stay out of git, except the researchers' own pilot recordings listed in `.gitignore`.

## License

Apache 2.0; see [LICENSE](LICENSE). The PLUX API in `vendor/plux/` is distributed under its own Apache 2.0 licence.
