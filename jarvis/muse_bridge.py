"""Pluggable bridge sending transcribed text to Muse and returning Muse's reply.

Supported backends:
  - muse_cli : Personal muse.ai account (with all your automations) via muse-cli
  - webhook  : Custom HTTP endpoint (POST {"text": ..., "session_id": ...})
  - meta_api : Optional Meta Model API fallback (https://api.meta.ai/v1)
  - echo     : Dry-run loopback for testing wake-word + STT + TTS
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import sys
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

import httpx

from jarvis.config import Settings

log = logging.getLogger(__name__)


class MuseBridgeError(RuntimeError):
    """Raised when communicating with the configured Muse backend fails."""


_PENDING_REPLY_RE = re.compile(
    r"\b("
    r"on it|working on|checking|looking into|fetching|pulling|scanning|searching|"
    r"browsing|opening|grabbing|loading|let me check|one moment|hang on|hold on|"
    r"just a moment|give me a (?:sec|second|minute|moment)|i'?ll check|starting|"
    r"about to|digging into|reading through"
    r")\b",
    re.IGNORECASE,
)


def is_muse_pending_reply(reply_text: str) -> bool:
    """Return True when Muse's reply is an in-progress ack before the real answer."""
    text = (reply_text or "").strip()
    if not text:
        return False
    # Long multi-line / bulleted replies already contain the actual result
    if len(text) > 260 or "\n-" in text or "\n*" in text or "\n1." in text:
        return False
    return bool(_PENDING_REPLY_RE.search(text))
    """Raised when communicating with the configured Muse backend fails."""


def extract_reply_text(payload: Any) -> str:
    """Best-effort extraction of the assistant reply text from Muse JSON payloads."""
    if isinstance(payload, str):
        return payload.strip()

    if isinstance(payload, list):
        parts = [extract_reply_text(item) for item in payload]
        return "\n".join(p for p in parts if p).strip()

    if isinstance(payload, dict):
        # Common flat text keys
        for key in ("reply", "response", "text", "content", "output", "message"):
            if key in payload and payload[key]:
                val = payload[key]
                if isinstance(val, str):
                    return val.strip()
                if isinstance(val, dict):
                    nested = extract_reply_text(val)
                    if nested:
                        return nested
                if isinstance(val, list):
                    nested = extract_reply_text(val)
                    if nested:
                        return nested

        # OpenAI-style choices
        choices = payload.get("choices")
        if isinstance(choices, list) and choices:
            first = choices[0]
            if isinstance(first, dict):
                return extract_reply_text(first.get("message") or first.get("text") or "")

        # Nested data/result wrappers
        for key in ("data", "result", "messages"):
            if key in payload and payload[key]:
                nested = extract_reply_text(payload[key])
                if nested:
                    return nested

    return ""


class MuseBridge(ABC):
    """Abstract interface between Gemini STT/TTS and the Muse main engine."""

    name: str

    @abstractmethod
    async def send(self, user_text: str) -> str:
        """Send user's transcribed utterance to Muse and return the reply text."""

    async def send_with_meta(self, user_text: str) -> tuple[str, int]:
        """Send user's utterance and return (reply_text, sequence_number)."""
        return await self.send(user_text), 0

    async def fetch_messages_after(self, after_seq: int, limit: int = 8) -> list[dict[str, Any]]:
        """Return newer assistant/progress messages with seq > after_seq."""
        return []

    async def health_check(self) -> tuple[bool, str]:
        """Optional connectivity check run at startup or via --check."""
        return True, f"{self.name} ready"

    async def warm_up(self) -> None:
        """Optional startup warm-up (e.g., wake the remote Muse VM)."""
        return None


