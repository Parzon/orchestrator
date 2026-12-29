"""A turn from what was said to the answer."""

import json
import re
import threading
from dataclasses import replace
from pathlib import Path

import pytest
from helpers import World, agent, fails, waits_for

from orchestrator.agents import Outcome
from orchestrator.builtin import find_builtin
from orchestrator.conductor import BusyError, RequestError
from orchestrator.hearing import STOPS, likely_phrases
from orchestrator.model import ModelError
from orchestrator.phrases import PhraseBook
from orchestrator.questions import is_no, is_yes
from orchestrator.recovery import resume
from orchestrator.registry import read_registry
from orchestrator.turns import OtherContentError, Sound


def choice(*asked: tuple[str, str], say: str = "") -> list[str]:
    return [json.dumps({"ask": [{"agent": a, "request": r} for a, r in asked], "say": say})]


@pytest.fixture
def world(tmp_path):
    world = World(
        tmp_path,
        agent("server", "how is the server"),
        agent("day", "[whats] the news", long=True),
        agent("ideas", "save *"),
        agent("post", "write a post", slow=True),
    )
    world.answers = {
        "server": lambda *_: "All is well.",
        "day": lambda *_: "Two items.",
        "ideas": lambda *_: "Saved.",
    }
    return world


def test_a_fixed_phrase_needs_no_model(world):
    turn = world.say("Hey, how is the server?")
    assert (turn.state, turn.text) == ("done", "All is well.")
    assert world.prompts == []


def test_the_model_answers_by_itself(world):
    world.model_says = ['{"ask":[],', '"say":"It is ', "four hundred", ' and eight."}']
    turn = world.say("seventeen percent of 2400")
    assert turn.text == "It is four hundred and eight."
    assert world.orders == []


def test_several_agents_make_one_answer(world):
    world.model_says = choice(("server", "How is the server?"), ("day", "What is new?"))
    turn = world.say("server and news")
    assert sorted(turn.text.split("\n")) == ["All is well.", "Two items."]
    assert {step.agent: step.state for step in turn.steps} == {"server": "done", "day": "done"}


def test_agents_that_do_not_need_each_other_work_at_the_same_time(world):
    both = threading.Barrier(2, timeout=3)
    world.answers["server"] = lambda *_: (both.wait(), "One.")[1]
    world.answers["day"] = lambda *_: (both.wait(), "Two.")[1]
    world.model_says = choice(("server", "a"), ("day", "b"))
    assert "One." in world.say("both of you").text


def test_a_result_is_put_into_the_next_request(world):
    world.model_says = choice(("day", "The first item"), ("ideas", "Save this: {1}"))
    world.say("take the first item and save it")
    assert world.orders[1][1].request == "Save this: Two items."


def test_one_agent_that_fails_does_not_spoil_the_other(world):
    world.answers["server"] = fails("did not answer within 60 seconds")
    world.model_says = choice(("server", "a"), ("day", "b"))
    turn = world.say("both")
    assert turn.state == "done"
    assert "Two items." in turn.text
    assert "Server did not answer within 60 seconds." in turn.text


def test_an_agent_that_is_slow_does_not_hold_up_what_others_say(world):
    slow = threading.Event()
    world.answers["server"] = waits_for(slow)
    world.model_says = choice(("server", "a"), ("day", "b"))
    turn = world.begin("both", "s", False)
    while "Two items." not in (now := world.box.get(turn.id)).text:
        world.box.wait(turn.id, now.version, 1)
    assert now.state == "working"
    slow.set()
    assert world.end(turn).text == "Two items.\nDone."


def test_a_traceback_is_not_read_aloud(world):
    world.answers["server"] = fails("says: KeyError: 'temperature'")
    assert world.say("how is the server").text == "Server ran into a problem."


def test_slow_work_is_answered_at_once_and_reported_later(world):
    ready = threading.Event()
    world.answers["post"] = waits_for(ready, "The post is written.")
    turn = world.say("write a post")
    assert turn.text == "I am on it. I will tell you when Post has finished."
    assert world.conductor.ledger.news() == []
    (work,) = world.conductor.ledger.work()
    ready.set()
    world.end(work)
    (news,) = world.conductor.ledger.news()
    assert news.text == "Post, about your question.\nThe post is written."


