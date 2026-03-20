import ctypes
import ctypes.wintypes


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.wintypes.UINT),
        ("dwTime", ctypes.wintypes.DWORD),
    ]


class IdleDetector:
    """Detects user idle state via Win32 GetLastInputInfo API."""

    def __init__(self):
        self._last_input_info = LASTINPUTINFO()
        self._last_input_info.cbSize = ctypes.sizeof(LASTINPUTINFO)

    def get_idle_duration_sec(self) -> float:
        ctypes.windll.user32.GetLastInputInfo(ctypes.byref(self._last_input_info))
        millis = ctypes.windll.kernel32.GetTickCount() - self._last_input_info.dwTime
        return millis / 1000.0

    def is_idle(self, threshold_sec: float = 120.0) -> bool:
        return self.get_idle_duration_sec() >= threshold_sec
