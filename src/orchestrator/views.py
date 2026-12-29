"""What the outside may see of a turn, as values for JSON. See docs/http.md."""

from typing import Any

from orchestrator.registry import Agent
from orchestrator.turns import Turn


def turn_view(turn: Turn) -> dict[str, Any]:
    """A turn as the contract describes it. The agent's own name of an action never leaves the server."""
    question = turn.questions[0] if turn.state == "confirm" and turn.questions else None
    return {
        "id": turn.id,
        "session": turn.session,
        "key": turn.key,
        "kind": turn.kind,
        "at": turn.at,
        "version": turn.version,
        "state": turn.state,
        "heard": turn.heard,
        "written": turn.written,
        "steps": [
            {"agent": s.agent, "name": s.name, "activity": s.activity, "state": s.state} for s in turn.steps
        ],
        "text": turn.text,
        "show": turn.show,
        "sounds": [{"n": s.n, "seconds": s.seconds, "text": s.text, "kind": s.kind} for s in turn.sounds],
        "sounds_complete": turn.sounds_complete,
        "confirm": None
        if question is None
        else {"id": question.id, "text": question.text, "tap": question.tap},
        "expects": max((job.expects_seconds for job in turn.jobs), default=0) or None,
        "problem": turn.problem,
        "lost": turn.lost,
        "more": bool(turn.rest),
        "news": turn.news,
        "marks": dict(turn.marks),
    }


def job_view(turn: Turn) -> dict[str, Any]:
    """Work in the background, with the states of a job: queued, running, waiting (for the owner), done, failed,
    stopped, lost (cut off by a crash) and unknown (an action that may have been done)."""
    states = {"confirm": "waiting", "done": "done", "failed": "failed", "stopped": "stopped"}
    state = turn.lost or states.get(turn.state, "running")
    if state == "running" and turn.steps and all(step.state == "waiting" for step in turn.steps):
        state = "queued"
    return {**turn_view(turn), "state": state, "turn": turn.id}


def news_view(turn: Turn) -> dict[str, Any]:
    """A result that nobody has heard yet: the turn, under its number."""
    names = list(dict.fromkeys(step.name for step in turn.steps if step.agent != "voice"))
    return {
        "n": turn.news,
        "turn": turn.id,
        "agents": names,
        "claimed_by": turn.claimed_by,
        **turn_view(turn),
    }


def agent_view(agent: Agent) -> dict[str, Any]:
    """What the owner may want to know about an agent. Not its command."""
    return {
        "id": agent.id,
        "name": agent.name,
        "good_for": agent.good_for,
        "examples": list(agent.examples),
        "slow": agent.slow,
    }
