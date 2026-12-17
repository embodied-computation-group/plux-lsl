"""The rest-hrd-rrst protocol (5-minute rest + body ratings, HRD and RRST counterbalanced) and its short
item set vas/post-task-body.json. No window is opened."""
import session_runner as sr
import vas_ratings as vr

PY = "C:\\cannabodies\\plux-lsl\\.venv\\Scripts\\pythonw.exe"
CWD = "C:\\cannabodies\\plux-lsl"
VALUES = {"participant": "0007", "session": "1", "initials": "JD", "ra": "JD", "language": "english"}


def ratings(label, extra=()):
    return [PY, "vas_ratings.py", "--participant", "{participant}", "--session", "{session}",
            "--set", "post-task-body", "--label", label, *extra]


def test_post_task_body_is_the_four_body_items_of_post_task_word_for_word():
    short = vr.load_item_set("post-task-body")
    full = {i["id"]: i for i in vr.load_item_set("post-task")["items"]}
    assert [i["id"] for i in short["items"]] == ["heart", "breathing", "stomach", "palms"]
    for item in short["items"]:
        assert item == full[item["id"]], item["id"]
    assert full["palms"]["question"] == "My palms feel clammy."
    assert short["instructions"].startswith("Please answer four short questions about how your body feels")
    assert short["title"] == "Body sensations right now"


def test_protocol_steps_order_and_counterbalance():
    p = sr.load_protocol("rest-hrd-rrst")
    assert [s["id"] for s in p["steps"]] == ["rest-vas", "hrd", "rrst"]
    assert p["counterbalance"] == {"steps": ["hrd", "rrst"], "rule": "participant_parity"}
    assert "PROVISIONAL" not in p["order_status"] and "confirmed" in p["order_status"]
    assert p["participant_digits_only"] is True and p["language"] == "english"
    assert p["devices"] == ["physio_recorder", "rrst_teensy", "sensorbridge"]
    odd, _, _ = sr.session_plan(p, ("JD", "0007", "1"), "real")
    even, _, _ = sr.session_plan(p, ("JD", "0008", "1"), "real")
    assert [s["id"] for s in odd["steps"]] == ["rest-vas", "hrd", "rrst"]
    assert [s["id"] for s in even["steps"]] == ["rest-vas", "rrst", "hrd"]


def test_rest_is_five_minutes_then_the_short_set():
    rest = sr.load_protocol("rest-hrd-rrst")["steps"][0]
    assert rest["launch"]["command"] == ratings("after-rest", ("--rest-seconds", "300"))
    assert rest["launch"]["cwd"] == CWD
    assert rest["physio"] == {"recording": "Rest + VAS", "control": "while_running", "wait_for_stream": "VAS"}
    assert rest["variants"] == {"test": ["--rest-seconds", "10"]} and rest["after"] is None
    assert len(rest["instructions"]) <= sr.INSTRUCTIONS_MAX


def test_hrd_and_rrst_launch_like_physio_hrd_rrst_and_rate_the_short_set_after():
    new = {s["id"]: s for s in sr.load_protocol("rest-hrd-rrst")["steps"]}
    old = {s["id"]: s for s in sr.load_protocol("physio-hrd-rrst")["steps"]}
    for sid in ("hrd", "rrst"):
        for key in ("title", "instructions", "prompts", "launch", "physio", "variants", "tutorial"):
            assert new[sid][key] == old[sid][key], (sid, key)
        after = new[sid]["after"]
        assert after["command"] == ratings(f"after-{sid}")
        assert after["physio"] == old[sid]["after"]["physio"]
        assert "four sliders" in new[sid]["more"] and "twelve" not in new[sid]["more"]
    assert "--signal" in new["hrd"]["launch"]["command"] and "plux" in new["hrd"]["launch"]["command"]


def test_check_passes(capsys):
    sr.main(["--check", "rest-hrd-rrst"])
    out = capsys.readouterr().out
    assert out.count("(after Done): ") == 2
