# Convenience wrapper delegating to the unified startup script.
& (Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) "start_jarvis.ps1") -Background
