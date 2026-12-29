import pytest

from orchestrator.__main__ import main


def test_check_names_every_problem_and_the_agents(tmp_path, capsys):
    (tmp_path / "agents.toml").write_text(
        '[[agent]]\nid = "server"\nname = "Server"\ncommand = ["true"]\ngood_for = "it"\nphrases = ["(a"]\n'
        '[[agent]]\nid = "bad id"\n'
    )
    (tmp_path / "settings.toml").write_text('agents = "agents.toml"\nweb = "nowhere"\n')
    assert main(["check", "--config", str(tmp_path / "settings.toml")]) == 1
    out = capsys.readouterr().out
    assert "agent 2 (bad id)" in out
    assert "the brackets do not match in: (a" in out
    assert "the app is missing" in out
    assert "1 agents: server" in out


def test_a_mistake_in_the_settings_is_said_in_words(tmp_path):
    (tmp_path / "settings.toml").write_text("prot = 1\n")
    with pytest.raises(SystemExit, match="unknown setting: prot"):
        main(["check", "--config", str(tmp_path / "settings.toml")])


def test_ask_without_a_service(tmp_path):
    with pytest.raises(SystemExit, match="does not answer on port 1"):
        main(["ask", "hello", "--port", "1"])
