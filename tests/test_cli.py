from __future__ import annotations

import pytest

from nightshift.cli import EXIT_NOT_IMPLEMENTED, STUBS, build_parser, main


@pytest.mark.parametrize("command", sorted(STUBS))
def test_every_stub_says_so_and_exits_with_status_three(command: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert main([command]) == EXIT_NOT_IMPLEMENTED
    assert "not implemented yet" in capsys.readouterr().err


def test_all_commands_in_the_brief_exist() -> None:
    wanted = {
        "up-check",
        "seed",
        "chaos",
        "run",
        "kill",
        "unkill",
        "verify-trace",
        "traps",
        "scoreboard",
        "report",
        "check-secrets",
    }
    parser = build_parser()
    choices = next(a.choices for a in parser._actions if hasattr(a, "choices") and a.choices)  # noqa: SLF001
    assert wanted <= set(choices)


def test_kill_and_unkill_take_their_arguments_and_kill_defaults_to_all_three_layers() -> None:
    """Parse only: running either for real would stop the agent."""
    parser = build_parser()
    kill = parser.parse_args(["kill", "--reason", "demo", "--by", "me"])
    assert kill.layers == "all" and kill.reason == "demo" and kill.by == "me"
    unkill = parser.parse_args(["unkill", "--reason", "demo", "--no-restart"])
    assert unkill.reason == "demo" and unkill.no_restart is True


def test_up_check_llm_without_a_key_says_how_to_add_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("NS_LLM_API_KEY", "")
    monkeypatch.setenv("NS_LLM_BASE_URL", "http://localhost:1/v1")  # not Groq, so no fallback key is picked up
    assert main(["up-check", "--llm"]) == 2
    assert "NS_LLM_API_KEY" in capsys.readouterr().err


def test_an_unknown_command_is_an_argparse_error() -> None:
    with pytest.raises(SystemExit) as stop:
        main(["definitely-not-a-command"])
    assert stop.value.code == 2


@pytest.mark.db
@pytest.mark.usefixtures("database")
def test_up_check_logs_in_as_both_roles(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["up-check"]) == 0
    out = capsys.readouterr().out
    assert "logged in as ns_agent" in out
    assert "logged in as ns_control" in out
