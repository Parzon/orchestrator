"""Questions that must be answered before something is done, and what counts as the owner's yes.

Rules, in code and not in a prompt:
- An action begins only through `Question.id`, which is made here, is used once, and is not known to the model.
- `tap`: only the button counts. A spoken yes is told so. Some words in the question force it, whatever the agent says.
- One to three words that are neither yes nor no are asked about once, and are a no the second time.
- A spoken yes counts only for the question of the last turn, and only when that question was played to its end on the
  same device before the owner began to speak. Of several questions only the first is asked; the next one follows its answer.
"""

import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

from orchestrator.agents import Order, Outcome
from orchestrator.phrases import core, normal
from orchestrator.turns import Question, Turn, iso_time, read_time

QUESTION_SECONDS = 600
SPOKEN_SECONDS = 60
SLACK_SECONDS = 0.3
"""How much earlier than the end of the question the owner may seem to begin: two clocks and a network."""

YES = frozenset(
    [
        "yes",
        "okay",
        "ok",
        "yeah",
        "yep",
        "yup",
        "yes yes",
        "yes do it",
        "do it",
        "yes do that",
        "do that",
        "go ahead",
        "yes go ahead",
        "sure",
        "yes sure",
        "of course",
        "haan",
        "haan ji",
        "ha",
        "haan karo",
        "kar do",
        "haan kar do",
        "theek hai",
        "yes you can",
        "yes thank you",
        "correct",
        "right",
    ]
)
NO = frozenset(
    [
        "no",
        "nope",
        "no no",
        "no no no",
        "dont",
        "do not",
        "dont do it",
        "no dont",
        "no dont do it",
        "do not do it",
        "no thanks",
        "no thank you",
        "leave it",
        "no leave it",
        "cancel",
        "cancel it",
        "cancel that",
        "never mind",
        "nevermind",
        "nahi",
        "nahin",
        "mat karo",
        "nahi mat karo",
        "stop",
        "wait no",
        "not now",
        "no not now",
        "rehne do",
    ]  # noqa: SIM905  reads better
)

SHORT_QUESTION = "Sorry, yes or no?"
MOST_UNCLEAR_WORDS = 3
_NEARLY_NO = re.compile(
    r"(?:no|nah|naah|nay|noh|non|noo|not|now|know|never|nope|dont|nahi|nahin|na|mat)(?: \w+)?"
)

_TAP_WORDS = re.compile(
    r"\b(un ?lock|open the (?:front |main |back )?(?:door|gate)|pay|buy|order|spend|transfer|send|post|publish|upload|"
    r"delete|remove|erase|wipe|forget|claude)\w*",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Speech:
    """When the owner began to speak, and to which device."""

    began: datetime
    device: str


def new_id() -> str:
    """An id that cannot be guessed."""
    return secrets.token_urlsafe(16)


def make_question(outcome: Outcome, job: int, agent: str, order: Order, now: datetime) -> Question:
    """The question an agent asked, with an id of its own."""
    return Question(
        id=new_id(),
        job=job,
        agent=agent,
        action=outcome.action,
        request=order.request,
        said=order.said,
        context=order.context,
        key=order.turn,
        text=outcome.question,
        tap=outcome.tap or bool(_TAP_WORDS.search(outcome.question)),
        asked_at=iso_time(now),
    )


def is_yes(said: str) -> bool:
    """Whether `said` is nothing but a yes. "yes and turn the light on" is not."""
    return not {core(said), normal(said)}.isdisjoint(YES)


def is_no(said: str) -> bool:
    """Whether `said` is nothing but a no."""
    return not {core(said), normal(said)}.isdisjoint(NO)


def is_nearly_no(said: str) -> bool:
    """Whether `said` may well have been a no: speech recognition writes "know" or "now". There is nothing like this for
    a yes."""
    return _NEARLY_NO.fullmatch(normal(said)) is not None


def is_unclear(said: str, question: Question, now: datetime, speech: Speech | None) -> bool:
    """Whether `said` is probably an answer that was not understood: one to three words, soon after the question, on the
    device that asked it."""
    if speech is not None and question.heard_on not in ("", speech.device):
        return False
    since = now - read_time(question.heard_at or question.asked_at)
    return 1 <= len(normal(said).split()) <= MOST_UNCLEAR_WORDS and since <= timedelta(seconds=SPOKEN_SECONDS)


def is_open(question: Question, now: datetime) -> bool:
    """A question can be answered for QUESTION_SECONDS."""
    return now - read_time(question.asked_at) <= timedelta(seconds=QUESTION_SECONDS)


def spoken_yes_counts(turn: Turn, now: datetime, speech: Speech | None) -> bool:
    """Whether a yes that is said now can be meant for the first question of `turn`, the only one asked so far.

    `speech` is None when the yes was typed. Then the question must be there to read, which it is.
    """
    if not turn.questions:
        return False
    question = turn.questions[0]
    if speech is None and not turn.speak:
        return now - read_time(question.asked_at) <= timedelta(seconds=SPOKEN_SECONDS)
    if question.heard_at is None:
        return False
    heard = read_time(question.heard_at)
    if speech is not None and speech.device != question.heard_on:
        return False
    began = speech.began if speech is not None else now
    return heard - timedelta(seconds=SLACK_SECONDS) <= began <= heard + timedelta(seconds=SPOKEN_SECONDS)
