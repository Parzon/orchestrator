"""What a turn is, and where turns are kept: one JSON file each, written before anything is acted on.

A turn is one thing the owner said and everything that came of it. Work that goes on in the background is a turn of its
own (`kind` "work"), so that its result has a text, sounds and questions like any other.

TurnBox is the only writer. Changes that must survive a power cut are `durable`: they are on disk before `change`
returns. The rest (one more word of an answer) only changes what is in memory.
"""

import json
import logging
import re
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, fields, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from orchestrator.files import write_atomically

TURN_ID = re.compile(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{8}")
LIVE = ("hearing", "thinking", "working")
STATES = (*LIVE, "confirm", "done", "failed", "stopped")
KINDS = ("turn", "work")
DAYS_IN_MEMORY = 14
MOST_IN_MEMORY = 2000
KEYS_HOURS = 24

log = logging.getLogger(__name__)


class OtherContentError(ValueError):
    """The same key came with other content. str() says so."""


class UnknownTurnError(Exception):
    """There is no turn with this id."""


@dataclass(frozen=True)
class Step:
    """What one agent does in a turn, for the screen. `state`: waiting, working, confirm, done, failed, stopped."""

    agent: str
    name: str
    activity: str = ""
    state: str = "waiting"


@dataclass(frozen=True)
class Sound:
    """One spoken sentence. `kind`: "answer", "progress" (said while waiting) or "question"."""

    n: int
    seconds: float
    text: str
    kind: str = "answer"


@dataclass(frozen=True)
class Job:
    """One request to one agent, and how it ended. `reply` and `show` are kept so that a restart loses no result.
    `answering`: the request is the owner's answer to this agent; `expects_seconds`: how long the next words are."""

    agent: str
    request: str
    state: str = "waiting"
    reply: str = ""
    show: str = ""
    answering: bool = False
    expects_seconds: float = 0


@dataclass(frozen=True)
class Question:
    """An action that waits for the owner's yes. `id` is made here and used once; `action` is the agent's own name for
    it and never leaves the server. `key` is what the agent knows the request by. `sound` is the number of the sound that asks, `heard_at` and `heard_on` when and on
    which device it was played to its end. `unclear` counts answers that were neither yes nor no; `spoken` is a shorter
    form that is said instead of `text`.
    """

    id: str
    job: int
    agent: str
    action: str
    request: str
    said: str
    context: str
    key: str
    text: str
    tap: bool
    asked_at: str
    sound: int | None = None
    heard_at: str | None = None
    heard_on: str = ""
    unclear: int = 0
    spoken: str = ""


@dataclass(frozen=True)
class Turn:
    """One turn. `key` is the client's own name for it and `content` the hash of what came with it, so that a
    request that arrives twice is one turn. `answered` are the
    questions that were taken out, with the yes or no. `doing` is an action the owner agreed to and that has begun: it is never begun a second time.

    `heard` is what was understood, and `written` what speech recognition wrote when that was something else.
    `news` is the number of the result for /api/news; `offered_at` is when it was first given to a device,
    `claimed_by` the device that is about to play it, `played_at`
    when one began to, and `played_to` the last sound that was begun. `lost` says what a crash did to work that had
    begun: "lost", or "unknown" when an action may have been done. `rest` is what was not spoken because the answer was long. `marks` are the milliseconds from the
    start of the turn to each stage.
    """

    id: str
    session: str
    at: str
    state: str
    kind: str = "turn"
    version: int = 1
    changed_at: str = ""
    key: str = ""
    content: str = ""
    speak: bool = False
    heard: str = ""
    written: str = ""
    jobs: tuple[Job, ...] = ()
    steps: tuple[Step, ...] = ()
    text: str = ""
    show: str = ""
    sounds: tuple[Sound, ...] = ()
    sounds_complete: bool = False
    questions: tuple[Question, ...] = ()
    doing: Question | None = None
    answered: tuple[tuple[str, bool], ...] = ()
    problem: str | None = None
    attempts: int = 0
    news: int | None = None
    played_at: str | None = None
    played_to: int | None = None
    offered_at: str | None = None
    claimed_by: str = ""
    claimed_at: str | None = None
    lost: str = ""
    rest: str = ""
    marks: tuple[tuple[str, int], ...] = ()

    @property
    def is_live(self) -> bool:
        """Whether something is still being done for this turn."""
        return self.state in LIVE


def as_news(turn: Turn, number: int) -> Turn:
    """`turn` with something new to be heard. That an earlier part was played, such as the question before a yes, does
    not count for it."""
    return replace(turn, news=number, offered_at=None, played_at=None, claimed_by="", claimed_at=None)


def iso_time(moment: datetime) -> str:
    """UTC with milliseconds: "2026-12-29T06:01:02.345Z"."""
    return moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def read_time(text: str) -> datetime:
    """The opposite of `iso_time`. Raises ValueError."""
    return datetime.fromisoformat(text)


def turn_from_json(data: Any) -> Turn:
    """The opposite of `asdict`. A field that is missing has its default and one that is not known is left out, so that
    turns survive a change of the program. Raises TypeError, KeyError or ValueError when `data` is not a turn.
    """
    if not isinstance(data, dict):
        raise TypeError("not an object")
    many: dict[str, type] = {"jobs": Job, "steps": Step, "sounds": Sound, "questions": Question}
    values: dict[str, Any] = {
        name: tuple(_known(kind, each) for each in data.get(name, ())) for name, kind in many.items()
    }
    values["doing"] = _known(Question, data["doing"]) if data.get("doing") else None
    values["answered"] = tuple((str(question), bool(yes)) for question, yes in data.get("answered", ()))
    values["marks"] = tuple((str(name), int(number)) for name, number in data.get("marks", ()))
    turn: Turn = _known(Turn, {**data, **values})
    if turn.state not in STATES or turn.kind not in KINDS or not TURN_ID.fullmatch(turn.id):
        raise ValueError("not a turn")
    read_time(turn.at)
    return turn


def _known(kind: type, data: dict[str, Any]) -> Any:
    names = {each.name for each in fields(kind)}
    return kind(**{name: value for name, value in data.items() if name in names})


class TurnBox:
    """All turns: the last DAYS_IN_MEMORY days in memory, everything on disk. May be used by several threads at once.

    Files are in one folder a day: FOLDER/20261229/20261229-060102-1a2b3c4d.json.
    """

    def __init__(self, folder: Path, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._folder = folder
        self.clock = clock
        self._turns: dict[str, Turn] = {}
        self._changed = threading.Condition(threading.RLock())
        self._last_news = 0
        self._load()

    def now(self) -> str:
        """The present as text."""
        return iso_time(self.clock())

    def new_id(self) -> str:
        """The id for a turn that begins now."""
        return f"{self.clock().astimezone(UTC):%Y%m%d-%H%M%S}-{secrets.token_hex(4)}"

    def with_key(self, key: str, content: str) -> Turn | None:
        """The turn that a client has begun with this key, or None. "" is no key. Raises OtherContentError when the key
        came with something else."""
        with self._changed:
            found = next((t for t in self._turns.values() if key and t.key == key), None)
        if found is not None and found.content != content:
            raise OtherContentError("this key was used for something else")
        return found

    def start_once(
        self, session: str, state: str, key: str, content: str, **values: Any
    ) -> tuple[Turn, bool]:
        """The turn with this key, and whether it is new. Key and turn are written in one step."""
        with self._changed:
            known = self.with_key(key, content)
            if known is not None:
                return known, False
            return self.start(session, state, key=key, content=content, **values), True

    def start(self, session: str, state: str, turn_id: str = "", **values: Any) -> Turn:
        """A new turn, on disk when this returns."""
        turn_id = turn_id or self.new_id()
        at = self.now()
        turn = Turn(id=turn_id, session=session, at=at, changed_at=at, state=state, **values)
        with self._changed:
            self._write(turn)
            self._turns[turn_id] = turn
            self._forget_old()
            self._changed.notify_all()
        return turn

    def get(self, turn_id: str) -> Turn:
        """Raises UnknownTurnError for an id that is not known, not an id at all, or whose file is damaged."""
        turn = self._turns.get(turn_id)
        if turn is None and TURN_ID.fullmatch(turn_id):
            turn = _read(self._path(turn_id))
        if turn is None:
            raise UnknownTurnError("there is no turn with this id")
        return turn

    def recent(self) -> list[Turn]:
        """The turns in memory, oldest first."""
        with self._changed:
            return sorted(self._turns.values(), key=lambda turn: (turn.at, turn.id))

    def change(self, turn_id: str, how: Callable[[Turn], Turn], durable: bool = True) -> Turn:
        """Replace a turn by `how` of it, as one step. Errors of `how` pass through and leave everything as it was.

        `durable`: on disk when this returns. A change that is not is written with the next one that is.
        """
        with self._changed:
            before = self.get(turn_id)
            after = how(before)
            if after == before:
                return before
            after = replace(after, version=before.version + 1, changed_at=self.now())
            if durable:
                self._write(after)
            self._turns[turn_id] = after
            self._changed.notify_all()
            return after

    def wait(self, turn_id: str, version: int, seconds: float) -> Turn:
        """The turn as soon as its version is above `version`, or as it is after `seconds`."""
        end = time.monotonic() + seconds
        with self._changed:
            while (turn := self.get(turn_id)).version <= version:
                left = end - time.monotonic()
                if left <= 0:
                    break
                self._changed.wait(left)
            return turn

    def wait_for_change(self, seconds: float) -> None:
        """Return at the next change of any turn, or after `seconds`."""
        with self._changed:
            self._changed.wait(seconds)

    def next_news_number(self) -> int:
        """A number above all earlier ones, also after a restart: the time in milliseconds."""
        with self._changed:
            self._last_news = max(self._last_news + 1, int(self.clock().timestamp() * 1000))
            return self._last_news

    def _path(self, turn_id: str) -> Path:
        return self._folder / turn_id[:8] / f"{turn_id}.json"

    def _write(self, turn: Turn) -> None:
        path = self._path(turn.id)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        write_atomically(path, json.dumps(asdict(turn), ensure_ascii=True, indent=1).encode("ascii"))

    def _load(self) -> None:
        oldest = f"{self.clock().astimezone(UTC) - timedelta(days=DAYS_IN_MEMORY):%Y%m%d}"
        days = self._folder.iterdir() if self._folder.is_dir() else []
        for day in sorted(day for day in days if day.name >= oldest and re.fullmatch(r"\d{8}", day.name)):
            for path in sorted(day.glob("*.json")):
                turn = _read(path)
                if turn is not None:
                    self._turns[turn.id] = turn
                    self._last_news = max(self._last_news, turn.news or 0)

    def _forget_old(self) -> None:
        """Keep memory small. What is still going on or not yet heard stays, and so does the last day: a client may
        repeat a request that long."""
        spare = len(self._turns) - MOST_IN_MEMORY
        yesterday = iso_time(self.clock() - timedelta(hours=KEYS_HOURS))
        for turn in self.recent()[: max(spare, 0)]:
            if (
                turn.at < yesterday
                and not turn.is_live
                and turn.state != "confirm"
                and (turn.news is None or turn.played_at)
            ):
                del self._turns[turn.id]


def _read(path: Path) -> Turn | None:
    try:
        turn = turn_from_json(json.loads(path.read_bytes()))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError) as error:
        log.warning("%s is not a turn: %s", path.name, type(error).__name__)
        return None
    return turn if turn.id == path.stem else None
