"""The agent "projects": what a build project is, how far it is, what it costs, and what could come next."""

import difflib
import re
import sys
from collections.abc import Iterator
from typing import Any

from orchestrator.house.places import projects_folder, read_json
from orchestrator.house.speaking import Event, Order, counted, listed, reply, serve
from orchestrator.phrases import normal

NUMBERS = [
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
    "twenty",
]  # noqa: SIM905  reads better
STATUS_WORDS = {
    "running": ("running", "done", "finished", "use"),
    "started": ("started", "progress", "begun"),
    "not-started": ("not started", "open", "waiting"),
    "dropped": ("dropped", "drop", "turned down"),
}
STATUS_SPOKEN = {
    "running": "is running and in daily use",
    "started": "is started, real code exists",
    "not-started": "is not started",
    "dropped": "was dropped",
}
VERDICTS = {
    "build": "The verdict is: build it.",
    "small-version": "The verdict is: build the small version.",
    "simulate-only": "The verdict is: only simulate it.",
    "later": "The verdict is: later.",
    "dropped": "",
}
MOST_NAMED = 8


def answer(order: Order) -> Iterator[Event]:
    """One project, or a list of them."""
    yield {"activity": "Looking at the projects"}
    projects = [
        project for project in read_json(projects_folder() / "projects.json") if isinstance(project, dict)
    ]
    yield reply(*spoken(order.request, projects))


def spoken(request: str, projects: list[dict[str, Any]]) -> tuple[str, str]:
    """The answer and what the screen shows."""
    words = normal(request)
    asked = find_projects(words, projects)
    if asked:
        return " ".join(one(project, words) for project in asked[:2]), "\n\n".join(card(p) for p in asked[:4])
    if (
        re.search(r"\b(next|build|begin|start|buy|buying|purchase|hardware|free)\b", words)
        and "started" not in words
    ):
        return what_next(projects)
    if re.search(r"\b(cheap|cheapest|cost|costs)\b", words):
        cheap = [p for p in projects if p["status"] == "not-started" and not p["cost_usd_full"]]
        return f"These cost nothing at all: {_names(cheap)}.", overview(cheap)
    for status, signs in STATUS_WORDS.items():
        if any(sign in words for sign in signs):
            found = [project for project in projects if project["status"] == status]
            return (f"{_names(found)}." if found else "None at the moment."), overview(found)
    counts = [f"{sum(p['status'] == s for p in projects)} {s.replace('-', ' ')}" for s in STATUS_SPOKEN]
    return f"{counted(len(projects), 'project')}: {listed(counts)}.", overview(projects)


def find_projects(words: str, projects: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The projects that are named in `words`, by title, by number, or nearly."""
    found = [project for project in projects if _bare(project) in words]
    if found:
        return found
    number = re.search(rf"\b(?:project|number|no) (\d+|{'|'.join(NUMBERS)})\b", words)
    if number:
        value = int(number.group(1)) if number.group(1).isdigit() else NUMBERS.index(number.group(1)) + 1
        return [project for project in projects if project["id"] == value]
    spoken_words = words.split()
    parts = [(len(set(_bare(p).split()) & set(spoken_words)) / len(_bare(p).split()), p) for p in projects]
    share, project = max(parts, key=lambda pair: pair[0], default=(0.0, {}))
    if share >= 0.6 and len(_bare(project).split()) > 1:
        return [project]
    near: list[tuple[float, dict[str, Any]]] = []
    for project in projects:
        size = len(_bare(project).split())
        windows = [" ".join(spoken_words[at : at + size]) for at in range(len(spoken_words) - size + 1)]
        likeness = max(
            (difflib.SequenceMatcher(None, _bare(project), w).ratio() for w in windows), default=0.0
        )
        if likeness >= 0.72:
            near.append((likeness, project))
    return [project for _, project in sorted(near, key=lambda pair: pair[0], reverse=True)[:1]]


def _bare(project: dict[str, Any]) -> str:
    return normal(str(project["title"])).removeprefix("the ")


def one(project: dict[str, Any], words: str) -> str:
    """Two sentences about one project: the cost when that was asked, else how far it is and what it is."""
    title = project["title"]
    if re.search(r"\b(cost|costs|money|price|expensive|much)\b", words):
        most = (
            f", and up to {project['cost_usd_full']} dollars with everything"
            if project["cost_usd_full"]
            else ""
        )
        return f"{title} costs {project['cost_usd_to_start'] or 'nothing'} to start{most}."
    state = f"{title} {STATUS_SPOKEN.get(project['status'], 'has no status')}."
    if re.search(r"\b(far|status|progress|how is|come)\b", words):
        return f"{state} {VERDICTS.get(project['verdict'], '')}".strip()
    if project["status"] == "dropped":
        return f"{state} {project['pitch']}"
    if re.search(r"\b(need|needs)\b", words) and project["checks_before_acting"]:
        return f"{state} Before anything else: {project['checks_before_acting'][0].rstrip('.')}."
    return f"{str(project['pitch']).rstrip('.')}. It {STATUS_SPOKEN.get(project['status'], 'has no status')}."


def what_next(projects: list[dict[str, Any]]) -> tuple[str, str]:
    """What can begin today without buying anything, the most useful first."""
    free = [
        p
        for p in projects
        if p["status"] == "not-started"
        and not p["phase1_needs_purchase"]
        and p["verdict"] in ("build", "small-version")
    ]
    free.sort(key=lambda p: (p["verdict"] != "build", -p["daily_use"], -p["cool"], p["id"]))
    if not free:
        return "Everything that needs no purchase is started already.", ""
    first = free[0]
    others = f" Then {_names(free[1:4])}." if len(free) > 1 else ""
    return f"{first['title']}: {str(first['pitch']).rstrip('.')}.{others}", overview(free)


def _names(projects: list[dict[str, Any]]) -> str:
    names = [project["title"] for project in projects[:MOST_NAMED]]
    return listed(names) + (f", and {len(projects) - MOST_NAMED} more" if len(projects) > MOST_NAMED else "")


def card(project: dict[str, Any]) -> str:
    """One project in Markdown."""
    return (
        f"**{project['id']}. {project['title']}** ({project['status']}, {project['verdict']})\n\n{project['pitch']}\n\n"
        f"Start ${project['cost_usd_to_start']}, all extras ${project['cost_usd_full']}. `{project['file']}`"
    )


def overview(projects: list[dict[str, Any]]) -> str:
    """A list in Markdown."""
    return "\n".join(f"- **{p['title']}** ({p['status']}): {p['pitch']}" for p in projects)


if __name__ == "__main__":
    sys.exit(serve(answer))
