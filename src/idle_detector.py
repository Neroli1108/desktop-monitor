"""
Cross-platform user idle detection.
Windows: Win32 GetLastInputInfo API.
macOS:   IOKit HIDIdleTime property.
"""

import sys
import subprocess
import time


class IdleDetector:
    """Detects user idle state via platform-specific APIs."""

    def __init__(self):
        self._platform = sys.platform
        if self._platform == "win32":
            import ctypes
            import ctypes.wintypes

            class LASTINPUTINFO(ctypes.Structure):
                _fields_ = [
                    ("cbSize", ctypes.wintypes.UINT),
                    ("dwTime", ctypes.wintypes.DWORD),
                ]

            self._lii = LASTINPUTINFO()
            self._lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
            self._GetLastInputInfo = ctypes.windll.user32.GetLastInputInfo
            self._GetTickCount = ctypes.windll.kernel32.GetTickCount
            self._byref = ctypes.byref

    def get_idle_duration_sec(self) -> float:
        if self._platform == "win32":
            self._GetLastInputInfo(self._byref(self._lii))
            millis = self._GetTickCount() - self._lii.dwTime
            return millis / 1000.0
        elif self._platform == "darwin":
            return self._macos_idle_seconds()
        else:
            # Linux/other: no idle detection, assume active
            return 0.0

    def is_idle(self, threshold_sec: float = 120.0) -> bool:
        return self.get_idle_duration_sec() >= threshold_sec

    @staticmethod
    def _macos_idle_seconds() -> float:
        """Get idle time on macOS via ioreg (IOKit HIDIdleTime)."""
        try:
            result = subprocess.run(
                ["ioreg", "-c", "IOHIDSystem", "-d", "4"],
                capture_output=True, text=True, timeout=5)
            if result.returncode == 0:
                for line in result.stdout.splitlines():
                    if "HIDIdleTime" in line and "=" in line:
                        # Value is in nanoseconds
                        val = line.split("=")[-1].strip()
                        return int(val) / 1_000_000_000.0
        except Exception:
            pass
        return 0.0
