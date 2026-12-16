"""Commands that call a model or Rhover's live service refuse to start without the maintainer's explicit opt-in."""

import pytest
from rhover_evals import claude as cc
from rhover_evals import cli

LIVE = {
    "run": ["run", "--suite", "smoke"],
    "regrade": ["regrade", "unused-run-directory"],
    "try": ["try"],
    "record-tools": ["record-tools", "--url", "http://127.0.0.1:9/mcp/directory"],
}


@pytest.fixture
def unreachable(monkeypatch):
    """Fail the test if a command gets as far as Claude Code or the network."""

    def reached(*args, **kwargs):
        raise AssertionError("a live command started without the opt-in")

    patched = ((cc, "preflight"), (cc, "complete"), (cc, "interactive"), (cli, "run_all"), (cli, "_mcp_post"))
    for module, name in patched:
        monkeypatch.setattr(module, name, reached)


@pytest.mark.parametrize("command", sorted(LIVE))
@pytest.mark.parametrize("value", [None, "", "0", "true", "yes", " 1"])
def test_a_live_command_refuses_without_the_opt_in(command, value, monkeypatch, capsys, unreachable):
    if value is None:
        monkeypatch.delenv(cli.LIVE_ENV, raising=False)
    else:
        monkeypatch.setenv(cli.LIVE_ENV, value)
    assert cli.main(LIVE[command]) == 2
    err = capsys.readouterr().err
    assert f"{cli.LIVE_ENV}=1" in err and f"rhover-evals {command}" in err


@pytest.mark.parametrize("command", [["run", "--suite", "smoke"], ["try"]])
def test_the_opt_in_lets_a_claude_command_reach_its_sign_in_check(command, monkeypatch, capsys):
    calls = []

    def preflight(claude):
        calls.append(claude)
        raise cc.ClaudeUnavailable("not signed in (test)")

    monkeypatch.setattr(cc, "preflight", preflight)
    monkeypatch.setenv(cli.LIVE_ENV, "1")
    assert cli.main(command) == 2
    assert calls == ["claude"]
    assert "not signed in (test)" in capsys.readouterr().err


def test_the_offline_commands_need_no_opt_in(monkeypatch, capsys, unreachable):
    monkeypatch.delenv(cli.LIVE_ENV, raising=False)
    assert cli.main(["check"]) == 0
    assert "scenarios" in capsys.readouterr().out


def test_only_the_commands_that_reach_a_model_or_the_live_route_are_guarded(monkeypatch):
    monkeypatch.delenv(cli.LIVE_ENV, raising=False)
    commands = ("check", "run", "regrade", "try", "record-tools")
    assert {command for command in commands if cli.live_refusal(command)} == set(LIVE)