class MuseCliBridge(MuseBridge):
    """Connects to a personal muse.ai account via the `muse-cli` binary."""

    name = "muse_cli"

    def __init__(
        self,
        cli_path: str = "muse-cli",
        session_id: str = "",
        timeout_seconds: int = 120,
    ) -> None:
        self.cli_path = cli_path
        self.session_id = session_id
        self.timeout_seconds = timeout_seconds

    def _resolve_binary(self) -> str | None:
        found = shutil.which(self.cli_path)
        if found:
            return found
        # Also look inside the active venv Scripts/bin directory and ~/.local/bin
        search_dirs = [Path(sys.executable).parent, Path.home() / ".local" / "bin"]
        for d in search_dirs:
            for candidate in (d / self.cli_path, d / f"{self.cli_path}.exe"):
                if candidate.is_file():
                    return str(candidate)
        return None

    async def health_check(self) -> tuple[bool, str]:
        binary = self._resolve_binary()
        if not binary:
            return (
                False,
                f"'{self.cli_path}' not found on PATH. Install it with `pip install muse-cli` "
                "and link your account with `muse-cli auth export` (or set MUSE_BACKEND=echo to test voice first).",
            )
        return True, f"Found muse-cli at {binary}"

    async def warm_up(self) -> None:
        binary = self._resolve_binary()
        if not binary:
            return
        log.info("Waking personal muse.ai VM...")
        try:
            env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
            kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
            proc = await asyncio.create_subprocess_exec(
                binary,
                "wake",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
                **kwargs,
            )
            await asyncio.wait_for(proc.communicate(), timeout=20)
            if proc.returncode == 0:
                log.info("muse.ai VM wake signal sent.")
            else:
                log.debug("muse-cli wake exited with code %s", proc.returncode)
        except Exception as exc:
            log.debug("muse-cli wake skipped: %s", exc)

    async def send(self, user_text: str) -> str:
        reply, _ = await self.send_with_meta(user_text)
        return reply

    async def send_with_meta(self, user_text: str) -> tuple[str, int]:
        binary = self._resolve_binary()
        if not binary:
            raise MuseBridgeError(
                f"'{self.cli_path}' is not installed. Run `pip install muse-cli` and "
                "`muse-cli auth export` to connect your personal muse.ai account."
            )

        cmd = [binary, "send", user_text, "--wait", str(self.timeout_seconds)]
        if self.session_id:
            cmd.extend(["--thread", self.session_id])

        log.info("Sending to muse.ai via muse-cli (%d chars)...", len(user_text))
        env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}

        last_err = ""
        kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
        for attempt in range(2):
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
                **kwargs,
            )
            try:
                stdout, stderr = await asyncio.wait_for(
                    proc.communicate(),
                    timeout=self.timeout_seconds + 15,
                )
            except asyncio.TimeoutError as exc:
                proc.kill()
                await proc.wait()
                raise MuseBridgeError(
                    f"muse-cli timed out after {self.timeout_seconds}s"
                ) from exc

            out_text = stdout.decode("utf-8", errors="replace").strip()
            err_text = stderr.decode("utf-8", errors="replace").strip()

            if proc.returncode == 0 and out_text:
                break

            last_err = err_text or out_text or f"exit code {proc.returncode}"
            if attempt == 0:
                log.warning("muse-cli attempt 1 failed (%s); waking VM and retrying...", last_err[:160])
                await self.warm_up()
                await asyncio.sleep(1.0)
        else:
            raise MuseBridgeError(f"muse-cli failed: {last_err}")

        # Parse JSON output (muse-cli prints JSON for all commands)
        try:
            data = json.loads(out_text)
        except json.JSONDecodeError:
            return out_text, 0

        seq = 0
        if isinstance(data, dict) and isinstance(data.get("reply"), dict):
            raw_seq = data["reply"].get("seq")
            if isinstance(raw_seq, int):
                seq = raw_seq

        reply = extract_reply_text(data)
        if not reply:
            log.warning("Could not find reply text key in muse-cli JSON: %s", out_text[:300])
            return out_text, seq
        return reply, seq

    async def fetch_messages_after(self, after_seq: int, limit: int = 8) -> list[dict[str, Any]]:
        if after_seq <= 0:
            return []
        binary = self._resolve_binary()
        if not binary:
            return []
        cmd = [binary, "history", "--limit", str(limit)]
        if self.session_id:
            cmd.extend(["--thread", self.session_id])

        env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
        kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
                **kwargs,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=15)
            if proc.returncode != 0:
                return []
            items = json.loads(stdout.decode("utf-8", errors="replace").strip() or "[]")
            if not isinstance(items, list):
                return []
            newer = [
                item
                for item in items
                if isinstance(item, dict)
                and item.get("role") == "assistant"
                and isinstance(item.get("seq"), int)
                and item["seq"] > after_seq
                and str(item.get("text") or "").strip()
            ]
            newer.sort(key=lambda m: int(m["seq"]))
            return newer
        except Exception as exc:
            log.debug("muse-cli history poll error: %s", exc)
            return []


