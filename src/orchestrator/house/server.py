"""The agent "server": what runs, what failed, the graphics card, memory and disk. It only looks."""

import json
import re
import sys
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

from orchestrator.house.places import run_program, server_state
from orchestrator.house.speaking import CannotAnswerError, Event, Order, ago, counted, listed, reply, serve
from orchestrator.phrases import normal

RECENT_HOURS = 24
NAMED = 3

GPU_WORDS = ("gpu", "graphics", "card", "hot", "temperature", "heat", "warm", "fan")
DISK_WORDS = ("disk", "space", "storage", "full")
MEMORY_WORDS = ("memory", "ram")
FAILED_WORDS = (
    "fail",
    "failed",
    "wrong",
    "broken",
    "error",
    "errors",
    "problem",
    "problems",
    "crash",
    "crashed",
)
RUNS_WORDS = ("running", "runs", "services", "service")
MODEL_WORDS = ("model", "glimmer", "llm")
BACKUP_WORDS = ("backup", "copy", "copied")
SINCE_WORDS = ("since", "uptime", "long")


def answer(order: Order) -> Iterator[Event]:
    """One or two sentences about what was asked, and a table for the screen."""
    yield {"activity": "Looking at the server"}
    state = server_state()
    runs = recorded_runs()
    now = datetime.now(UTC)
    yield reply(spoken(order.request, state, runs, now), shown(state, runs, now))


def recorded_runs() -> list[dict[str, Any]]:
    """What the flight recorder knows, or nothing: the rest of the answer does not need it."""
    try:
        return list(json.loads(run_program(["recorder", "last", "--most", "200", "--json"]))["runs"])
    except (CannotAnswerError, ValueError, KeyError):
        return []


def spoken(request: str, state: dict[str, Any], runs: list[dict[str, Any]], now: datetime) -> str:
    """The answer to `request`. Several things asked are answered one after the other; nothing special asked means
    whether all is well."""
    words = set(normal(request).split())
    parts: list[tuple[tuple[str, ...], Callable[[], str]]] = [
        (BACKUP_WORDS, lambda: backup(runs, state, now)),
        (FAILED_WORDS, lambda: failures(runs, now)),
        (MODEL_WORDS, lambda: model(state)),
        (GPU_WORDS, lambda: graphics_card(state)),
        (DISK_WORDS, lambda: disk(state)),
        (MEMORY_WORDS, lambda: memory(state, words)),
        (RUNS_WORDS, lambda: running(state, runs)),
        (SINCE_WORDS, lambda: uptime(state)),
    ]
    said = [make() for keys, make in parts if words & set(keys)]
    if MEMORY_WORDS[0] in words and words & {"card", "gpu", "graphics"}:
        said = [memory(state, words)]
    return " ".join(said[:3]) if said else overview(state, runs, now)


def _value(state: dict[str, Any], name: str) -> Any:
    """A part of the cockpit's state, or None when its source has failed: an old number is worse than none."""
    part = state.get(name) or {}
    return part.get("value") if part.get("ok") else None


def overview(state: dict[str, Any], runs: list[dict[str, Any]], now: datetime) -> str:
    """Whether all is well, the worst first."""
    alerts = [alert["text"].rstrip(".").replace("°C", "degrees") for alert in _value(state, "alerts") or []]
    failed = _failed(runs, now)
    first = f"Everything runs, but look at this: {listed(alerts[:2])}." if alerts else "Everything is fine."
    if not failed:
        return first if alerts else "Everything is fine, and nothing failed since yesterday."
    names = f"{counted(len(failed), 'job')} did not end well since yesterday"
    return f"{first if alerts else 'The server runs.'} {names}."


def failures(runs: list[dict[str, Any]], now: datetime) -> str:
    """What failed or was cut off in the last day, and is not running again."""
    failed = _failed(runs, now)
    if not failed:
        return "Nothing failed in the last day."
    names = listed([_title(run) for run in failed[:NAMED]])
    more = f" and {len(failed) - NAMED} more" if len(failed) > NAMED else ""
    return f"{counted(len(failed), 'job')} did not end well in the last day: {names}{more}."


