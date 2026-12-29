"""The agent "day": today's briefing, one item of it, and what is waiting for the owner."""

import re
import sys
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from orchestrator.house.places import briefings_folder, projects_folder, read_json
from orchestrator.house.speaking import Event, Order, counted, reply, serve
from orchestrator.phrases import normal

SPOKEN_ITEMS = 3
SPOKEN_TASKS = 3
ORDINALS = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth")
NUMBERS = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")
WAITING_WORDS = {"waiting", "pending", "todo", "do", "decide", "sign", "need", "needs"}
MORNING_WORDS = {"morning", "day", "today", "agenda"}
NEWS_WORDS = {
    "briefing",
    "news",
    "headline",
    "headlines",
    "paper",
    "papers",
    "article",
    "articles",
    "item",
    "items",
}


def answer(order: Order) -> Iterator[Event]:
    """The briefing, an item of it, the to-do list, or both for "good morning"."""
    words = set(normal(order.request).split())
    wants_tasks = bool(words & WAITING_WORDS)
    wants_news = bool(words & NEWS_WORDS)
    if not wants_tasks and not wants_news:
        wants_tasks = wants_news = True
    parts: list[tuple[str, str]] = []
    if wants_news:
        yield {"activity": "Opening today's briefing"}
        day, items = latest_briefing(briefings_folder())
        number = item_number(order.request)
        parts.append(
            one_item(items, number)
            if number is not None
            else headlines(day, items, datetime.now(UTC).astimezone().date())
        )
    if wants_tasks:
        yield {"activity": "Reading your list"}
        parts.append(waiting(projects_folder() / "YOUR-TODO.md"))
    yield reply(" ".join(text for text, _ in parts), "\n\n".join(show for _, show in parts if show))


def latest_briefing(folder: Path) -> tuple[date | None, list[dict[str, Any]]]:
    """The newest day that has a briefing, and its items; (None, []) when there is none."""
    days = sorted(
        (path for path in folder.glob("????-??-??") if (path / "meta.json").is_file()), reverse=True
    )
    if not days:
        return None, []
    items = read_json(days[0] / "meta.json").get("items", [])
    return date.fromisoformat(days[0].name), [
        item for item in items if isinstance(item, dict) and item.get("title")
    ]


def item_number(request: str) -> int | None:
    """Which item is meant, from 0: "the second one", "item 4", "number three", "the last one" (-1)."""
    words = normal(request)
    if re.search(r"\blast (one|item|paper|article)\b", words):
        return -1
    found = re.search(rf"\b({'|'.join(ORDINALS)})\b", words)
    if found and not re.search(rf"\bfirst (\d+|{'|'.join(NUMBERS)}) ", words):
        return ORDINALS.index(found.group(1))
    found = re.search(rf"\b(?:item|number|paper|article) (\d+|{'|'.join(NUMBERS)})\b", words)
    if found:
        word = found.group(1)
        return int(word) - 1 if word.isdigit() else NUMBERS.index(word)
    return None


def headlines(day: date | None, items: list[dict[str, Any]], today: date) -> tuple[str, str]:
    """The first few titles to be spoken, all of them for the screen."""
    if day is None:
        return "There is no briefing yet.", ""
    if not items:
        return "The briefing is empty today.", ""
    when = "today" if day == today else f"of {day:%A}, there is no newer one"
    titles = " ".join(
        f"{name}: {_title(item)}." for name, item in zip(("One", "Two", "Three"), items, strict=False)
    )
    show = "\n".join(
        f"{n}. [{item['title']}]({item.get('url', '')})" for n, item in enumerate(items, start=1)
    )
    return f"{counted(len(items), 'item')} in the briefing {when}. {titles}", f"**Briefing {day}**\n\n{show}"


def _title(item: dict[str, Any]) -> str:
    """The title as it is read aloud: without the label in front and the subtitle behind."""
    title = re.sub(r"^(Show|Ask|Launch) HN:\s*", "", str(item["title"]))
    return re.split(r"\s+[–—-]\s+|: ", title)[0].strip().rstrip(".") if len(title) > 60 else title.rstrip(".")


def one_item(items: list[dict[str, Any]], number: int) -> tuple[str, str]:
    """One item in detail. `number` counts from 0; -1 is the last."""
    if not -1 <= number < len(items) or not items:
        return f"The briefing has only {counted(len(items), 'item')}.", ""
    item = items[number]
    title, summary = _title(item), str(item.get("summary", ""))
    text = summary if summary.startswith(title) else f"{title}. {summary}".strip()
    show = f"**[{item['title']}]({item.get('url', '')})**\n\n{item.get('summary', '')}\n\n*Why:* {item.get('reason', '')}"
    return text, show


def waiting(path: Path) -> tuple[str, str]:
    """The open lines of the owner's list."""
    try:
        content = path.read_text(encoding="utf-8")
    except OSError:
        return "I cannot read your list.", ""
    tasks = [" ".join(line.split()) for line in re.findall(r"^- \[ \] (.+)$", content, re.MULTILINE)]
    tasks = [task for task in tasks if not task.startswith("Nothing yet")]
    if not tasks:
        return "Nothing is waiting for you.", ""
    short = [_short(task) for task in tasks]
    named = "; ".join(short[:SPOKEN_TASKS])
    show = "**Waiting for you**\n\n" + "\n".join(f"- {task}" for task in tasks)
    return (
        f"{counted(len(tasks), 'thing')} waiting for you. The first {len(short[:SPOKEN_TASKS])}: {named}.",
        show,
    )


def _short(task: str) -> str:
    """The bold beginning of a task, or its first sentence."""
    bold = re.match(r"\*\*(.+?)\*\*", task)
    return (bold.group(1) if bold else re.split(r"[.:]\s", task)[0]).strip(" .")


if __name__ == "__main__":
    sys.exit(serve(answer))
