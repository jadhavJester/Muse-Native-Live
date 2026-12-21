"""Tests for the interactive setup wizard helpers and CLI entrypoint."""

from __future__ import annotations

from pathlib import Path

from jarvis.cli import main as cli_main
from jarvis.setup_wizard import _prompt_mcq, write_env_file


def test_write_env_file_creates_and_preserves_comments(tmp_path: Path):
    env_file = tmp_path / ".env"
    env_file.write_text("# Custom comment\nCUSTOM_FLAG=keep_me\nWAKE_WORD_MODEL=jarvis\n", encoding="utf-8")

    write_env_file(
        env_file,
        {
            "WAKE_WORD_MODEL": "friday",
            "STOP_HOTKEY": "alt+s",
            "FINISH_HOTKEY": "enter",
        },
    )

    content = env_file.read_text(encoding="utf-8")
    assert "# Custom comment" in content
    assert "CUSTOM_FLAG=keep_me" in content
    assert "WAKE_WORD_MODEL=friday" in content
    assert "STOP_HOTKEY=alt+s" in content
    assert "FINISH_HOTKEY=enter" in content


def test_cli_help_exits_zero(capsys):
    rc = cli_main(["--help"])
    assert rc == 0
    captured = capsys.readouterr()
    assert "jarvis setup" in captured.out


def test_prompt_mcq_default_and_custom(monkeypatch):
    choices = [("jarvis", "jarvis (Recommended)"), ("friday", "friday")]
    # Empty input selects Recommended default
    monkeypatch.setattr("builtins.input", lambda _: "")
    assert _prompt_mcq("Wake word", choices) == "jarvis"

    # Picking option 2 returns 'friday'
    monkeypatch.setattr("builtins.input", lambda _: "2")
    assert _prompt_mcq("Wake word", choices) == "friday"

    # Picking Custom (3) then typing custom value
    answers = iter(["3", "nova"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    assert _prompt_mcq("Wake word", choices, allow_custom=True) == "nova"


def test_cli_start_forwards_log_file(monkeypatch, tmp_path: Path):
    import sys
    import main as app_main

    (tmp_path / ".env").write_text("GEMINI_API_KEY=test\n", encoding="utf-8")
    monkeypatch.setattr("jarvis.cli.get_app_dir", lambda: tmp_path)
    captured = {}

    def _fake_main() -> int:
        captured["argv"] = list(sys.argv)
        return 0

    monkeypatch.setattr(app_main, "main", _fake_main)
    rc = cli_main(["start", "--log-file", str(tmp_path / "jarvis.log")])
    assert rc == 0
    assert captured["argv"] == ["jarvis", "--log-file", str(tmp_path / "jarvis.log")]
