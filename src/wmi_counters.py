"""
Cross-platform performance counters.
Windows: PowerShell Get-Counter.
macOS:   vm_stat + iostat.
"""

import subprocess
import json
import sys


def _creation_flags():
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def get_disk_performance() -> dict:
    """Get disk busy % and queue length via platform-specific tools."""
    result = {
        "disk_busy_percent": 0.0,
        "disk_queue_length": 0.0,
        "page_faults_sec": 0.0,
    }

    if sys.platform == "win32":
        result = _get_disk_performance_windows()
    elif sys.platform == "darwin":
        result = _get_disk_performance_macos()

    return result


def _get_disk_performance_windows() -> dict:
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
            **_creation_flags(),
        )
        if proc.returncode == 0 and proc.stdout.strip():
            data = json.loads(proc.stdout.strip())
            result["disk_busy_percent"] = min(data.get("disk_busy_percent", 0), 100.0)
            result["disk_queue_length"] = data.get("disk_queue_length", 0)
            result["page_faults_sec"] = data.get("page_faults_sec", 0)
    except Exception:
        pass
    return result


def _get_disk_performance_macos() -> dict:
    result = {
        "disk_busy_percent": 0.0,
        "disk_queue_length": 0.0,
        "page_faults_sec": 0.0,
    }

    # Page faults from vm_stat
    try:
        proc = subprocess.run(
            ["vm_stat"], capture_output=True, text=True, timeout=5)
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                if "Pageouts" in line:
                    # Parse "Pageouts:   12345."
                    val = line.split(":")[1].strip().rstrip(".")
                    result["page_faults_sec"] = float(val)
                    break
    except Exception:
        pass

    # Disk I/O from iostat (rough busy estimate)
    try:
        proc = subprocess.run(
            ["iostat", "-d", "-c", "2", "-w", "1"],
            capture_output=True, text=True, timeout=5)
        if proc.returncode == 0:
            lines = proc.stdout.strip().splitlines()
            # Use last data line for the most recent sample
            if len(lines) >= 2:
                parts = lines[-1].split()
                if len(parts) >= 3:
                    # KB/t  tps  MB/s — estimate busy from throughput
                    try:
                        mbps = float(parts[2])
                        # Rough estimate: 500 MB/s = 100% for SSD
                        result["disk_busy_percent"] = min(100.0, mbps / 500 * 100)
                    except (ValueError, IndexError):
                        pass
    except Exception:
        pass

    return result