def test_a_model_that_is_busy_lets_the_turn_go_on_in_the_background(world):
    free = threading.Event()
    world.patience = 0.01
    world.open()
    world.model_says = lambda: (free.wait(5), choice(("day", "news")))[1]
    turn = world.begin("anything interesting out there", "s", True)
    while world.box.get(turn.id).kind != "work":
        world.box.wait(turn.id, world.box.get(turn.id).version, 1)
    free.set()
    turn = world.end(turn)
    assert turn.text == "Two items."
    assert turn.sounds[0].text == "The model is busy. I will answer as soon as it is free."
    assert [t.id for t in world.conductor.ledger.news()] == [turn.id]


def test_without_the_model_the_owner_is_told_so(world):
    world.model_says = ModelError("the model server is not running")
    turn = world.say("explain this to me")
    assert turn.state == "failed"
    assert turn.text.startswith("I cannot reach the language model")
    assert world.say("how is the server").text == "All is well."


def test_an_answer_that_is_not_a_decision_is_asked_again(world):
    world.model_says = ['{"ask": [{"agent": "nobody", "request": "x"}], "say": ""}']
    assert world.say("hm").text == "I did not get that. Please say it again."


def test_words_that_are_not_for_the_voice_get_no_answer(world):
    world.model_says = choice()
    turn = world.say("and now the weather", speak=True)
    assert (turn.state, turn.text, turn.sounds) == ("done", "", ())


def test_only_two_sentences_are_spoken_and_more_gives_the_rest(world):
    world.answers["server"] = lambda *_: "One. Two. Three. Four."
    turn = world.say("how is the server", speak=True)
    assert [s.text for s in turn.sounds] == ["One.", "Two.", "Say more for the rest."]
    assert turn.text == "One. Two. Three. Four."
    assert world.say("more", speak=True).text == "Three. Four."


def test_a_long_agent_is_spoken_to_the_end(world):
    world.answers["day"] = lambda *_: "One. Two. Three. Four."
    assert len(world.say("the news", speak=True).sounds) == 4


def test_a_recording_is_removed_after_it_was_heard(world):
    world.hears = "how is the server"
    turn = world.end(world.begin_hearing(b"sound", "audio/wav", "s", True))
    assert (turn.heard, turn.text) == ("how is the server", "All is well.")
    assert list((world.folder / "recordings").iterdir()) == []


def test_words_that_arrive_twice_are_one_turn(world):
    world.hears = "how is the server"
    first, is_new = world.conductor.hear(b"sound", "audio/wav", "s", False, key="k1")
    again, is_new_again = world.conductor.hear(b"sound", "audio/wav", "s", False, key="k1")
    assert (is_new, is_new_again, again.id) == (True, False, first.id)
    assert world.end(first).text == "All is well."
    world.clock.jump(23 * 3600)
    world.open()
    assert world.begin_hearing(b"sound", "audio/wav", "s", False, key="k1").id == first.id
    assert len(world.orders) == 1
    with pytest.raises(OtherContentError):
        world.begin_hearing(b"other sound", "audio/wav", "s", False, key="k1")
    with pytest.raises(OtherContentError):
        world.begin("how is the server", "s", False, key="k1")


