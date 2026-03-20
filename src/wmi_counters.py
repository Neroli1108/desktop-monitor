import subprocess
import json


def get_disk_performance() -> dict:
    """Get disk busy % and queue length via PowerShell performance counters."""
    result = {
        "disk_busy_percent": 0.0,
        "disk_queue_length": 0.0,
        "page_faults_sec": 0.0,
    }
    try:
        ps_cmd = """
        $disk = Get-Counter '\\PhysicalDisk(_Total)\\% Disk Time','\\PhysicalDisk(_Total)\\Current Disk Queue Length','\\Memory\\Page Faults/sec' -ErrorAction SilentlyContinue
        if ($disk) {
            $values = $disk.CounterSamples | ForEach-Object { $_.CookedValue }
            @{
                disk_busy_percent = [math]::Round($values[0], 2)
                disk_queue_length = [math]::Round($values[1], 2)
                page_faults_sec = [math]::Round($values[2], 2)
            } | ConvertTo-Json
        }
        """
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True, text=True, timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            data = json.loads(proc.stdout.strip())
            result["disk_busy_percent"] = min(data.get("disk_busy_percent", 0), 100.0)
            result["disk_queue_length"] = data.get("disk_queue_length", 0)
            result["page_faults_sec"] = data.get("page_faults_sec", 0)
    except Exception:
        pass
    return result
