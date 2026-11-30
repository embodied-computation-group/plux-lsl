"""The post-task state rating set (vas/post-task.json) and vas_ratings.py's --label (two runs of one set in
one session, after HRD and after RRST, in separate, distinguishable files)."""
import csv
import datetime
import json

import pytest

import vas_ratings as vr

T0 = datetime.datetime(2026, 11, 30, 10, 15, 0)

# The study lead's wording, in order: (id, question, left anchor, right anchor)
POST_TASK = [
    ("deq1", "Do you FEEL a drug effect right now?", "Not at all", "Extremely"),
    ("deq2", "Are you HIGH right now?", "Not at all", "Extremely"),
    ("deq3", "Do you DISLIKE any of the effects you are feeling right now?", "Not at all", "Extremely"),
    ("deq4", "Do you LIKE any of the effects you are feeling right now?", "Not at all", "Extremely"),
    ("deq5", "Would you like MORE of the drug you took, right now?", "Not at all", "Extremely"),
    ("heart", "How strongly do you feel your heartbeat right now?", "Not at all", "Extremely"),
    ("breathing", "How strongly do you feel your breathing right now?", "Not at all", "Extremely"),
    ("stomach", "How strongly do you feel sensations in your stomach right now?", "Not at all", "Extremely"),
    ("palms", "My palms feel clammy.", "Not at all", "Very much so"),
    ("pleasantbody", "How pleasant does your body feel right now, such as feeling warm, comfortable, or tingly?",
     "No pleasant sensations", "Very pleasant body sensations"),
    ("anxious", "How anxious or nervous do you feel right now?", "No anxiety", "Severe anxiety or panic"),
    ("sleepy", "How tired or sleepy do you feel right now?", "Not tired at all", "Extremely tired and sleepy"),
]


# ---- the item set

def test_post_task_set_has_the_twelve_items_word_for_word():
    s = vr.load_item_set("post-task")
    assert s["name"] == "post-task"
    assert [(i["id"], i["question"], i["left_anchor"], i["right_anchor"]) for i in s["items"]] == POST_TASK
    assert s["instructions"].startswith("Please answer twelve short questions")
    assert "study lead" in s["note"]


def test_post_task_body_items_are_the_rest_body_items():
    rest = {i["id"]: i for i in vr.load_item_set("rest-body")["items"]}
    post = {i["id"]: i for i in vr.load_item_set("post-task")["items"]}
    for iid in ("heart", "breathing", "stomach"):
        assert post[iid] == rest[iid], iid


def test_post_task_file_has_the_rest_body_format():
    rest = json.loads((vr.VAS_DIR / "rest-body.json").read_text(encoding="utf-8"))
    post = json.loads((vr.VAS_DIR / "post-task.json").read_text(encoding="utf-8"))
    assert list(post) == list(rest)                        # _note, title, instructions, thank_you, items
    assert all(list(i) == ["id", "question", "left_anchor", "right_anchor"] for i in post["items"])
    assert post["thank_you"] == rest["thank_you"]


# ---- --label

def test_label_argument():
    args = vr.parse_args(["--participant", "0007", "--session", "1", "--set", "post-task", "--label", "after-hrd"])
    values, problems = vr.validate_args(args.participant, args.session, args.set_name, args.rest_seconds, args.label)
    assert problems == [] and values["label"] == "after-hrd" and values["set"] == "post-task"
    assert vr.parse_args([]).label is None
    assert vr.validate_args("0007", "1", "post-task")[0]["label"] == ""


@pytest.mark.parametrize("label", ["After-HRD", "after_hrd", "after hrd", "-hrd", "hrd-", "after--hrd", "a" * 41])
def test_label_must_be_lower_case_words_with_dashes(label):
    _, problems = vr.validate_args("0007", "1", "post-task", 0, label)
    assert problems == ["Label: lower-case letters, digits and single dashes, at most 40 characters, "
                        "e.g. after-hrd"]


def output(tmp_path, label="", started=T0):
    item_set = vr.load_item_set("post-task")
    return vr.Output(item_set, "0007", "1", data_dir=tmp_path / "data", started=started, version="abc1234",
                     label=label)


def test_label_is_in_the_file_name(tmp_path):
    folder = tmp_path / "data" / "sub-0007" / "ses-1"
    out = output(tmp_path, "after-hrd")
    assert out.csv_path == folder / "sub-0007_ses-1_vas-post-task_after-hrd_20261130-101500.csv"
    assert out.json_path == folder / "sub-0007_ses-1_vas-post-task_after-hrd_20261130-101500.json"
    assert output(tmp_path).csv_path.name == "sub-0007_ses-1_vas-post-task_20261130-101500.csv"   # no label


def answered(out, n=None):
    """A run of the post-task set with every item (or the first n) answered, saved."""
    run = vr.VasRun(out.item_set["items"])
    run.start()
    for k in range(len(out.item_set["items"]) if n is None else n):
        run.place(10 + k)
        run.next()
    out.save(run)
    return run


def test_two_post_task_runs_in_one_session_never_overwrite_each_other(tmp_path):
    hrd = output(tmp_path, "after-hrd")
    rrst = output(tmp_path, "after-rrst")              # same second
    again = output(tmp_path, "after-hrd")              # a repeat of the same label, same second
    answered(hrd)
    answered(rrst, n=3)
    names = {hrd.csv_path.name, rrst.csv_path.name, again.csv_path.name}
    assert len(names) == 3
    assert again.csv_path.name == "sub-0007_ses-1_vas-post-task_after-hrd_20261130-101500-2.csv"
    for out, label, n in ((hrd, "after-hrd", 12), (rrst, "after-rrst", 3)):
        side = json.loads(out.json_path.read_text(encoding="utf-8"))
        assert side["label"] == label and side["set"] == "post-task" and side["items_answered"] == n
        with open(out.csv_path, encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        assert len(rows) == 12 and {r["label"] for r in rows} == {label} and {r["set"] for r in rows} == {"post-task"}
    assert json.loads(hrd.json_path.read_text(encoding="utf-8"))["items"][9]["id"] == "pleasantbody"


def test_no_label_is_null_in_the_sidecar_and_empty_in_the_csv(tmp_path):
    out = output(tmp_path)
    answered(out, n=1)
    assert json.loads(out.json_path.read_text(encoding="utf-8"))["label"] is None
    with open(out.csv_path, encoding="utf-8", newline="") as f:
        assert {r["label"] for r in csv.DictReader(f)} == {""}
    assert vr.CSV_COLUMNS[:4] == ["participant", "session", "set", "label"]
