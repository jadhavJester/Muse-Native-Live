"""Resolve config, model, log, and PID paths for both repo and pip-installed runs."""

from __future__ import annotations

from pathlib import Path


def get_app_dir() -> Path:
    """Return the directory holding .env, models/, jarvis.log, and jarvis.pid.

    Uses the repo root when running from a checkout (contains main.py or .env),
    otherwise falls back to ~/.jarvis for global pip/uv installations.
    """
    cwd = Path.cwd()
    if (cwd / ".env").exists() or (cwd / "main.py").exists():
        return cwd

    repo_root = Path(__file__).resolve().parent.parent
    if (repo_root / "main.py").exists() and (
        (repo_root / ".env").exists() or (repo_root / ".git").exists()
    ):
        return repo_root

    home_dir = Path.home() / ".jarvis"
    home_dir.mkdir(parents=True, exist_ok=True)
    return home_dir
