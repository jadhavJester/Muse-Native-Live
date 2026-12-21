"""Tests for the interactive setup wizard helpers and CLI entrypoint."""

from __future__ import annotations

from pathlib import Path

from jarvis.cli import main as cli_main
from jarvis.setup_wizard import write_env_file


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
