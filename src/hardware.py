"""
Cross-platform hardware detection.
Windows: PowerShell + psutil.
macOS:   system_profiler + sysctl + psutil.
"""

import platform
import subprocess
import sys

import psutil


def _creation_flags():
    """Return subprocess creation flags to hide console windows on Windows."""
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def detect_disk_type() -> str:
    """Detect if the system drive is SSD or HDD."""
    if sys.platform == "win32":
        try:
            result = subprocess.run(
                ["powershell", "-Command",
                 "Get-PhysicalDisk | Select-Object MediaType | ConvertTo-Json"],
                capture_output=True, text=True, timeout=10,
                **_creation_flags(),
            )
            if result.returncode == 0:
                output = result.stdout.strip()
                if "SSD" in output:
                    return "SSD"
                elif "HDD" in output:
                    return "HDD"
                elif "NVMe" in output.upper() or "Unspecified" in output:
                    return "SSD (NVMe/Unspecified)"
        except Exception:
            pass
    elif sys.platform == "darwin":
        try:
            result = subprocess.run(
                ["system_profiler", "SPNVMeDataType", "SPSerialATADataType"],
                capture_output=True, text=True, timeout=10)
            if result.returncode == 0:
                output = result.stdout
                if "NVMe" in output:
                    return "SSD (NVMe)"
                elif "Solid State" in output or "SSD" in output:
                    return "SSD"
                elif "Rotational" in output:
                    return "HDD"
                return "SSD"  # Most modern Macs use SSD
        except Exception:
            pass
    return "Unknown"


def get_cpu_model() -> str:
    if sys.platform == "win32":
        try:
            result = subprocess.run(
                ["powershell", "-Command",
                 "(Get-CimInstance Win32_Processor).Name"],
                capture_output=True, text=True, timeout=10,
                **_creation_flags(),
            )
            if result.returncode == 0:
                return result.stdout.strip()
        except Exception:
            pass
    elif sys.platform == "darwin":
        try:
            result = subprocess.run(
                ["sysctl", "-n", "machdep.cpu.brand_string"],
                capture_output=True, text=True, timeout=5)
            if result.returncode == 0:
                return result.stdout.strip()
        except Exception:
            pass
    return platform.processor() or "Unknown"


def collect_hardware_info() -> dict:
    vm = psutil.virtual_memory()
    root = "C:\\" if sys.platform == "win32" else "/"
    disk = psutil.disk_usage(root)
    return {
        "cpu_model": get_cpu_model(),
        "cpu_cores_physical": psutil.cpu_count(logical=False) or 0,
        "cpu_cores_logical": psutil.cpu_count(logical=True) or 0,
        "ram_total_mb": round(vm.total / (1024 * 1024), 1),
        "disk_type": detect_disk_type(),
        "disk_total_gb": round(disk.total / (1024 ** 3), 1),
        "os_version": f"{platform.system()} {platform.version()}",
    }
