"""
Cross-platform power event log queries.
Windows: PowerShell Get-WinEvent.
macOS:   `log show` with power predicates.
"""

import subprocess
import json
import sys
from datetime import datetime, timedelta


def _creation_flags():
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def get_power_events(hours_back: int = 24) -> list:
    """Pull sleep/wake/shutdown events from OS event logs."""
    if sys.platform == "win32":
        return _get_power_events_windows(hours_back)
    elif sys.platform == "darwin":
        return _get_power_events_macos(hours_back)
    return []


def _get_power_events_windows(hours_back: int) -> list:
    events = []
    try:
        start_time = (datetime.now() - timedelta(hours=hours_back)).strftime("%Y-%m-%dT%H:%M:%S")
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
            **_creation_flags(),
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


def _get_power_events_macos(hours_back: int) -> list:
    events = []
    try:
        start_time = (datetime.now() - timedelta(hours=hours_back)).strftime("%Y-%m-%d %H:%M:%S")
        proc = subprocess.run(
            ["pmset", "-g", "log"],
            capture_output=True, text=True, timeout=15)
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                # Parse pmset log lines for sleep/wake events
                line_lower = line.lower()
                event_type = None
                if "sleep" in line_lower and "entering" in line_lower:
                    event_type = "sleep"
                elif "wake" in line_lower and ("darkwake" not in line_lower):
                    event_type = "resume"
                elif "shutdown" in line_lower:
                    event_type = "shutdown"

                if event_type:
                    # Try to extract timestamp from line
                    ts = _extract_pmset_timestamp(line)
                    if ts:
                        events.append({
                            "timestamp": ts,
                            "event_type": event_type,
                            "description": line.strip()[:200],
                        })
    except Exception:
        pass

    # Limit to most recent 50
    return events[-50:]


def _extract_pmset_timestamp(line: str) -> str:
    """Try to extract a timestamp from a pmset log line."""
    # pmset log format: "2025-03-18 14:30:00 ±0000 ..."
    try:
        parts = line.strip().split()
        if len(parts) >= 2:
            date_str = f"{parts[0]} {parts[1]}"
            # Validate it looks like a date
            datetime.strptime(date_str, "%Y-%m-%d %H:%M:%S")
            return date_str
    except (ValueError, IndexError):
        pass
    return ""