def test_the_same_words_at_the_same_moment_are_one_turn(world):
    turns = []
    threads = [
        threading.Thread(target=lambda: turns.append(world.begin("how is the server", "s", False, "k")))
        for _ in range(8)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    world.end(turns[0])
    assert (len({turn.id for turn in turns}), len(world.orders)) == (1, 1)


def test_silence_is_said_to_be_silence(world):
    turn = world.end(world.begin_hearing(b"sound", "audio/wav", "s", True))
    assert turn.text == "I did not hear anything."


def test_stop_ends_the_agents_and_keeps_the_turn_stopped(world):
    world.answers["server"] = waits_for(threading.Event())
    turn = world.begin("how is the server", "s", False)
    while not world.orders:
        world.box.wait(turn.id, world.box.get(turn.id).version, 0.01)
    world.conductor.stop(turn.id)
    turn = world.end(turn)
    assert (turn.state, turn.text) == ("stopped", "")


def test_quiet_ends_the_speaking_and_not_the_work(world):
    ready = threading.Event()
    world.answers["server"] = waits_for(ready, "All is well.")
    turn = world.begin("how is the server", "s", True)
    assert world.say("quiet").text == ""
    ready.set()
    turn = world.end(turn)
    assert (turn.state, turn.text, turn.sounds) == ("done", "All is well.", ())


def test_quiet_leaves_work_in_the_background_its_voice(world):
    ready = threading.Event()
    world.answers["post"] = waits_for(ready, "The post is written.")
    world.say("write a post", speak=True)
    world.say("quiet", speak=True)
    ready.set()
    work = world.end(world.conductor.ledger.work()[0])
    assert [sound.text for sound in work.sounds] == ["Post, about your question.", "The post is written."]


def test_a_result_without_sound_is_not_offered_for_ever(world):
    world.answers["post"] = lambda *_: "Written."
    world.say("write a post")
    world.end(world.conductor.ledger.work()[0])
    ledger = world.conductor.ledger
    world.clock.jump(5000)
    assert len(ledger.news()) == 1  # nobody has seen it yet
    ledger.offer(ledger.news())
    world.clock.jump(300)
    assert len(ledger.news()) == 1
    world.clock.jump(400)
    assert ledger.news() == []


def test_how_far_is_it_and_stop_the_job(world):
    world.answers["post"] = waits_for(threading.Event())
    assert world.say("how far is it").text == "Nothing is going on in the background."
    world.say("write a post")
    assert world.say("how far is it").text.startswith("Post has been working since a moment ago")
    assert world.say("stop the job").text == "I stopped it."
    assert world.end(world.conductor.ledger.work()[0]).state == "stopped"


def test_the_talk_so_far_is_given_to_the_model_but_not_that_of_another_session(world):
    world.say("how is the server")
    world.model_says = choice(say="Yes.")
    world.say("are you sure")
    assert "OWNER: how is the server\nYOU: All is well." in world.prompts[-1][1]["content"]
    world.say("are you sure", session="other")
    assert "All is well." not in world.prompts[-1][1]["content"]


@pytest.fixture
def quiz(world):
    """The agent day asks a question, and expects the answer for 90 seconds."""
    world.answers["day"] = lambda *_: Outcome(reply="What does TCP send first?", expects_seconds=90)
    world.say("the news")
    world.orders.clear()
    return world


def test_the_next_words_go_to_the_agent_that_expects_them(quiz):
    quiz.say("Server sends a segment, I think, and I am eighty percent sure.")
    quiz.say("a segment")
    assert [(name, order.request, order.answering) for name, order in quiz.orders] == [
        ("day", "Server sends a segment, I think, and I am eighty percent sure.", True),
        ("day", "a segment", True),
    ]
    assert quiz.prompts == []


def test_something_else_may_be_asked_in_between(quiz):
    quiz.say("what time is it")
    quiz.say("how is the server")
    quiz.say("how is the server, by the way")
    quiz.say("Server, how hot is it now?")
    assert [(name, order.request) for name, order in quiz.orders][-1] == ("server", "how hot is it now?")
    quiz.say("a segment")
    assert [name for name, _ in quiz.orders] == ["server", "server", "server", "day"]


@pytest.mark.parametrize("words", ["stop", "enough", "never mind", "leave it, tell me a joke"])
def test_the_owner_can_turn_away(quiz, words):
    quiz.say(words)
    before = len(quiz.prompts)
    quiz.say("a segment")
    assert (quiz.orders, len(quiz.prompts)) == ([], before + 1)


def test_the_waiting_ends_with_its_time_or_with_a_reply_that_expects_nothing(quiz):
    quiz.answers["day"] = lambda *_: "Right, that was the last one."
    quiz.say("a segment")
    quiz.say("a segment")
    assert (len(quiz.orders), len(quiz.prompts)) == (1, 1)
    quiz.answers["day"] = lambda *_: Outcome(reply="And next?", expects_seconds=90)
    quiz.say("the news")
    quiz.clock.jump(91)
    quiz.say("a segment")
    assert len(quiz.prompts) == 2


def test_an_answer_in_another_session_is_not_meant(quiz):
    quiz.say("a segment", session="kitchen")
    assert quiz.orders == []


def test_after_an_interruption_only_what_was_played_counts_as_said(world):
    world.answers["day"] = lambda *_: "One. Two. Three."
    turn = world.say("the news", speak=True)
    world.conductor.ledger.played(turn.id, 0, "started", "iphone")
    world.say("and then what", speak=False)
    assert "YOU: One. (interrupted here)" in world.prompts[-1][1]["content"]


def test_a_text_that_cannot_be_used_and_too_many_at_once(world):
    with pytest.raises(RequestError):
        world.begin("  ", "s", False)
    with pytest.raises(RequestError):
        world.begin("x" * 5000, "s", False)
    hold = threading.Event()
    world.answers["server"] = waits_for(hold)
    for _ in range(8):
        world.begin("how is the server", "s", False)
    with pytest.raises(BusyError):
        world.begin("how is the server", "s", False)
    hold.set()


def test_background_work_is_not_begun_twice_when_the_first_answer_was_cut_off(world):
    """The power goes after the work was begun and before "I am on it" was said."""
    never = threading.Event()
    world.answers["post"] = lambda *_: never.wait() or ""
    turn = world.say("write a post")
    world.box.change(turn.id, lambda t: replace(t, state="working", text=""))
    while not world.orders:
        world.box.wait_for_change(0.01)
    world.open()
    assert resume(world.conductor) == 2
    for each in world.box.recent():
        world.end(each)
    assert [name for name, _ in world.orders] == ["post"]
    (work,) = world.conductor.ledger.work()
    assert (work.lost, work.text.split("\n")[1]) == (
        "lost",
        "Post was cut off when the server stopped. Ask again if you still want it.",
    )


def restart(world):
    world.open()
    assert resume(world.conductor) == 0
    return [world.end(turn) for turn in world.conductor.ledger.news()]


def test_an_answer_that_was_ready_but_never_played_becomes_news_once(world):
    turn = world.say("how is the server", speak=True)
    (news,) = restart(world)
    assert (news.id, news.text) == (turn.id, "All is well.")
    (again,) = restart(world)
    assert again.news == news.news
    world.play_all(again)
    assert restart(world) == []


def test_the_sounds_of_an_answer_that_was_cut_off_are_all_made_again(world):
    world.answers["server"] = lambda *_: "One. Two. Three."
    turn = world.say("how is the server", speak=True)
    only_a_filler = (Sound(0, 0.8, "One moment.", "progress"),)
    world.box.change(turn.id, lambda t: replace(t, sounds=only_a_filler, sounds_complete=False))
    (news,) = restart(world)
    assert [s.text for s in news.sounds] == ["One.", "Two.", "Say more for the rest."]
    assert (news.text, news.state) == ("One. Two. Three.", "done")


def test_what_was_heard_or_only_read_is_no_news_after_a_restart(world):
    world.play_all(world.say("how is the server", speak=True))
    world.say("how is the server", speak=False)
    assert restart(world) == []


def test_a_recording_without_a_turn_is_removed_and_an_old_question_is_not_answered(world):
    stray = world.folder / "recordings" / "20261229-060000-00000000"
    stray.parent.mkdir()
    stray.write_bytes(b"audio/wav\nsound")
    turn = world.box.start("s", "thinking", heard="how is the server?")
    world.clock.jump(3600)
    world.open()
    assert resume(world.conductor) == 0
    assert not stray.exists()
    assert (
        world.end(turn).text
        == "The server was off. You had asked: how is the server. Ask again if you still want it."
    )
    assert world.orders == []


def listen(world, written, sound=None):
    world.hears, world.sounds_like = written, sound
    return world.end(world.conductor.hear(b"x", "audio/wav", "s", False)[0])


def test_an_answer_to_an_agent_is_not_bent_into_a_phrase(quiz):
    listen(quiz, "The moor.", "more")
    assert quiz.orders[-1][1].request == "The moor."
    assert quiz.likely[-1] == STOPS
    assert listen(quiz, "Zdob.", "stop").heard == "Stop."
    listen(quiz, "a segment")
    assert len(quiz.orders) == 1


@pytest.mark.parametrize("words", ["Stop, he said.", "stop stop stop", "Stop now please"])
def test_a_stop_with_words_of_others_behind_it_is_a_stop(quiz, words):
    assert (listen(quiz, words).text, quiz.orders, quiz.prompts) == ("", [], [])


def test_stop_and_wait_is_an_answer_and_a_longer_sentence_is_a_request(quiz):
    listen(quiz, "Stop and wait")
    assert quiz.orders[-1][1].answering
    listen(quiz, "how is the server", "stop")
    assert quiz.orders[-1][0] == "server"


def test_every_phrase_that_is_expected_means_something():
    book = PhraseBook(read_registry(Path("agents.toml").read_text(), Path("/")).agents)
    everything = likely_phrases(is_asked=True, is_awaited=False)
    for phrase in everything:
        assert re.fullmatch(r"[a-z']+( [a-z']+)*", phrase), phrase  # what the speech service accepts
        assert find_builtin(phrase) or book.find(phrase) or is_yes(phrase) or is_no(phrase), phrase
    assert len(everything) == len(set(everything)) <= 40
    assert book.find("stop the test writing queue").agent == "night-shift"
