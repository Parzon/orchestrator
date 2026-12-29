"""Measure how well the voice chooses: every request of requests.jsonl once, answers kept in a file, resumable.

    python3 evaluation/run.py run --half tune --name first      ask (only what results/first.jsonl does not have yet)
    python3 evaluation/run.py score --name first                count what is in results/first.jsonl

One request at a time: the model is shared with everything else on this server.
"""

import argparse
import json
import statistics
import time
from collections import Counter
from datetime import UTC, datetime
from functools import cache
from pathlib import Path

from orchestrator.decision import Decision, DecisionReader, Exchange, answer_schema, build_messages
from orchestrator.meaning import Meaning
from orchestrator.model import Model, ModelError, Timing
from orchestrator.phrases import PhraseBook
from orchestrator.quick import Quick, decide_quickly
from orchestrator.registry import Registry, read_registry
from orchestrator.similarity import SELF, Similarity, best

HERE = Path(__file__).parent
MODEL = Path.home() / "local-ai/models-cpu/embeddings/bge-small-en-v1.5"
NOW = "Tuesday 29 December 2026, 11:30"


@cache
def registry() -> Registry:
    text = (HERE / "planned_agents.toml").read_text() + (HERE.parent / "agents.toml").read_text()
    return read_registry(text, Path.home())


def quick(entry: dict) -> Quick:
    """What is decided without the model."""
    return decide_quickly(entry["said"], book(), similarity(), bool(entry["before"]))


@cache
def book() -> PhraseBook:
    return PhraseBook(registry().agents)


@cache
def similarity() -> Similarity:
    return Similarity(registry(), Meaning(MODEL))


def ask(model: Model, entry: dict) -> dict:
    history = [Exchange(said, reply) for said, reply in entry["before"]]
    candidates = best(quick(entry).ranked)
    agents = [agent for agent in registry().agents if agent.id in candidates]
    messages = build_messages(agents, "", history, entry["said"], NOW)
    reader, timing = DecisionReader(), Timing()
    started = time.monotonic()
    first_word = None
    for piece in model.stream(messages, answer_schema(agents), 3600, timing=timing):
        first_word = first_word or time.monotonic() - started
        reader.feed(piece)
    try:
        decision = reader.decision(agents, entry["said"])
    except ValueError as error:
        decision = Decision(say=f"UNUSABLE {error}")
    return {
        "n": entry["n"],
        "model": model.loaded(),
        "agents": [task.agent for task in decision.tasks],
        "requests": [task.request for task in decision.tasks],
        "say": decision.say,
        "own_seconds": round((timing.prompt_ms + timing.written_ms) / 1000, 2),
        "read_seconds": round(timing.prompt_ms / 1000, 2),
        "tokens": timing.written_tokens,
        "first_word_seconds": round(first_word or 0, 2),
        "all_seconds": round(time.monotonic() - started, 2),
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
    }


def verdict(entry: dict, result: dict) -> str:
    """right, question (asked back although it was clear), missing (an agent too few), extra, wrong, or refused."""
    chosen = sorted(set(result["agents"]))
    if chosen in entry["want"]:
        if not chosen and result["say"].rstrip().endswith("?") and entry["kind"] in ("cannot", "trick"):
            return "question"
        return "right"
    asks_back = not chosen and result["say"].rstrip().endswith("?")
    if asks_back:
        return "right" if entry["may_ask"] else "question"
    if not chosen:
        return "refused"
    best = max(entry["want"], key=lambda want: len(set(want) & set(chosen)))
    if set(chosen) < set(best):
        return "missing"
    return "extra" if set(chosen) > set(best) and best else "wrong"


def score(name: str, show: bool) -> None:
    entries = [json.loads(line) for line in (HERE / "requests.jsonl").open()]
    path = HERE / "results" / f"{name}.jsonl"
    results = {row["n"]: row for row in map(json.loads, path.open())} if path.exists() else {}
    for half in ("tune", "report"):
        rows = [entry for entry in entries if entry["half"] == half]
        print(f"\n{half}: {len(rows)} requests")
        none = PhraseBook(())
        ways: dict[str, list[tuple[dict, dict | None]]] = {
            "phrases alone": [(e, _quickly(decide_quickly(e["said"], book(), None, True))) for e in rows],
            "similarity alone": [
                (e, _quickly(decide_quickly(e["said"], none, similarity(), bool(e["before"])))) for e in rows
            ],
            "closest example, always": [(e, _closest(quick(e))) for e in rows],
            "phrases, similarity": [(e, _quickly(quick(e))) for e in rows],
            "model alone": [(e, results.get(e["n"])) for e in rows],
            "all three": [(e, _quickly(quick(e)) or results.get(e["n"])) for e in rows],
        }
        for way, pairs in ways.items():
            decided = [(entry, result) for entry, result in pairs if result is not None]
            counts = Counter(verdict(entry, result) for entry, result in decided)
            print(f"  {way:24} decides {len(decided):3}, right {counts['right']:3}, {dict(counts)}")
            if way == "all three" and (half == "tune" or show):
                for entry, result in decided:
                    word = verdict(entry, result)
                    if word != "right":
                        print(
                            f"    {word:8} {entry['n']:3} {entry['said']!r} -> {result['agents']} {result['say']!r}"
                        )
        own = [results[e["n"]] for e in rows if e["n"] in results]
        if own:
            for key in ("own_seconds", "tokens", "first_word_seconds"):
                numbers = sorted(row[key] for row in own)
                print(
                    f"  {key}: median {statistics.median(numbers)}, 9 of 10 below {numbers[int(len(numbers) * 0.9)]}"
                )


def _quickly(found: Quick) -> dict | None:
    return {"agents": [task.agent for task in found.tasks], "say": ""} if found.tasks else None


def _closest(found: Quick) -> dict:
    first = found.ranked[0].agent
    return {"agents": [] if first == SELF else [first], "say": ""}


def run(name: str, half: str, think: bool, url: str) -> None:
    out = HERE / "results" / f"{name}.jsonl"
    out.parent.mkdir(exist_ok=True)
    done = {json.loads(line)["n"] for line in out.open()} if out.exists() else set()
    model = Model(url, think=think)
    entries = [json.loads(line) for line in (HERE / "requests.jsonl").open()]
    left = [entry for entry in entries if entry["n"] not in done and entry["half"] == half]
    for entry in sorted(left, key=lambda entry: bool(quick(entry).tasks)):  # first those that need the model
        try:
            result = ask(model, entry)
        except ModelError as error:
            print(entry["n"], error, flush=True)
            time.sleep(60)
            continue
        with out.open("a") as handle:
            handle.write(json.dumps(result, ensure_ascii=False) + "\n")
        print(entry["n"], verdict(entry, result), result["all_seconds"], flush=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("what", choices=("run", "score"))
    parser.add_argument("--name", required=True)
    parser.add_argument("--half", choices=("tune", "report"), default="tune")
    parser.add_argument("--think", action="store_true", help="the normal chat call with little thinking")
    parser.add_argument("--show", action="store_true", help="show the mistakes of the reporting half as well")
    parser.add_argument("--url", default="http://127.0.0.1:9931")
    given = parser.parse_args()
    if given.what == "run":
        run(given.name, given.half, given.think, given.url)
    else:
        score(given.name, given.show)


if __name__ == "__main__":
    main()
