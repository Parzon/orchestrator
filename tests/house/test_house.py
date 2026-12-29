"""The house agents, on invented folders and an invented server."""

import json
from datetime import UTC, date, datetime

import pytest

from orchestrator.house import day, ideas, memory, night_shift, places, projects, server
from orchestrator.house.speaking import CannotAnswerError, Order, read_order

NOW = datetime(2026, 12, 29, 6, 0, tzinfo=UTC)
STATE = {
    "gpu": {
        "ok": True,
        "value": {
            "temperature_c": 85,
            "utilization_percent": 90,
            "memory_used_mib": 28672,
            "memory_total_mib": 49152,
        },
    },
    "host": {
        "ok": True,
        "value": {
            "memory_used_mib": 16384,
            "memory_total_mib": 65536,
            "disk_free_gib": 500,
            "disk_total_gib": 1000,
            "uptime_seconds": 7200,
        },
    },
    "model": {"ok": True, "value": {"slots_busy": 3, "slots_total": 3, "waiting": 2}},
    "services": {
        "ok": True,
        "value": [{"id": "model", "title": "Language model", "state": "on", "since": None}],
    },
    "alerts": {"ok": True, "value": []},
}


def last(events) -> dict:
    return list(events)[-1]


def run(title, state, at="2026-12-29T01:00:00Z", name="q", kind="task"):
    return {"name": name, "title": title, "state": state, "started_at": at, "kind": kind, "summary": ""}


@pytest.mark.parametrize(
    ("request_", "part"),
    [
        ("is all well", "Everything is fine, and nothing failed since yesterday."),
        ("how hot is the card", "The graphics card is at 85 degrees, which is warm, and 90 percent busy."),
        ("how much memory is free on the card", "The graphics card has 20 of 48 gigabytes free."),
        ("free memory", "48 of 64 gigabytes of memory are free."),
        ("disk full?", "The disk is 50 percent full, with 500 gigabytes free."),
        (
            "is the model up",
            "The language model is up, with 3 of 3 places taken, and 2 requests in the line.",
        ),
        ("did the backup run", "I have no record of a backup."),
        ("since when is it on", "The machine has been on for 2 hours."),
    ],
)
def test_server(request_, part):
    assert server.spoken(request_, STATE, [], NOW) == part


def test_a_failure_that_was_repaired_is_not_told():
    runs = [
        run("E1 parse", "failed", "2026-12-29T01:00:00Z"),
        run("E1 parse", "ok", "2026-12-29T02:00:00Z"),
        run("E2 rank it: well", "failed"),
        run("old", "failed", "2026-12-27T01:00:00Z"),
    ]
    assert server.failures(runs, NOW) == "1 job did not end well in the last day: rank it."


def test_a_source_that_failed_is_not_shown_as_a_number():
    assert server.graphics_card({"gpu": {"ok": False, "value": None}}) == "The graphics card does not answer."


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCHESTRATOR_PROJECTS", str(tmp_path))
    monkeypatch.setenv("ORCHESTRATOR_BRIEFINGS", str(tmp_path / "out"))
    monkeypatch.setenv("ORCHESTRATOR_FACTS", str(tmp_path / "voice" / "facts.md"))
    (tmp_path / "ideas").mkdir()
    (tmp_path / "ideas" / "README.md").write_text("# Ideas\n")
    (tmp_path / "out" / "2026-12-28").mkdir(parents=True)
    items = [
        {
            "title": "Show HN: Lamp – a lamp that thinks and has a very long title for one lamp",
            "summary": "A lamp.",
            "url": "u",
        },
        {"title": "Small models", "summary": "They are small.", "url": "v", "reason": "r"},
    ]
    (tmp_path / "out" / "2026-12-28" / "meta.json").write_text(json.dumps({"items": items}))
    (tmp_path / "YOUR-TODO.md").write_text(
        "# x\n- [ ] **Reset the login.** Soon.\n- [x] done\n- [ ] Call the bank: today\n"
    )
    return tmp_path


def test_the_day(folder):
    assert last(day.answer(Order("good morning")))["reply"] == (
        "2 items in the briefing of Monday, there is no newer one. One: Lamp. Two: Small models. "
        "2 things waiting for you. The first 2: Reset the login; Call the bank."
    )
    assert (
        last(day.answer(Order("tell me about the second item")))["reply"] == "Small models. They are small."
    )
    assert last(day.answer(Order("the ninth item")))["reply"] == "The briefing has only 2 items."
    assert day.headlines(None, [], date(2026, 12, 29))[0] == "There is no briefing yet."


