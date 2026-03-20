import platform
import subprocess
import psutil


def detect_disk_type() -> str:
    """Detect if the system drive is SSD or HDD using PowerShell."""
    try:
        result = subprocess.run(
            ["powershell", "-Command",
             "Get-PhysicalDisk | Select-Object MediaType | ConvertTo-Json"],
            capture_output=True, text=True, timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW,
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
    return "Unknown"


def get_cpu_model() -> str:
    try:
        result = subprocess.run(
            ["powershell", "-Command",
             "(Get-CimInstance Win32_Processor).Name"],
            capture_output=True, text=True, timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except Exception:
        pass
    return platform.processor() or "Unknown"


def collect_hardware_info() -> dict:
    vm = psutil.virtual_memory()
    disk = psutil.disk_usage("C:\\")
    return {
        "cpu_model": get_cpu_model(),
        "cpu_cores_physical": psutil.cpu_count(logical=False) or 0,
        "cpu_cores_logical": psutil.cpu_count(logical=True) or 0,
        "ram_total_mb": round(vm.total / (1024 * 1024), 1),
        "disk_type": detect_disk_type(),
        "disk_total_gb": round(disk.total / (1024 ** 3), 1),
        "os_version": f"{platform.system()} {platform.version()}",
    }
