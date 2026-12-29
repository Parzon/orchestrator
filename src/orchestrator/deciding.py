"""Decide who answers a request: fixed phrases, then similarity, and the language model only when these are unsure."""

import logging
from dataclasses import replace

from orchestrator.choosing import choose
from orchestrator.decision import Decision, Exchange, Task, build_messages
from orchestrator.ledger import Ledger
from orchestrator.registry import Agent
from orchestrator.run import OWN, VOICE, Run
from orchestrator.similarity import best, changes_the_subject, clear_winner
from orchestrator.tools import Manner, Tools
from orchestrator.turns import Turn, TurnBox

BUSY = "The model is busy. I will answer as soon as it is free."

log = logging.getLogger(__name__)


class Decider:
    """Chooses with what is known now: the registry, the talk so far and the facts. Every choice is logged."""

    def __init__(self, box: TurnBox, ledger: Ledger, tools: Tools, manner: Manner) -> None:
        self._box = box
        self._ledger = ledger
        self._tools = tools
        self._manner = manner

    def decide(self, run: Run, turn: Turn) -> Decision:
        """Who answers: a fixed phrase, then an agent that has just asked something, then similarity to the examples,
        and only when that is unsure the model.
        """
        house = self._tools.house()
        history = self._ledger.history(turn)
        ranked = house.similarity.rank(turn.heard) if house.similarity else []
        phrase = house.phrases.find(turn.heard)
        waiting = self._ledger.waiting_agent(turn) if not changes_the_subject(turn.heard) else None
        chosen = phrase or waiting or clear_winner(turn.heard, ranked, bool(history))
        if chosen is not None:
            how = "phrase" if phrase else "its own question" if waiting else "similarity"
            log.info("turn %s: %s by %s", turn.id, chosen, how)
            return Decision((Task(chosen, turn.heard),))
        close = best(ranked) if ranked else [agent.id for agent in house.registry.agents]
        agents = [agent for agent in house.registry.agents if agent.id in close]
        decision = self._ask_model(run, turn, agents, history)
        log.info(
            "turn %s: %s by the model", turn.id, ", ".join(t.agent for t in decision.tasks) or "own answer"
        )
        return decision

    def _ask_model(self, run: Run, turn: Turn, agents: list[Agent], history: list[Exchange]) -> Decision:
        now = f"{self._box.clock().astimezone(self._manner.zone):%A %d %B %Y, %H:%M}"
        messages = build_messages(agents, self._tools.facts(), history, turn.heard, now)
        run.step(VOICE, "Voice", "working", "Thinking about who can answer")

        def busy() -> None:
            run.late = True
            run.change(lambda turn: replace(turn, kind="work"))
            run.step(VOICE, "Voice", "working", "Waiting for the model, which is busy")
            run.speaker.line("The model is busy. I will answer as soon as it is free.", "progress")

        return choose(
            self._tools.stream,
            messages,
            agents,
            turn.heard,
            lambda piece: run.say(OWN, piece),
            busy,
            self._manner.patience_seconds,
            run.stop,
        )