@pytest.mark.parametrize(
    ("said", "number"),
    [
        ("the second one", 1),
        ("item 4", 3),
        ("number three", 2),
        ("the last one", -1),
        ("top three", None),
        ("first three items", None),
    ],
)
def test_which_item(said, number):
    assert day.item_number(said) == number


def test_an_idea_is_saved_once_and_the_cockpit_can_read_it(folder):
    order = Order("note down an idea, a lamp: for the hall", turn="20261229-t-0")
    assert last(ideas.answer(order))["reply"] == "Saved in the idea box: A lamp: for the hall."
    ideas_before = sorted((folder / "ideas").iterdir())
    last(ideas.answer(order))
    assert sorted((folder / "ideas").iterdir()) == ideas_before
    (file,) = [path for path in ideas_before if path.name != "README.md"]
    assert file.name.endswith("-a-lamp-for-the-hall.md")
    lines = file.read_text().split("\n")
    assert lines[0] == "---"
    assert lines[1].startswith("id: 2026")
    assert lines[2] == "status: open"
    assert file.read_text().endswith("---\n\nA lamp: for the hall\n")
    assert (
        last(ideas.answer(Order("which ideas are open")))["reply"]
        == "1 idea is open. It is: A lamp: for the hall."
    )


@pytest.mark.parametrize(
    ("request_", "idea"),
    [
        ("I got one idea, what if the tutor calls me", "What if the tutor calls me"),
        ("put this in the idea box, bigger fans", "Bigger fans"),
        ("idea. count bicycles", "Count bicycles"),
        ("save an idea", ""),
        ("a clock without hands", "A clock without hands"),
    ],
)
def test_the_words_around_an_idea_are_left_out(request_, idea):
    assert ideas.idea_text(request_) == idea


def test_facts_are_remembered_told_and_forgotten_after_a_tap(folder):
    file = folder / "voice" / "facts.md"
    assert last(memory.answer(Order("what do you remember")))["reply"].startswith("You have not asked me")
    assert (
        last(memory.answer(Order("remember that my licence ends in March")))["reply"]
        == "I will remember: My licence ends in March."
    )
    assert (
        last(memory.answer(Order("remember that my licence ends in march.")))["reply"]
        == "I know that already."
    )
    last(memory.answer(Order("don't forget that Meera comes on Sunday")))
    file.write_text(file.read_text().replace("# What", "# My own title: what"))
    assert (
        last(memory.answer(Order("what do you know about my licence")))["reply"]
        == "My licence ends in March."
    )
    asked = last(memory.answer(Order("forget the thing about Meera")))["confirm"]
    assert asked["tap"] is True
    assert "Meera" in file.read_text()
    assert last(memory.answer(Order("forget it", confirmed=asked["id"])))["reply"] == "Forgotten."
    last(memory.answer(Order("forget it", confirmed=asked["id"])))
    assert "Meera" not in file.read_text()
    assert file.read_text().startswith("# My own title: what")
    assert "licence" in file.read_text()


QUEUES = [
    {
        "name": "inbox1",
        "done": 3,
        "total": 5,
        "stopped": False,
        "running": {"title": "sort mail"},
        "blocked": [],
    },
    {"name": "docs2", "done": 1, "total": 4, "stopped": False, "running": None, "blocked": ["D2"]},
    {"name": "old", "done": 9, "total": 9, "stopped": True, "running": None, "blocked": []},
]


@pytest.mark.parametrize(
    ("words", "answer"),
    [
        (
            "how is the night shift doing",
            "2 queues at work. inbox1 has done 3 of 5 tasks, now: sort mail. "
            "docs2 has done 1 of 4 tasks, 1 task blocked, nothing is running right now.",
        ),
        ("how many tasks are left in inbox one", "inbox1 has done 3 of 5 tasks, now: sort mail."),
        ("how far is the queue holiday", "I do not find that queue. There are inbox1, docs2 and old."),
        ("is anything blocked", "1 task blocked: docs2, task D2."),
    ],
)
def test_progress_of_the_queues(words, answer):
    assert night_shift.progress(words, QUEUES) == answer


@pytest.mark.parametrize(
    ("verb", "words", "action"),
    [("stop", "stop the in box one queue", "stop:inbox1"), ("resume", "start old again", "resume:old")],
)
def test_a_queue_is_only_stopped_after_a_tap(verb, words, action):
    asked = last(night_shift.question(verb, words, QUEUES))["confirm"]
    assert (asked["id"], asked["tap"]) == (action, True)