def _failed(runs: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for run in sorted(runs, key=lambda run: run["started_at"]):
        latest[f"{run['name']} {run['title']}"] = run
    recent = now - timedelta(hours=RECENT_HOURS)
    return [
        run
        for run in latest.values()
        if run["state"] in ("failed", "interrupted")
        and run.get("needs_a_look", True)
        and datetime.fromisoformat(run["started_at"]) >= recent
    ]


def _title(run: dict[str, Any]) -> str:
    """The first words of a title, without the number of a task."""
    return re.sub(r"^[A-Z]+\d+ ", "", str(run["title"]).split(":")[0]).strip()


def graphics_card(state: dict[str, Any]) -> str:
    """Temperature, load and memory of the graphics card."""
    gpu = _value(state, "gpu")
    if gpu is None:
        return "The graphics card does not answer."
    warm = "which is warm" if gpu["temperature_c"] >= 84 else "which is normal"
    return (
        f"The graphics card is at {gpu['temperature_c']} degrees, {warm}, "
        f"and {gpu['utilization_percent']} percent busy."
    )


def memory(state: dict[str, Any], words: set[str]) -> str:
    """Free memory, of the graphics card when that was asked."""
    gpu, host = _value(state, "gpu"), _value(state, "host")
    if words & {"card", "gpu", "graphics"} and gpu:
        free = (gpu["memory_total_mib"] - gpu["memory_used_mib"]) / 1024
        return f"The graphics card has {free:.0f} of {gpu['memory_total_mib'] / 1024:.0f} gigabytes free."
    if host is None:
        return "I cannot see the memory at the moment."
    free = (host["memory_total_mib"] - host["memory_used_mib"]) / 1024
    return f"{free:.0f} of {host['memory_total_mib'] / 1024:.0f} gigabytes of memory are free."


def disk(state: dict[str, Any]) -> str:
    """Free space on the main disk."""
    host = _value(state, "host")
    if host is None:
        return "I cannot see the disk at the moment."
    share = 100 * (1 - host["disk_free_gib"] / host["disk_total_gib"])
    return f"The disk is {share:.0f} percent full, with {host['disk_free_gib']:.0f} gigabytes free."


def model(state: dict[str, Any]) -> str:
    """Whether the language model is there and how busy it is."""
    found = _value(state, "model")
    if found is None:
        return "The language model does not answer."
    waiting = f", and {counted(found['waiting'], 'request')} in the line" if found.get("waiting") else ""
    return f"The language model is up, with {found['slots_busy']} of {found['slots_total']} places taken{waiting}."


def running(state: dict[str, Any], runs: list[dict[str, Any]]) -> str:
    """The services that are on and the coding tasks in progress."""
    services = [service["title"] for service in _value(state, "services") or [] if service["state"] == "on"]
    tasks = [run for run in runs if run["state"] == "running" and run["kind"] != "service"]
    working = f" {counted(len(tasks), 'job')} in progress." if tasks else ""
    return f"{counted(len(services), 'service')} are on: {listed(services)}.{working}".capitalize()


def backup(runs: list[dict[str, Any]], state: dict[str, Any], now: datetime) -> str:
    """When the last backup ended, and how."""
    found = [
        run
        for run in runs
        if "backup" in f"{run['name']} {run['title']}".lower() and run["state"] != "running"
    ]
    if found:
        last = max(found, key=lambda run: run["started_at"])
        when = ago(datetime.fromisoformat(last["started_at"]), now)
        return f"The last backup {'went well' if last['state'] == 'ok' else 'failed'}, {when} ago."
    service = next((s for s in _value(state, "services") or [] if s["id"] == "backup"), None)
    if service and service.get("since"):
        when = ago(datetime.fromisoformat(service["since"]), now)
        return f"The backup last ran {when} ago. I have no record of how it ended."
    return "I have no record of a backup."


def uptime(state: dict[str, Any]) -> str:
    """How long the machine has been on."""
    host = _value(state, "host")
    if host is None:
        return "I cannot see that at the moment."
    now = datetime.now(UTC)
    return f"The machine has been on for {ago(now - timedelta(seconds=host['uptime_seconds']), now)}."


def shown(state: dict[str, Any], runs: list[dict[str, Any]], now: datetime) -> str:
    """The same in Markdown, whole."""
    lines = [
        f"- {graphics_card(state)}",
        f"- {memory(state, {'gpu'})}",
        f"- {memory(state, set())}",
        f"- {disk(state)}",
    ]
    lines += [f"- {model(state)}", f"- {backup(runs, state, now)}", f"- {uptime(state)}"]
    failed = _failed(runs, now)
    if failed:
        lines += ["", "**Did not end well since yesterday**"]
        lines += [f"- {_title(run)}: {run['summary'] or run['state']}" for run in failed[:20]]
    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(serve(answer))
