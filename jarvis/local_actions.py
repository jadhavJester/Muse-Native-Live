"""Local Alexa-style Windows actions: YouTube, media, volume, apps, timers, and system info."""

from __future__ import annotations

import asyncio
import ctypes
import datetime
import json
import logging
import os
import re
import subprocess
import urllib.parse
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable

import httpx

from jarvis.config import Settings

log = logging.getLogger(__name__)

# Win32 virtual key codes for media & volume control
_VK_VOLUME_MUTE = 0xAD
_VK_VOLUME_DOWN = 0xAE
_VK_VOLUME_UP = 0xAF
_VK_MEDIA_NEXT = 0xB0
_VK_MEDIA_PREV = 0xB1
_VK_MEDIA_PLAY_PAUSE = 0xB3
_KEYEVENTF_KEYUP = 0x0002

_APP_TARGETS: dict[str, str] = {
    "chrome": "chrome",
    "google chrome": "chrome",
    "edge": "msedge",
    "microsoft edge": "msedge",
    "notepad": "notepad",
    "calculator": "calc",
    "calc": "calc",
    "paint": "mspaint",
    "vs code": "code",
    "vscode": "code",
    "visual studio code": "code",
    "terminal": "wt",
    "windows terminal": "wt",
    "cmd": "cmd",
    "command prompt": "cmd",
    "powershell": "powershell",
    "explorer": "explorer",
    "file explorer": "explorer",
    "task manager": "taskmgr",
    "spotify": "spotify:",
    "discord": "discord:",
    "whatsapp": "whatsapp:",
    "youtube": "https://www.youtube.com",
    "gmail": "https://mail.google.com",
    "github": "https://github.com",
    "settings": "ms-settings:",
    "windows settings": "ms-settings:",
    "bluetooth": "ms-settings:bluetooth",
    "bluetooth settings": "ms-settings:bluetooth",
    "wifi": "ms-settings:network-wifi",
    "wi-fi": "ms-settings:network-wifi",
    "wifi settings": "ms-settings:network-wifi",
    "sound settings": "ms-settings:sound",
    "display settings": "ms-settings:display",
    "downloads": str(Path.home() / "Downloads"),
    "desktop": str(Path.home() / "Desktop"),
    "documents": str(Path.home() / "Documents"),
}

_LOCAL_HINT_WORDS = re.compile(
    r"\b(play|pause|resume|next|previous|skip|volume|mute|unmute|louder|quieter|softer|"
    r"open|launch|start|close|youtube|spotify|google|search|timer|alarm|countdown|"
    r"time|date|day|battery|charge|screenshot|lock|bluetooth|wifi|wi-fi|settings)\b",
    re.IGNORECASE,
)


def _press_vk(vk: int, count: int = 1) -> None:
    user32 = ctypes.windll.user32
    for _ in range(max(1, count)):
        user32.keybd_event(vk, 0, 0, 0)
        user32.keybd_event(vk, 0, _KEYEVENTF_KEYUP, 0)


def _set_volume_percent(percent: int) -> None:
    pct = max(0, min(100, int(percent)))
    # Windows steps volume in 2% increments (50 steps full range)
    _press_vk(_VK_VOLUME_DOWN, 50)
    if pct > 0:
        _press_vk(_VK_VOLUME_UP, round(pct / 2))


async def _find_youtube_video_url(query: str) -> str:
    encoded = urllib.parse.quote_plus(query)
    search_url = f"https://www.youtube.com/results?search_query={encoded}"
    try:
        async with httpx.AsyncClient(
            timeout=5.0,
            follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
        ) as client:
            resp = await client.get(search_url)
            if resp.status_code == 200:
                match = re.search(r'"videoId":"([a-zA-Z0-9_-]{11})"', resp.text)
                if match:
                    vid = match.group(1)
                    return f"https://www.youtube.com/watch?v={vid}&autoplay=1"
    except Exception as exc:
        log.debug("YouTube video lookup fell back to search page: %s", exc)
    return search_url


def _open_target(target: str) -> None:
    if target.startswith(("http://", "https://")):
        webbrowser.open(target)
        return
    if target.endswith(":") or ":" in target and not Path(target).drive:
        os.startfile(target)  # noqa: S606 - trusted URI schemes like ms-settings:, spotify:
        return
    if Path(target).exists():
        os.startfile(target)  # noqa: S606
        return
    subprocess.Popen(  # noqa: S603
        ["cmd", "/c", "start", "", target],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )


def _parse_duration_seconds(text: str) -> tuple[int, str] | None:
    """Parse durations like '5 minutes', '30 seconds', '1 hour 15 minutes'."""
    total = 0
    labels: list[str] = []
    for num_str, unit in re.findall(
        r"(\d+)\s*(hours?|hrs?|hr|minutes?|mins?|min|seconds?|secs?|sec)\b",
        text,
        re.IGNORECASE,
    ):
        val = int(num_str)
        u = unit.lower()
        if u.startswith("h"):
            total += val * 3600
            labels.append(f"{val} hour" + ("s" if val != 1 else ""))
        elif u.startswith("m"):
            total += val * 60
            labels.append(f"{val} minute" + ("s" if val != 1 else ""))
        else:
            total += val
            labels.append(f"{val} second" + ("s" if val != 1 else ""))
    if total <= 0:
        return None
    return total, " and ".join(labels)


@dataclass
class ActionResult:
    handled: bool
    reply: str = ""


class TimerManager:
    """Manages background Alexa-style countdown timers."""

    def __init__(self, on_fire: Callable[[str], Awaitable[None]] | None = None) -> None:
        self.on_fire = on_fire
        self._tasks: list[tuple[str, asyncio.Task[None]]] = []

    def active_count(self) -> int:
        self._tasks = [(lbl, t) for lbl, t in self._tasks if not t.done()]
        return len(self._tasks)

    def start_timer(self, seconds: int, label: str) -> None:
        async def _runner() -> None:
            try:
                await asyncio.sleep(seconds)
                if self.on_fire is not None:
                    await self.on_fire(f"Sir, your {label} timer is up.")
            except asyncio.CancelledError:
                pass

        task = asyncio.create_task(_runner(), name=f"jarvis-timer-{label}")
        self._tasks.append((label, task))

    def cancel_all(self) -> int:
        count = 0
        for _, t in self._tasks:
            if not t.done():
                t.cancel()
                count += 1
        self._tasks.clear()
        return count