class WebhookMuseBridge(MuseBridge):
    """Forwards user text to any custom HTTP endpoint connected to your Muse workflow."""

    name = "webhook"

    def __init__(
        self,
        url: str,
        token: str = "",
        session_id: str = "",
        timeout_seconds: int = 120,
    ) -> None:
        self.url = url
        self.token = token
        self.session_id = session_id
        self.timeout_seconds = timeout_seconds

    async def health_check(self) -> tuple[bool, str]:
        if not self.url:
            return False, "MUSE_WEBHOOK_URL is empty."
        return True, f"Webhook target configured: {self.url}"

    async def send(self, user_text: str) -> str:
        if not self.url:
            raise MuseBridgeError("MUSE_WEBHOOK_URL is not configured.")

        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"

        body: dict[str, Any] = {"text": user_text, "source": "jarvis"}
        if self.session_id:
            body["session_id"] = self.session_id

        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            resp = await client.post(self.url, json=body, headers=headers)
            resp.raise_for_status()

        content_type = resp.headers.get("content-type", "")
        if "json" in content_type.lower():
            reply = extract_reply_text(resp.json())
            if reply:
                return reply
        return resp.text.strip()


class MetaApiMuseBridge(MuseBridge):
    """Optional Meta Model API fallback (OpenAI-compatible /chat/completions)."""

    name = "meta_api"

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.meta.ai/v1",
        model: str = "muse-spark-1.3",
        timeout_seconds: int = 120,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_seconds = timeout_seconds
        self._history: list[dict[str, str]] = [
            {
                "role": "system",
                "content": (
                    "You are Jarvis, a concise voice assistant. Reply in natural spoken sentences "
                    "without markdown formatting or bullet symbols."
                ),
            }
        ]

    async def health_check(self) -> tuple[bool, str]:
        if not self.api_key:
            return False, "MODEL_API_KEY is empty."
        return True, f"Meta Model API configured ({self.model})"

    async def send(self, user_text: str) -> str:
        if not self.api_key:
            raise MuseBridgeError("MODEL_API_KEY is not configured.")

        self._history.append({"role": "user", "content": user_text})
        # Keep conversation window bounded
        if len(self._history) > 21:
            self._history = [self._history[0]] + self._history[-20:]

        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "messages": self._history,
            "max_tokens": 600,
        }

        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            resp = await client.post(url, json=payload, headers=headers)
            resp.raise_for_status()

        reply = extract_reply_text(resp.json())
        if reply:
            self._history.append({"role": "assistant", "content": reply})
        return reply


class EchoMuseBridge(MuseBridge):
    """Dry-run bridge for verifying wake-word, Gemini STT, and Gemini TTS locally."""

    name = "echo"

    async def send(self, user_text: str) -> str:
        return f"I heard you say: {user_text}"


def create_muse_bridge(settings: Settings) -> MuseBridge:
    backend = settings.muse_backend.lower()
    if backend == "muse_cli":
        return MuseCliBridge(
            cli_path=settings.muse_cli_path,
            session_id=settings.muse_session_id,
            timeout_seconds=settings.muse_timeout_seconds,
        )
    if backend == "webhook":
        return WebhookMuseBridge(
            url=settings.muse_webhook_url,
            token=settings.muse_webhook_token,
            session_id=settings.muse_session_id,
            timeout_seconds=settings.muse_timeout_seconds,
        )
    if backend == "meta_api":
        return MetaApiMuseBridge(
            api_key=settings.model_api_key,
            base_url=settings.muse_api_base_url,
            model=settings.muse_api_model,
            timeout_seconds=settings.muse_timeout_seconds,
        )
    if backend == "echo":
        return EchoMuseBridge()
    raise ValueError(
        f"Unknown MUSE_BACKEND='{settings.muse_backend}'. "
        "Expected one of: muse_cli, webhook, meta_api, echo."
    )
