import subprocess
import json
from datetime import datetime


def get_recently_run_tasks() -> list:
    """Query Windows Task Scheduler for tasks that ran recently."""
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
            creationflags=subprocess.CREATE_NO_WINDOW,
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


def get_idle_triggered_tasks() -> list:
    """Get tasks configured to run when system is idle."""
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
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            data = json.loads(proc.stdout.strip())
            if isinstance(data, dict):
                data = [data]
            tasks = data
    except Exception:
        pass
    return tasks