class LocalActionRouter:
    """Handles Alexa-style local Windows commands before falling back to Muse."""

    def __init__(
        self,
        settings: Settings,
        timers: TimerManager | None = None,
    ) -> None:
        self.settings = settings
        self.timers = timers or TimerManager()
        self._client = None

    async def try_handle(self, text: str) -> ActionResult:
        cleaned = (text or "").strip()
        if not cleaned:
            return ActionResult(False)

        # 1. Fast deterministic regex routing (0 ms)
        res = await self._match_direct(cleaned)
        if res.handled:
            return res

        # 2. If the phrase looks like a local device/media request in natural wording,
        #    let Gemini extract a structured local action. Otherwise go straight to Muse.
        if len(cleaned.split()) <= 14 and _LOCAL_HINT_WORDS.search(cleaned):
            intent = await self._classify_natural_action(cleaned)
            if intent:
                return await self._execute_structured(intent)

        return ActionResult(False)

    async def _match_direct(self, text: str) -> ActionResult:
        low = re.sub(r"[.!?]+$", "", text.strip()).lower().strip()

        # --- Time & Date ---
        if re.fullmatch(r"(?:what(?:'s| is)? (?:the )?)?(?:current )?time(?: is it)?(?: right now| now)?", low):
            now = datetime.datetime.now().strftime("%I:%M %p").lstrip("0")
            return ActionResult(True, f"It's {now}, sir.")
        if re.fullmatch(r"(?:what(?:'s| is)? )?(?:today'?s |the )?(?:date|day)(?: today| is it)?", low):
            today = datetime.datetime.now().strftime("%A, %B %d, %Y").replace(" 0", " ")
            return ActionResult(True, f"Today is {today}, sir.")

        # --- Battery ---
        if "battery" in low and len(low.split()) <= 7:
            return ActionResult(True, self._get_battery_status())

        # --- Timers ---
        if re.search(r"\b(cancel|clear|stop)\b.*\btimers?\b", low):
            n = self.timers.cancel_all()
            return ActionResult(True, f"Cancelled {n} timer{'s' if n != 1 else ''}, sir." if n else "You have no active timers, sir.")

        if "timer" in low or low.startswith(("remind me in ", "countdown ")):
            parsed = _parse_duration_seconds(low)
            if parsed is not None:
                secs, label = parsed
                self.timers.start_timer(secs, label)
                return ActionResult(True, f"Timer set for {label}, sir.")

        # --- YouTube / Spotify Play ---
        m = re.match(r"^(?:can you |please )?play\s+(.+?)\s+on\s+(youtube|spotify)$", low)
        if m:
            query, platform = m.group(1).strip(), m.group(2)
            if platform == "youtube":
                url = await _find_youtube_video_url(query)
                await asyncio.to_thread(_open_target, url)
                return ActionResult(True, f"Playing {query} on YouTube, sir.")
            encoded = urllib.parse.quote(query)
            await asyncio.to_thread(_open_target, f"spotify:search:{encoded}")
            return ActionResult(True, f"Opening {query} on Spotify, sir.")

        m_yt = re.match(r"^(?:can you |please )?play\s+(.+)$", low)
        if m_yt and low not in {"play", "play music", "play media"}:
            query = m_yt.group(1).strip()
            # Default "play <song/video>" to YouTube just like a smart display
            url = await _find_youtube_video_url(query)
            await asyncio.to_thread(_open_target, url)
            return ActionResult(True, f"Playing {query} on YouTube, sir.")

        # --- Media controls ---
        if low in {"pause", "pause music", "pause video", "pause media", "resume", "resume music", "play", "play music"}:
            await asyncio.to_thread(_press_vk, _VK_MEDIA_PLAY_PAUSE, 1)
            return ActionResult(True, "Done, sir.")
        if low in {"next", "next song", "next track", "skip", "skip song", "skip track"}:
            await asyncio.to_thread(_press_vk, _VK_MEDIA_NEXT, 1)
            return ActionResult(True, "Skipping to the next track.")
        if low in {"previous", "previous song", "previous track", "go back"}:
            await asyncio.to_thread(_press_vk, _VK_MEDIA_PREV, 1)
            return ActionResult(True, "Going back to the previous track.")

        # --- Volume controls ---
        m_vol = re.match(r"^(?:set |change )?volume (?:to )?(\d{1,3})\s*%?$", low)
        if m_vol:
            pct = max(0, min(100, int(m_vol.group(1))))
            await asyncio.to_thread(_set_volume_percent, pct)
            return ActionResult(True, f"Volume set to {pct} percent, sir.")
        if low in {"mute", "mute volume", "mute sound", "unmute", "unmute volume"}:
            await asyncio.to_thread(_press_vk, _VK_VOLUME_MUTE, 1)
            return ActionResult(True, "Toggled mute, sir.")
        if low in {"volume up", "turn up the volume", "louder", "increase volume"}:
            await asyncio.to_thread(_press_vk, _VK_VOLUME_UP, 5)
            return ActionResult(True, "Turned the volume up.")
        if low in {"volume down", "turn down the volume", "quieter", "softer", "decrease volume"}:
            await asyncio.to_thread(_press_vk, _VK_VOLUME_DOWN, 5)
            return ActionResult(True, "Turned the volume down.")

        # --- Google Search ---
        m_g = re.match(r"^(?:search google for|google|search for)\s+(.+)$", low)
        if m_g:
            q = m_g.group(1).strip()
            await asyncio.to_thread(_open_target, f"https://www.google.com/search?q={urllib.parse.quote_plus(q)}")
            return ActionResult(True, f"Searching Google for {q}.")

        # --- Open App / Settings / Website ---
        m_open = re.match(r"^(?:open|launch|start)\s+(.+)$", low)
        if m_open:
            target_name = m_open.group(1).strip()
            if target_name in _APP_TARGETS:
                await asyncio.to_thread(_open_target, _APP_TARGETS[target_name])
                return ActionResult(True, f"Opening {target_name}, sir.")
            if "." in target_name and " " not in target_name:
                url = target_name if target_name.startswith("http") else f"https://{target_name}"
                await asyncio.to_thread(_open_target, url)
                return ActionResult(True, f"Opening {target_name}.")

        # --- Screenshot / Lock ---
        if low in {"take a screenshot", "screenshot", "capture screen"}:
            shot_path = Path.home() / "Pictures" / f"jarvis_screenshot_{datetime.datetime.now():%Y%m%d_%H%M%S}.png"
            await asyncio.to_thread(self._take_screenshot, shot_path)
            return ActionResult(True, f"Screenshot saved to Pictures, sir.")
        if low in {"lock screen", "lock my pc", "lock my laptop", "lock computer"}:
            await asyncio.to_thread(ctypes.windll.user32.LockWorkStation)
            return ActionResult(True, "Locking your laptop, sir.")

        return ActionResult(False)

    def _get_battery_status(self) -> str:
        class SYSTEM_POWER_STATUS(ctypes.Structure):
            _fields_ = [
                ("ACLineStatus", ctypes.c_byte),
                ("BatteryFlag", ctypes.c_byte),
                ("BatteryLifePercent", ctypes.c_byte),
                ("SystemStatusFlag", ctypes.c_byte),
                ("BatteryLifeTime", ctypes.c_ulong),
                ("BatteryFullLifeTime", ctypes.c_ulong),
            ]

        status = SYSTEM_POWER_STATUS()
        if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
            return "I couldn't read the battery level, sir."
        pct = status.BatteryLifePercent
        plugged = "plugged in" if status.ACLineStatus == 1 else "on battery"
        if pct == 255:
            return f"Your system is {plugged}, sir."
        return f"Battery is at {pct} percent and {plugged}, sir."

    def _take_screenshot(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        ps = (
            "Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
            "$b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds; "
            "$bmp = New-Object System.Drawing.Bitmap $b.Width,$b.Height; "
            "$g = [System.Drawing.Graphics]::FromImage($bmp); "
            "$g.CopyFromScreen($b.Location,[System.Drawing.Point]::Empty,$b.Size); "
            f"$bmp.Save('{str(path).replace(chr(39), chr(39)*2)}',[System.Drawing.Imaging.ImageFormat]::Png); "
            "$g.Dispose(); $bmp.Dispose()"
        )
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )

    async def _classify_natural_action(self, text: str) -> dict | None:
        if not self.settings.gemini_api_key or self.settings.gemini_api_key == "your_gemini_api_key_here":
            return None
        from google import genai
        from google.genai import types

        if self._client is None:
            self._client = genai.Client(
                api_key=self.settings.gemini_api_key,
                http_options={"api_version": "v1beta"},
            )

        prompt = (
            "Classify if this user command is a local Windows/Alexa device action or NOT.\n"
            "Allowed actions (return JSON only):\n"
            '- {"action":"youtube","query":"..."}\n'
            '- {"action":"spotify","query":"..."}\n'
            '- {"action":"google","query":"..."}\n'
            '- {"action":"open_app","target":"chrome|edge|notepad|calculator|vs code|terminal|spotify|discord|whatsapp|settings|bluetooth|wifi|downloads|desktop"}\n'
            '- {"action":"media","cmd":"play_pause|next|prev|mute|vol_up|vol_down"}\n'
            '- {"action":"volume","percent":0-100}\n'
            '- {"action":"timer","seconds":N,"label":"..."}\n'
            '- {"action":"none"}  (use this for emails, DMs, scripts, research, coding, general questions, or anything for Muse)\n'
            f"User: {text!r}"
        )
        try:
            resp = await asyncio.wait_for(
                self._client.aio.models.generate_content(
                    model=self.settings.gemini_intent_model,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        temperature=0.0,
                        max_output_tokens=80,
                        response_mime_type="application/json",
                    ),
                ),
                timeout=2.5,
            )
            data = json.loads((getattr(resp, "text", "") or "{}").strip())
            if isinstance(data, dict) and data.get("action") not in (None, "none"):
                return data
        except Exception as exc:
            log.debug("Natural local-action classifier skipped: %s", exc)
        return None

    async def _execute_structured(self, intent: dict) -> ActionResult:
        act = str(intent.get("action", "")).lower()
        if act == "youtube" and intent.get("query"):
            q = str(intent["query"]).strip()
            url = await _find_youtube_video_url(q)
            await asyncio.to_thread(_open_target, url)
            return ActionResult(True, f"Playing {q} on YouTube, sir.")
        if act == "spotify" and intent.get("query"):
            q = str(intent["query"]).strip()
            await asyncio.to_thread(_open_target, f"spotify:search:{urllib.parse.quote(q)}")
            return ActionResult(True, f"Opening {q} on Spotify, sir.")
        if act == "google" and intent.get("query"):
            q = str(intent["query"]).strip()
            await asyncio.to_thread(_open_target, f"https://www.google.com/search?q={urllib.parse.quote_plus(q)}")
            return ActionResult(True, f"Searching Google for {q}.")
        if act == "open_app" and intent.get("target"):
            t = str(intent["target"]).lower().strip()
            if t in _APP_TARGETS:
                await asyncio.to_thread(_open_target, _APP_TARGETS[t])
                return ActionResult(True, f"Opening {t}, sir.")
        if act == "media":
            cmd = str(intent.get("cmd", "")).lower()
            vk_map = {
                "play_pause": (_VK_MEDIA_PLAY_PAUSE, 1, "Done, sir."),
                "next": (_VK_MEDIA_NEXT, 1, "Skipping to the next track."),
                "prev": (_VK_MEDIA_PREV, 1, "Going back to the previous track."),
                "mute": (_VK_VOLUME_MUTE, 1, "Toggled mute, sir."),
                "vol_up": (_VK_VOLUME_UP, 5, "Turned the volume up."),
                "vol_down": (_VK_VOLUME_DOWN, 5, "Turned the volume down."),
            }
            if cmd in vk_map:
                vk, count, msg = vk_map[cmd]
                await asyncio.to_thread(_press_vk, vk, count)
                return ActionResult(True, msg)
        if act == "volume" and intent.get("percent") is not None:
            pct = max(0, min(100, int(intent["percent"])))
            await asyncio.to_thread(_set_volume_percent, pct)
            return ActionResult(True, f"Volume set to {pct} percent, sir.")
        if act == "timer" and intent.get("seconds"):
            secs = max(1, int(intent["seconds"]))
            label = str(intent.get("label") or f"{secs} seconds")
            self.timers.start_timer(secs, label)
            return ActionResult(True, f"Timer set for {label}, sir.")
        return ActionResult(False)
