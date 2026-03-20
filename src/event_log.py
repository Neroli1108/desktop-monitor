import subprocess
import json
from datetime import datetime, timedelta


def get_power_events(hours_back: int = 24) -> list:
    """Pull sleep/wake/shutdown events from Windows Event Log."""
    events = []
    try:
        start_time = (datetime.now() - timedelta(hours=hours_back)).strftime("%Y-%m-%dT%H:%M:%S")
        # Event IDs: 1=sleep, 42=sleep reason, 107=resume from sleep,
        # 6005=startup, 6006=shutdown, 6008=unexpected shutdown
        ps_cmd = f"""
        $ids = @(1, 42, 107, 6005, 6006, 6008)
        Get-WinEvent -FilterHashtable @{{
            LogName='System'
            ID=$ids
            StartTime='{start_time}'
        }} -MaxEvents 50 -ErrorAction SilentlyContinue |
        ForEach-Object {{
            @{{
                TimeCreated = $_.TimeCreated.ToString('yyyy-MM-dd HH:mm:ss')
                Id = $_.Id
                Message = $_.Message.Substring(0, [Math]::Min(200, $_.Message.Length))
            }}
        }} | ConvertTo-Json -Depth 3
        """
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True, text=True, timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            data = json.loads(proc.stdout.strip())
            if isinstance(data, dict):
                data = [data]
            event_type_map = {
                1: "sleep", 42: "sleep_reason", 107: "resume",
                6005: "startup", 6006: "shutdown", 6008: "unexpected_shutdown"
            }
            for item in data:
                events.append({
                    "timestamp": item.get("TimeCreated", ""),
                    "event_type": event_type_map.get(item.get("Id", 0), "unknown"),
                    "description": item.get("Message", ""),
                })
    except Exception:
        pass
    return events