@pytest.mark.parametrize("words", ["stop all queues", "stop the queue", "stop the garden queue"])
def test_when_it_is_not_clear_which_queue_nothing_is_offered(words):
    assert (
        last(night_shift.question("stop", words, QUEUES))["reply"]
        == "Which one? Active are inbox1 and docs2."
    )


def test_only_known_actions_reach_the_program(monkeypatch):
    calls = []
    monkeypatch.setattr(night_shift, "run_program", lambda command: calls.append(command) or "")
    last(night_shift.act("stop:inbox1"))
    for action in ("land:inbox1", "stop:../x", "stop:a b", "stop:--help", ""):
        with pytest.raises(CannotAnswerError):
            last(night_shift.act(action))
    assert calls == [["nightshift", "stop", "inbox1"]]


def project(number, title, **values):
    base = {
        "id": number, "title": title, "status": "not-started", "verdict": "build", "pitch": f"{title} is nice.", "file": "f",
        "cost_usd_to_start": 0, "cost_usd_full": 0, "phase1_needs_purchase": False, "daily_use": 3, "cool": 3,
        "checks_before_acting": [],
    }  # fmt: skip
    return {**base, **values}


PROJECTS = [
    project(1, "Night Shift", status="running"),
    project(2, "The Briefing", status="started"),
    project(3, "Robot Arm Apprentice", cost_usd_full=300, verdict="simulate-only"),
    project(4, "House Eyes", daily_use=5),
    project(5, "Desk Robot", status="dropped", pitch="Dropped: no daily use."),
]


@pytest.mark.parametrize(
    ("request_", "answer"),
    [
        ("how far is the briefing", "The Briefing is started, real code exists. The verdict is: build it."),
        (
            "what does the robot arm cost",
            "Robot Arm Apprentice costs nothing to start, and up to 300 dollars with everything.",
        ),
        ("what is project four", "House Eyes is nice. It is not started."),
        ("tell me about house ice", "House Eyes is nice. It is not started."),
        ("why did we drop the desk robot", "Desk Robot was dropped. Dropped: no daily use."),
        ("which projects are started", "The Briefing."),
        ("what can I build next", "House Eyes: House Eyes is nice."),
        ("give me the list", "5 projects: 1 running, 1 started, 2 not started and 1 dropped."),
    ],
)
def test_projects(request_, answer):
    assert projects.spoken(request_, PROJECTS)[0] == answer


def test_what_cannot_be_read_is_said_in_a_sentence(folder):
    with pytest.raises(CannotAnswerError, match=r"I cannot read projects\.json\."):
        last(projects.answer(Order("list")))
    with pytest.raises(CannotAnswerError):
        read_order("not json")
    assert places.projects_folder() == folder


def test_what_was_left_open_is_answered_with_the_next_words(folder, monkeypatch):
    asked = last(ideas.answer(Order("save an idea")))
    assert (asked["reply"], asked["expects"]) == ("What is the idea?", {"for_seconds": 60})
    assert last(ideas.answer(Order("what if doors could talk", answering=True)))["reply"].startswith(
        "Saved in the idea box"
    )
    last(memory.answer(Order("what about", answering=True)))
    last(memory.answer(Order("remember the blue box is mine")))
    last(memory.answer(Order("remember the red box is yours")))
    context = (
        "Owner: forget the box\nVoice: "
        + last(memory.answer(Order("forget the thing about the box")))["reply"]
    )
    assert (
        "blue"
        in last(memory.answer(Order("the blue one", context=context, answering=True)))["confirm"]["text"]
    )
    monkeypatch.setattr(night_shift, "server_state", lambda: {"queues": {"ok": True, "value": QUEUES}})
    context = "Owner: stop the queue\nVoice: " + last(night_shift.answer(Order("stop the queue")))["reply"]
    asked = last(night_shift.answer(Order("in box one", context=context, answering=True)))
    assert asked["confirm"]["id"] == "stop:inbox1"


def test_a_failure_that_is_dealt_with_is_not_reported():
    """The recorder says which runs still need a look; one without that field is reported, as before."""
    now = datetime(2026, 12, 29, 7, 0, tzinfo=UTC)
    run = {"name": "q", "state": "failed", "started_at": "2026-12-29T05:00:00Z"}
    runs = [
        {**run, "title": "old test", "needs_a_look": False},
        {**run, "title": "real fault", "needs_a_look": True},
        {**run, "title": "unknown"},
    ]
    assert [found["title"] for found in server._failed(runs, now)] == ["real fault", "unknown"]
