"""
Cross-platform scheduled task queries.
Windows: PowerShell Get-ScheduledTask.
macOS:   launchctl list + plist parsing.
"""

import subprocess
import json
import sys
from datetime import datetime


def _creation_flags():
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def get_recently_run_tasks() -> list:
    """Query OS for tasks that ran recently."""
    if sys.platform == "win32":
        return _get_recently_run_tasks_windows()
    elif sys.platform == "darwin":
        return _get_recently_run_tasks_macos()
    return []


def _get_recently_run_tasks_windows() -> list:
    tasks = []
    try:
        ps_cmd = """
        Get-ScheduledTask | Where-Object { $_.State -ne 'Disabled' } |
        ForEach-Object {
            $info = $_ | Get-ScheduledTaskInfo -ErrorAction SilentlyContinue
            if ($info -and $info.LastRunTime -gt (Get-Date).AddHours(-1)) {
                @{
                    TaskName = $_.TaskName
                    TaskPath = $_.TaskPath
                    LastRun = $info.LastRunTime.ToString('yyyy-MM-dd HH:mm:ss')
                    ResultCode = $info.LastTaskResult
                    Status = $_.State.ToString()
                }
            }
        } | ConvertTo-Json -Depth 3
        """
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True, text=True, timeout=30,
            **_creation_flags(),
        )
        if proc.returncode == 0 and proc.stdout.strip():
            data = json.loads(proc.stdout.strip())
            if isinstance(data, dict):
                data = [data]
            for item in data:
                tasks.append({
                    "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "task_name": item.get("TaskName", ""),
                    "task_path": item.get("TaskPath", ""),
                    "last_run": item.get("LastRun", ""),
                    "result_code": item.get("ResultCode", 0),
                    "status": item.get("Status", ""),
                })
    except Exception:
        pass
    return tasks


def _get_recently_run_tasks_macos() -> list:
    """Get running launch daemons/agents via launchctl."""
    tasks = []
    try:
        proc = subprocess.run(
            ["launchctl", "list"],
            capture_output=True, text=True, timeout=10)
        if proc.returncode == 0:
            for line in proc.stdout.splitlines()[1:]:  # Skip header
                parts = line.split("\t")
                if len(parts) >= 3:
                    pid_str = parts[0].strip()
                    status = parts[1].strip()
                    label = parts[2].strip()
                    # Only include items with a running PID
                    if pid_str != "-" and pid_str.isdigit():
                        tasks.append({
                            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                            "task_name": label,
                            "task_path": "",
                            "last_run": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                            "result_code": int(status) if status.lstrip("-").isdigit() else 0,
                            "status": "Running",
                        })
    except Exception:
        pass
    return tasks


def get_idle_triggered_tasks() -> list:
    """Get tasks configured to run when system is idle."""
    if sys.platform == "win32":
        return _get_idle_triggered_tasks_windows()
    # macOS launch daemons don't have an idle trigger concept
    return []


def _get_idle_triggered_tasks_windows() -> list:
    tasks = []
    try:
        ps_cmd = """
        Get-ScheduledTask | Where-Object {
            $_.Settings.IdleSettings.StopOnIdleEnd -ne $null -or
            $_.Triggers | Where-Object { $_.CimClass.CimClassName -eq 'MSFT_TaskIdleTrigger' }
        } | ForEach-Object {
            @{
                TaskName = $_.TaskName
                TaskPath = $_.TaskPath
                State = $_.State.ToString()
            }
        } | ConvertTo-Json -Depth 3
        """
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True, text=True, timeout=30,
            **_creation_flags(),
        )
        if proc.returncode == 0 and proc.stdout.strip():
            data = json.loads(proc.stdout.strip())
            if isinstance(data, dict):
                data = [data]
            tasks = data
    except Exception:
        pass
    return tasks
