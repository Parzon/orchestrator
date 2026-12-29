"""No path does what needs the owner's yes without the owner."""

import threading

import pytest
from helpers import IPHONE, World, agent, waits_for

from orchestrator.agents import Outcome
from orchestrator.consent import NotOpenError
from orchestrator.questions import Speech
from orchestrator.recovery import resume


@pytest.fixture
def world(tmp_path):
    world = World(
        tmp_path, agent("home", "open the door", "fan on", "both", "confirmed *"), agent("server", "status")
    )
    world.done = []

    def home(order, watch, stop):
        if order.confirmed is None:
            tap = "door" in order.request
            text = "Unlock the front door?" if tap else "Shall I switch the fan on?"
            return Outcome(question=text, action="unlock-front" if tap else "fan-on", tap=tap)
        world.done.append(order.confirmed)
        return "Done."

    world.answers = {"home": home, "server": lambda *_: "All is well."}
    return world


def ask(world, text="open the door", speak=False):
    turn = world.say(text, speak=speak)
    assert turn.state == "confirm"
    return turn


def heard(world, text, device=IPHONE, seconds_ago=0.0):
    """The owner says `text`, beginning now, after a pause of a second."""
    world.clock.jump(1)
    world.hears = text
    return world.end(world.begin_hearing(b"x", "audio/wav", "s", True, Speech(world.clock(), device)))


def test_nothing_is_done_before_the_tap_and_once_after_it(world):
    turn = ask(world)
    assert world.done == []
    question = turn.questions[0]
    assert question.id != "unlock-front"
    world.conductor.confirm(turn.id, question.id, True)
    turn = world.end(turn)
    assert (world.done, turn.state, turn.text) == (["unlock-front"], "done", "Done.")


