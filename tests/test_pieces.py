"""Small pure parts: sentences, the common answer, settings, the registry, spoken times."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from orchestrator.answer import Answer
from orchestrator.builtin import find_builtin, spoken_date, spoken_help, spoken_time
from orchestrator.guard import allowed_hosts, check_request
from orchestrator.registry import RegistryError, read_registry
from orchestrator.sentences import SentenceCutter, all_sentences, speakable
from orchestrator.settings import SettingsError, read_settings


@pytest.mark.parametrize(
    ("text", "sentences"),
    [
        ("One. Two! Three?", ["One.", "Two!", "Three?"]),
        ("It costs 3.5 dollars. Dr. Rao agrees.", ["It costs 3.5 dollars.", "Dr. Rao agrees."]),
        ("- a\n- b", ["- a", "- b"]),
        ("यह ठीक है। और यह?", ["यह ठीक है।", "और यह?"]),
        ("", []),
        ("x" * 900, ["x" * 400, "x" * 400, "x" * 100]),
        (
            "The very first sentence is long, so it begins early. Next, one.",
            ["The very first sentence is long,", "so it begins early.", "Next, one."],
        ),
    ],
)
def test_sentences(text, sentences):
    assert all_sentences(text) == sentences


def test_a_sentence_comes_as_soon_as_it_is_whole():
    cutter = SentenceCutter()
    assert [cutter.feed(piece) for piece in ("He", "llo.", " How")] == [[], [], ["Hello."]]
    assert cutter.rest() == ["How"]


@pytest.mark.parametrize(
    ("written", "spoken"),
    [
        ("**Ready**: see [the note](https://x.y/z)", "Ready : see the note"),
        ("- `main` is at https://www.github.com/a/b.", "main is at github.com"),
        ("---", ""),
    ],
)
def test_what_is_written_is_made_speakable(written, spoken):
    assert speakable(written) == spoken


def test_nobody_is_cut_into_and_who_is_ready_goes_first():
    answer = Answer()
    assert answer.piece(0, "First") == [(0, "First")]
    assert answer.piece(1, "Second, begun") == []
    assert answer.finish(2, "Third.") == []
    assert answer.finish(0, "First, whole.") == [(0, ", whole."), (2, "Third."), (1, "Second, begun")]
    assert answer.finish(1, "Something else.") == []
    assert answer.text == "First, whole.\nThird.\nSecond, begun"


def test_settings_have_defaults_and_paths_begin_at_the_file():
    settings = read_settings(
        'web = "~/app"\ndata = "d"\nextra_hosts = ["a.b"]', Path("/etc/x"), Path("/home/o")
    )
    assert (settings.port, settings.web, settings.data) == (9960, Path("/home/o/app"), Path("/etc/x/d"))
    assert settings.facts == Path("/etc/x/d/facts.md")


@pytest.mark.parametrize(
    "text", ["port = true", "port = 'x'", 'time_zone = "Mars"', "extra_hosts = 'a'", "x = 1", "x"]
)
def test_a_wrong_setting_is_an_error(text):
    with pytest.raises(SettingsError):
        read_settings(text, Path("/"), Path("/"))


AGENT = '[[agent]]\nid = "{id}"\nname = "N"\ncommand = ["~/bin/x", "~y"]\ngood_for = "g"\n{more}\n'


def test_one_bad_entry_does_not_silence_the_others():
    entries = [
        ("a", ""),
        ("a", ""),
        ("B", ""),
        ("c", "slow = 1"),
        ("d", "enabled = false"),
        ("self", ""),
        ("e", "x = 1"),
    ]
    text = "".join(AGENT.format(id=agent_id, more=more) for agent_id, more in entries)
    registry = read_registry(text + '[self]\nexamples = ["hello"]', Path("/home/o"))
    assert [agent.id for agent in registry.agents] == ["a"]
    assert registry.agents[0].command == ("/home/o/bin/x", "~y")
    assert len(registry.problems) == 5
    assert registry.self_examples == ("hello",)
    with pytest.raises(RegistryError):
        read_registry("[agent", Path("/"))


def test_the_registry_of_this_repository_is_whole():
    registry = read_registry(Path("agents.toml").read_text(), Path("/home/o"))
    assert registry.problems == ()
    assert all(len(agent.examples) >= 8 for agent in registry.agents)
    from orchestrator.phrases import PhraseBook

    assert PhraseBook(registry.agents).problems == ()


@pytest.mark.parametrize(
    ("said", "name"),
    [
        ("Stop!", "quiet"),
        ("stop the job", "stop-work"),
        ("What's the time?", "time"),
        ("tell me more", "more"),
        ("how far is it?", "work"),
        ("what can you do", "help"),
        ("stop the queue docs", None),
        ("", None),
    ],
)
def test_what_the_voice_knows_by_itself(said, name):
    assert find_builtin(said) == name


def test_times_as_they_are_spoken():
    assert spoken_time(datetime(2026, 12, 29, 0, 5, tzinfo=UTC)) == "It is 12:05 at night."
    assert spoken_time(datetime(2026, 12, 29, 17, 30, tzinfo=UTC)) == "It is 5:30 in the evening."
    assert spoken_date(datetime(2026, 12, 29, tzinfo=UTC)) == "Today is Tuesday, 29 December."
    assert "Nobody" in spoken_help([])


def test_the_size_of_a_body_is_limited():
    host = "127.0.0.1:9960"
    headers = {"host": host, "origin": f"http://{host}", "x-orchestrator": "1", "content-type": "audio/wav"}
    hosts = allowed_hosts(9960, [])
    for length, status in (("29000000", None), ("31000000", 413), ("9" * 40, 413), ("-1", 411), ("", 411)):
        refusal = check_request("POST", {**headers, "content-length": length}, hosts, takes_sound=True)
        assert (refusal.status if refusal else None) == status
