"""Running real programs that speak the agent protocol."""

import json
import os
import sys
import threading
import time

import pytest

from orchestrator.agents import AgentError, Order, Stop, StoppedError, run_agent
from orchestrator.registry import Agent


def program(tmp_path, code: str, seconds: float = 10) -> Agent:
    file = tmp_path / "agent.py"
    file.write_text(
        f"import json, os, sys, time\norder = json.loads(sys.stdin.read())\nsay = lambda **e: print(json.dumps(e), flush=True)\n{code}"
    )
    return Agent("a", "A", (sys.executable, str(file)), "x", timeout_seconds=seconds)


def run(agent, order=None, watch=lambda kind, text: None, stop=None):
    return run_agent(agent, order or Order("hello", "hello"), watch, stop or Stop(), os.environ)


def test_events_on_the_way_and_the_reply(tmp_path):
    code = 'say(activity="Reading  it")\nprint("noise")\nsay(text="Yes")\nsay(reply="Yes, " + order["request"], show="*x*")'
    seen = []
    outcome = run(program(tmp_path, code), watch=lambda kind, text: seen.append((kind, text)))
    assert (outcome.reply, outcome.show) == ("Yes, hello", "*x*")
    assert seen == [("activity", "Reading it"), ("text", "Yes")]


def test_the_order_is_whole_and_no_gpu_is_seen(tmp_path):
    code = 'say(reply=json.dumps({**order, "gpu": os.environ["CUDA_VISIBLE_DEVICES"]}))'
    outcome = run(program(tmp_path, code), Order("r", "s", "c", "act", "t-0"))
    expected = {
        "request": "r",
        "said": "s",
        "context": "c",
        "confirmed": "act",
        "turn": "t-0",
        "gpu": "",
        "answering": False,
    }
    assert json.loads(outcome.reply) == expected


@pytest.mark.parametrize(
    ("event", "tap"),
    [('"tap": False', False), ('"tap": True', True), ('"x": 1', True), ('"tap": "no"', True)],
)
def test_a_question_needs_a_tap_unless_the_agent_says_clearly_that_it_does_not(tmp_path, event, tap):
    outcome = run(program(tmp_path, f'say(confirm={{"id": "a", "text": "Really?", {event}}})'))
    assert (outcome.question, outcome.action, outcome.tap) == ("Really?", "a", tap)


def test_nothing_runs_on_after_a_question(tmp_path):
    late = tmp_path / "done"
    code = f'say(confirm={{"id": "a", "text": "Really?"}})\ntime.sleep(3)\nopen({str(late)!r}, "w")'
    run(program(tmp_path, code))
    time.sleep(3.3)
    assert not late.exists()


@pytest.mark.parametrize(
    ("code", "why"),
    [
        ('sys.exit("The notes are locked.")', "says: The notes are locked."),
        ("pass", "gave no answer"),
        ('say(confirm={"text": "Really?"})', "asked a question that cannot be read"),
        ("say(reply=5)", "gave no answer"),
    ],
)
def test_an_end_without_a_reply_is_an_error_with_the_reason(tmp_path, code, why):
    with pytest.raises(AgentError, match=why):
        run(program(tmp_path, code))


@pytest.mark.parametrize(
    ("expects", "seconds"),
    [
        ({"for_seconds": 90}, 90),
        ({"for_seconds": 1e9}, 600),
        ({"for_seconds": -1}, 0),
        ({}, 0),
        ("soon", 0),
        (None, 0),
    ],
)
def test_a_reply_may_expect_the_next_words(tmp_path, expects, seconds):
    assert run(program(tmp_path, f"say(reply='Ready?', expects={expects!r})")).expects_seconds == seconds


def test_a_program_that_is_not_there():
    with pytest.raises(AgentError, match="cannot be started"):
        run(Agent("a", "A", ("/nowhere/x",), "x"))


def test_too_slow(tmp_path):
    with pytest.raises(AgentError, match=r"did not answer within 0\.3 seconds"):
        run(program(tmp_path, "time.sleep(30)", seconds=0.3))


def test_stop_ends_the_program_and_what_it_started(tmp_path):
    child = tmp_path / "pid"
    code = f'import subprocess\np = subprocess.Popen(["sleep", "60"])\nopen({str(child)!r}, "w").write(str(p.pid))\nsay(activity="x")\ntime.sleep(60)'
    stop = Stop()
    threading.Timer(0.5, stop.set).start()
    with pytest.raises(StoppedError):
        run(program(tmp_path, code), stop=stop)
    time.sleep(0.1)
    pid = int(child.read_text())
    try:
        state = open(f"/proc/{pid}/stat").read().split()[2]
    except FileNotFoundError:
        state = "gone"
    assert state in ("gone", "Z")
