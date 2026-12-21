"""Pure-Python background & Windows Task Scheduler manager for Jarvis.

Works identically whether Jarvis is run from a git checkout or installed globally via pip/uv.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import time
from pathlib import Path

from jarvis.paths import get_app_dir

TASK_NAME = "JarvisVoiceAssistant"


def _pythonw_executable() -> str:
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        return str(exe)
    candidate = exe.with_name("pythonw.exe")
    if candidate.is_file():
        return str(candidate)
    return str(exe)


def _is_pid_running(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    try:
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong()
            if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return exit_code.value == STILL_ACTIVE
            return True
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        return False


def get_running_pid(app_dir: Path | None = None) -> int | None:
    d = app_dir or get_app_dir()
    pid_file = d / "jarvis.pid"
    if not pid_file.exists():
        return None
    try:
        raw = pid_file.read_text(encoding="utf-8").strip()
        if not raw.isdigit():
            return None
        pid = int(raw)
        return pid if _is_pid_running(pid) else None
    except OSError:
        return None


def _run_ps(script: str) -> subprocess.CompletedProcess[str]:
    kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
    return subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        **kwargs,
    )


def register_task(app_dir: Path | None = None) -> tuple[bool, str]:
    """Register (or update) Windows Task Scheduler task for the active app_dir."""
    if sys.platform != "win32":
        return False, "Windows Task Scheduler is only available on Windows."

    d = app_dir or get_app_dir()
    pyw = _pythonw_executable()
    env_file = d / ".env"
    log_file = d / "jarvis.log"
    args = f'-m jarvis.cli start --env "{env_file}" --log-file "{log_file}"'

    def _q(s: str) -> str:
        return s.replace("'", "''")

    ps = (
        f"$action = New-ScheduledTaskAction -Execute '{_q(pyw)}' "
        f"-Argument '{_q(args)}' -WorkingDirectory '{_q(str(d))}'; "
        "$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME; "
        "$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries "
        "-DontStopIfGoingOnBatteries -StartWhenAvailable "
        "-ExecutionTimeLimit (New-TimeSpan -Days 0) -RestartCount 3 "
        "-RestartInterval (New-TimeSpan -Minutes 1); "
        f"Register-ScheduledTask -TaskName '{TASK_NAME}' -Action $action "
        "-Trigger $trigger -Settings $settings -Force | Out-Null"
    )
    res = _run_ps(ps)
    if res.returncode != 0:
        return False, (res.stderr or res.stdout or "Failed to register task").strip()
    return True, f"Task '{TASK_NAME}' registered for {d}"


def unregister_task() -> tuple[bool, str]:
    if sys.platform != "win32":
        return False, "Only supported on Windows."
    ps = (
        f"if (Get-ScheduledTask -TaskName '{TASK_NAME}' -ErrorAction SilentlyContinue) "
        f"{{ Unregister-ScheduledTask -TaskName '{TASK_NAME}' -Confirm:$false; Write-Output 'removed' }}"
    )
    res = _run_ps(ps)
    if res.returncode != 0:
        return False, (res.stderr or res.stdout).strip()
    return True, "Auto-start removed."


def stop_background(app_dir: Path | None = None) -> tuple[bool, str]:
    d = app_dir or get_app_dir()
    stopped_any = False

    if sys.platform == "win32":
        _run_ps(
            f"$t = Get-ScheduledTask -TaskName '{TASK_NAME}' -ErrorAction SilentlyContinue; "
            "if ($t -and $t.State -eq 'Running') { Stop-ScheduledTask -TaskName $t.TaskName -ErrorAction SilentlyContinue }"
        )
        # Also stop any orphaned pythonw running jarvis so config reloads cleanly
        res = _run_ps(
            "Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe' OR Name='python.exe'\" "
            "| Where-Object { $_.CommandLine -match 'jarvis\\.cli|main\\.py' } "
            "| ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue; $_.ProcessId }"
        )
        if res.stdout.strip():
            stopped_any = True

    pid_file = d / "jarvis.pid"
    if pid_file.exists():
        try:
            pid_file.unlink()
        except OSError:
            pass

    return True, "Stopped running Jarvis." if stopped_any else "Jarvis was not running."


def start_background(app_dir: Path | None = None, restart: bool = True) -> tuple[bool, str]:
    """Start Jarvis detached via Windows Task Scheduler (survives terminal close)."""
    d = app_dir or get_app_dir()
    if restart:
        stop_background(d)

    if sys.platform != "win32":
        return False, "Background Task Scheduler launch is Windows-only; run `jarvis start`."

    ok, msg = register_task(d)
    if not ok:
        return False, msg

    res = _run_ps(f"Start-ScheduledTask -TaskName '{TASK_NAME}'")
    if res.returncode != 0:
        return False, (res.stderr or res.stdout or "Failed to start task").strip()

    for _ in range(12):
        pid = get_running_pid(d)
        if pid is not None:
            return True, f"Jarvis running independently in background (PID={pid})."
        time.sleep(0.35)

    return True, f"Task '{TASK_NAME}' triggered (check `jarvis status`)."


def get_status(app_dir: Path | None = None) -> tuple[int | None, str]:
    d = app_dir or get_app_dir()
    pid = get_running_pid(d)
    task_state = "Disabled"
    if sys.platform == "win32":
        res = _run_ps(
            f"$t = Get-ScheduledTask -TaskName '{TASK_NAME}' -ErrorAction SilentlyContinue; "
            "if ($t) { $t.State } else { 'Disabled' }"
        )
        if res.returncode == 0 and res.stdout.strip():
            task_state = res.stdout.strip().splitlines()[-1].strip()
    return pid, task_state
