"""Turns on disk."""

import json

from helpers import Clock

from orchestrator.turns import Question, Turn, TurnBox


def question() -> Question:
    return Question(
        "q", 0, "home", "unlock", "open", "open", "", "k", "Unlock?", True, "2026-12-29T06:00:00Z"
    )


def test_a_turn_of_another_version_of_the_program_is_still_a_turn(tmp_path):
    box = TurnBox(tmp_path, Clock())
    turn = box.start("s", "confirm", questions=(question(),))
    (file,) = tmp_path.glob("*/*.json")
    data = json.loads(file.read_text())
    for name in (
        "key",
        "content",
        "answered",
        "marks",
        "played_to",
        "lost",
    ):  # an older version did not have these
        del data[name]
    del data["questions"][0]["heard_on"]
    data["mood"] = "of a newer version"
    file.write_text(json.dumps(data))
    assert TurnBox(tmp_path, Clock()).get(turn.id).questions == (question(),)


def test_a_damaged_file_is_left_out_and_the_others_are_read(tmp_path):
    box = TurnBox(tmp_path, Clock())
    turns = [box.start("s", "done", heard=text) for text in ("a", "b", "c", "d")]
    files = sorted(tmp_path.glob("*/*.json"))
    files[0].write_text("{")
    files[1].write_text("[]")
    files[2].write_text(json.dumps({**json.loads(files[2].read_text()), "state": "asleep"}))
    again = TurnBox(tmp_path, Clock())
    assert len(again.recent()) == 1
    assert len(turns) == 4


def test_what_is_not_durable_is_written_with_the_next_change_that_is(tmp_path):
    box = TurnBox(tmp_path, Clock())
    turn = box.start("s", "working")
    box.change(turn.id, lambda t: change(t, text="half"), durable=False)
    assert TurnBox(tmp_path, Clock()).get(turn.id).text == ""
    box.change(turn.id, lambda t: change(t, state="done"))
    assert TurnBox(tmp_path, Clock()).get(turn.id).text == "half"


def test_news_numbers_only_grow_also_after_a_restart(tmp_path):
    box = TurnBox(tmp_path, Clock())
    first = box.next_news_number()
    box.start("s", "done", news=first)
    assert TurnBox(tmp_path, Clock()).next_news_number() > first


def change(turn: Turn, **values: object) -> Turn:
    from dataclasses import replace

    return replace(turn, **values)