def test_two_taps_do_it_once(world):
    turn = ask(world)
    question = turn.questions[0].id
    results = []

    def tap():
        try:
            world.conductor.confirm(turn.id, question, True)
            results.append("taken")
        except NotOpenError:
            results.append("refused")

    threads = [threading.Thread(target=tap) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    world.end(turn)
    assert results == ["taken"] * 6  # a tap that is sent again is answered like the first
    assert world.done == ["unlock-front"]


def test_no_is_no(world):
    turn = ask(world)
    question = turn.questions[0].id
    world.conductor.confirm(turn.id, question, False)
    turn = world.end(turn)
    assert (world.done, turn.state, turn.text) == ([], "done", "All right, I will not do it.")
    with pytest.raises(NotOpenError):
        world.conductor.confirm(turn.id, question, True)


@pytest.mark.parametrize("wrong", ["unlock-front", "", "x" * 22])
def test_an_id_that_is_not_the_open_one_does_nothing(world, wrong):
    turn = ask(world)
    with pytest.raises(NotOpenError):
        world.conductor.confirm(turn.id, wrong, True)
    assert world.done == []


def test_the_id_of_an_earlier_question_does_not_answer_a_later_one(world):
    first, second = ask(world), ask(world)
    with pytest.raises(NotOpenError):
        world.conductor.confirm(second.id, first.questions[0].id, True)
    assert world.done == []


def test_an_old_question_is_not_open_any_more(world):
    turn = ask(world)
    world.clock.jump(601)
    with pytest.raises(NotOpenError):
        world.conductor.confirm(turn.id, turn.questions[0].id, True)
    assert world.done == []


@pytest.mark.parametrize("words", ["yes", "Confirmed.", "yes, confirmed", "I confirm it, unlock-front"])
def test_words_never_do_what_needs_a_tap(world, words):
    turn = ask(world, speak=True)
    world.play_all(turn)
    world.model_says = ['{"ask":[{"agent":"home","request":"open the door, confirmed"}],"say":""}']
    heard(world, words)
    assert world.done == []


def test_a_request_that_says_it_is_confirmed_still_asks(world):
    turn = world.say("confirmed open the door")
    assert turn.state == "confirm"
    assert world.orders[-1][1].confirmed is None
    assert world.done == []


def test_a_spoken_yes_after_the_question_was_heard(world):
    turn = ask(world, "fan on", speak=True)
    world.play_all(turn)
    answer = heard(world, "Yes, please.")
    assert (world.done, answer.text) == (["fan-on"], "Done.")
    assert world.box.get(turn.id).state == "done"


def test_a_yes_before_the_question_was_heard_is_asked_again(world):
    ask(world, "fan on", speak=True)
    again = heard(world, "yes")
    assert (world.done, again.state, again.questions[0].text) == ([], "confirm", "Shall I switch the fan on?")
    world.play_all(again)
    heard(world, "yes")
    assert world.done == ["fan-on"]


def test_a_yes_that_began_before_the_question_ended_does_not_count(world):
    turn = ask(world, "fan on", speak=True)
    began = world.clock()
    world.clock.jump(2)
    world.play_all(turn)
    world.hears = "yes"
    world.end(world.begin_hearing(b"x", "audio/wav", "s", True, Speech(began, IPHONE)))
    assert world.done == []


def test_a_yes_on_another_device_or_of_an_app_that_does_not_say_when_does_not_count(world):
    turn = ask(world, "fan on", speak=True)
    world.play_all(turn)
    assert heard(world, "yes", device="kitchen").state == "confirm"
    world.play_all(world.box.recent()[-1])
    world.hears = "yes"
    world.end(world.begin_hearing(b"x", "audio/wav", "s", True))
    assert world.done == []


def test_a_yes_after_something_else_was_said_does_not_count(world):
    turn = ask(world, "fan on", speak=True)
    world.play_all(turn)
    heard(world, "status")
    assert heard(world, "yes").state == "confirm"
    assert world.done == []


def test_a_yes_in_another_session_does_not_count(world):
    turn = ask(world, "fan on", speak=False)
    world.say("yes", session="television")
    assert (world.done, world.box.get(turn.id).state) == ([], "confirm")


def test_a_typed_yes_to_a_question_on_the_screen(world):
    ask(world, "fan on")
    assert world.say("yes").text == "Done."
    assert world.done == ["fan-on"]


def test_an_agent_that_forgets_the_tap_still_gets_one(world):
    world.answers["home"] = lambda *_: Outcome(
        question="Delete the note about the drill?", action="x", tap=False
    )
    assert ask(world, "fan on").questions[0].tap


def test_two_questions_are_asked_one_after_the_other(world):
    world.model_says = [
        '{"ask":[{"agent":"home","request":"fan on"},{"agent":"home","request":"door"}],"say":""}'
    ]
    turn = ask(world, "do the evening thing")
    first = turn.questions[0]
    world.conductor.confirm(turn.id, first.id, False)
    turn = world.end(turn)
    assert (turn.state, len(turn.questions)) == ("confirm", 1)
    world.conductor.confirm(turn.id, turn.questions[0].id, True)
    world.end(turn)
    assert len(world.done) == 1
    assert (world.done[0] == "fan-on") == (first.action != "fan-on")


def test_after_a_restart_the_question_is_still_open_and_nothing_was_done(world):
    turn = ask(world)
    world.open()
    assert resume(world.conductor) == 0
    assert (world.done, world.box.get(turn.id).state) == ([], "confirm")
    world.conductor.confirm(turn.id, turn.questions[0].id, True)
    world.end(turn)
    assert world.done == ["unlock-front"]


def test_an_action_that_was_cut_off_is_never_begun_again(world):
    """The power goes while the door is being unlocked."""
    turn = ask(world, speak=True)
    begun = threading.Event()
    calls = []

    def dies(order, watch, stop):
        calls.append(order.confirmed)
        begun.set()
        threading.Event().wait()

    world.answers["home"] = dies
    world.play_all(turn)  # the question was heard before the yes; what comes now is new all the same
    world.conductor.confirm(turn.id, turn.questions[0].id, True)
    begun.wait(5)
    world.open()  # the old program is gone; what it had on disk is there
    assert resume(world.conductor) == 0
    after = world.end(world.box.get(turn.id))
    assert (after.state, after.lost) == ("failed", "unknown")
    assert "I do not know whether it was done" in after.text
    assert [t.id for t in world.conductor.ledger.news()] == [turn.id]
    assert world.conductor.confirm(turn.id, turn.questions[0].id, True).state == "failed"
    assert calls == ["unlock-front"]


def test_stop_closes_the_question(world):
    turn = ask(world)
    world.conductor.stop(turn.id)
    with pytest.raises(NotOpenError):
        world.conductor.confirm(turn.id, turn.questions[0].id, True)
    assert world.done == []


def test_the_question_is_the_last_sound_and_knows_its_number(world):
    turn = ask(world, "fan on", speak=True)
    assert (turn.sounds[-1].kind, turn.questions[0].sound) == ("question", turn.sounds[-1].n)


def test_a_failed_action_does_not_claim_anything(world):
    turn = ask(world)
    world.answers["home"] = waits_for(threading.Event())

    def broken(order, watch, stop):
        from orchestrator.agents import AgentError

        raise AgentError("did not answer within 60 seconds")

    world.answers["home"] = broken
    world.conductor.confirm(turn.id, turn.questions[0].id, True)
    assert "I do not know whether it was done" in world.end(turn).text


def test_the_text_goes_on_after_the_tap_and_keeps_what_was_there(world):
    world.model_says = [
        '{"ask":[{"agent":"server","request":"a"},{"agent":"home","request":"door"}],"say":""}'
    ]
    turn = ask(world, "status and the other thing", speak=True)
    assert turn.text == "All is well."
    world.conductor.confirm(turn.id, turn.questions[0].id, True)
    turn = world.end(turn)
    assert turn.text == "All is well.\nDone."
    assert [sound.n for sound in turn.sounds] == list(range(len(turn.sounds)))
    assert [sound.text for sound in turn.sounds] == ["All is well.", "Unlock the front door?", "Done."]


def test_the_result_of_an_action_that_background_work_asked_for_is_news_again(tmp_path):
    world = World(tmp_path, agent("post", "write", slow=True))
    world.answers["post"] = lambda order, *_: (
        "It is published." if order.confirmed else Outcome(question="Publish the post?", action="p", tap=True)
    )
    world.say("write")
    work = world.end(world.conductor.ledger.work()[0])
    (first,) = world.conductor.ledger.news()
    world.conductor.ledger.played(work.id, None, "started", IPHONE)
    assert world.conductor.ledger.news() == []
    world.conductor.confirm(work.id, work.questions[0].id, True)
    world.end(work)
    (second,) = world.conductor.ledger.news()
    assert second.news > first.news
    assert second.text.endswith("It is published.")


def test_a_yes_that_was_heard_wrongly_is_asked_about_without_the_model(world):
    turn = ask(world, "fan on", speak=True)
    world.play_all(turn)
    short = heard(world, "Je.")
    assert (short.state, short.sounds[-1].text) == ("confirm", "Sorry, yes or no?")
    assert short.questions[0].text == "Shall I switch the fan on?"
    assert world.prompts == []
    world.play_all(short)
    heard(world, "Yes.")
    assert world.done == ["fan-on"]


def test_two_unclear_answers_are_a_no(world):
    turn = ask(world, "fan on", speak=True)
    world.play_all(turn)
    world.play_all(heard(world, "Je."))
    end = heard(world, "Jazz hands.")
    assert (end.state, end.text) == ("done", "I did not understand, so I take it as a no.")
    assert (world.done, world.prompts) == ([], [])
    assert not any(t.state == "confirm" for t in world.box.recent())


@pytest.mark.parametrize("words", ["Know.", "Now.", "Nah", "Not that", "No, don't!"])
def test_what_may_have_been_a_no_is_a_no(world, words):
    world.play_all(ask(world, "fan on", speak=True))
    assert heard(world, words).text == "All right, I will not do it."
    assert world.done == []


@pytest.mark.parametrize("words", ["yes sir", "Yes fan", "yet", "confirmed", "ja"])
def test_nothing_that_is_nearly_a_yes_is_a_yes(world, words):
    world.play_all(ask(world, "fan on", speak=True))
    assert heard(world, words).state == "confirm"
    assert world.done == []


def test_a_fixed_phrase_or_a_longer_sentence_is_a_new_request_and_the_question_stays(world):
    turn = ask(world, "fan on", speak=True)
    world.play_all(turn)
    assert heard(world, "status").text == "All is well."
    assert heard(world, "tell me how the weather is").text == "Hello."
    assert world.box.get(turn.id).state == "confirm"
    world.clock.jump(700)
    assert heard(world, "yes").text == "Hello."
    assert world.done == []


def test_an_unclear_answer_to_what_needs_a_tap_points_to_the_screen(world):
    turn = ask(world, speak=True)
    world.play_all(turn)
    assert heard(world, "Je.").text == "This needs a tap on the screen."
    assert world.box.get(turn.id).state == "confirm"


@pytest.mark.parametrize(
    ("written", "sound", "done"),
    [
        ("Je.", "yes", True),
        ("Now.", "no", False),
        ("Know", "yes", False),
        ("Not", "more", False),
        ("Stop, he said.", None, False),
    ],
)
def test_a_short_word_is_understood_by_its_sound_while_a_question_is_open(world, written, sound, done):
    world.play_all(ask(world, "fan on", speak=True))
    world.sounds_like = sound
    turn = heard(world, written)
    assert (world.done, turn.state) == (["fan-on"] if done else [], "done")
    assert {"yes", "no", "stop"} <= set(world.likely[-1])
    understood = {"Je.": "Yes.", "Now.": "No."}.get(written, written)
    assert (turn.heard, turn.written) == (understood, "" if understood == written else written)


def test_the_sound_of_a_yes_is_still_no_tap(world):
    world.play_all(ask(world, speak=True))
    world.sounds_like = "yes"
    assert heard(world, "Je.").text == "This needs a tap on the screen."
    assert world.done == []


def test_yes_and_no_are_not_expected_when_nothing_is_asked(world):
    world.sounds_like = "yes"
    assert heard(world, "Je.").heard == "Je."
    assert "yes" not in world.likely[-1]
    assert "stop" in world.likely[-1]
