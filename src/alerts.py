"""
Real-time alert detection.
Checks each snapshot against configurable thresholds and logs alerts.
"""

import logging
from datetime import datetime
from collections import defaultdict

from .config import Config

logger = logging.getLogger("desktop-monitor")


class AlertDetector:
    def __init__(self, config: Config, storage):
        self.config = config
        self.storage = storage
        # Track state across snapshots for duration-based alerts
        self._cpu_hog_start = {}       # pid -> first_seen_timestamp
        self._memory_history = {}       # pid -> list of (timestamp, rss_mb)
        self._hung_process_start = {}   # pid -> first_seen_timestamp
        self._prev_system_cpu = None

    def check(self, sys_data: dict, processes: list):
        """Run all alert checks against current snapshot."""
        ts = sys_data["timestamp"]

        self._check_system_ram(ts, sys_data)
        self._check_disk_thrash(ts, sys_data)
        self._check_idle_wake_spike(ts, sys_data)

        for p in processes:
            self._check_cpu_hog(ts, p)
            self._check_memory_hog(ts, p)
            self._check_memory_leak(ts, p)
            self._check_runaway_threads(ts, p)
            self._check_hung_process(ts, p)

        # Cleanup stale tracking for dead processes
        active_pids = {p["pid"] for p in processes}
        for tracker in [self._cpu_hog_start, self._memory_history,
                        self._hung_process_start]:
            dead = [pid for pid in tracker if pid not in active_pids]
            for pid in dead:
                del tracker[pid]

        self._prev_system_cpu = sys_data["cpu_percent"]

    def _emit(self, alert_type: str, severity: str, pid: int,
              process_name: str, description: str,
              metric_value: float, threshold: float):
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.storage.insert_alert({
            "timestamp": ts,
            "alert_type": alert_type,
            "severity": severity,
            "pid": pid,
            "process_name": process_name,
            "description": description,
            "metric_value": metric_value,
            "threshold": threshold,
        })
        logger.info("ALERT [%s] %s: %s (%.1f > %.1f)",
                     severity, alert_type, process_name, metric_value, threshold)

    def _check_cpu_hog(self, ts: str, proc: dict):
        threshold = self.config.get("alert_cpu_hog_percent")
        duration = self.config.get("alert_cpu_hog_duration_sec")
        pid = proc["pid"]

        if proc["cpu_percent"] > threshold:
            if pid not in self._cpu_hog_start:
                self._cpu_hog_start[pid] = ts
            else:
                start = datetime.strptime(self._cpu_hog_start[pid], "%Y-%m-%d %H:%M:%S")
                now = datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")
                if (now - start).total_seconds() >= duration:
                    self._emit(
                        "cpu_hog", "warning", pid, proc["name"],
                        f"{proc['name']} (PID {pid}) using {proc['cpu_percent']:.1f}% CPU "
                        f"for over {duration}s",
                        proc["cpu_percent"], threshold
                    )
                    self._cpu_hog_start[pid] = ts  # Reset to avoid spam
        else:
            self._cpu_hog_start.pop(pid, None)

    def _check_memory_hog(self, ts: str, proc: dict):
        threshold_mb = self.config.get("alert_memory_hog_mb")
        if proc["memory_rss_mb"] > threshold_mb:
            self._emit(
                "memory_hog", "warning", proc["pid"], proc["name"],
                f"{proc['name']} (PID {proc['pid']}) using "
                f"{proc['memory_rss_mb']:.0f} MB RAM",
                proc["memory_rss_mb"], threshold_mb
            )

    def _check_memory_leak(self, ts: str, proc: dict):
        pid = proc["pid"]
        growth_threshold = self.config.get("alert_memory_leak_growth_mb")
        window_min = self.config.get("alert_memory_leak_window_min")

        if pid not in self._memory_history:
            self._memory_history[pid] = []

        self._memory_history[pid].append((ts, proc["memory_rss_mb"]))

        # Keep only entries within the window
        history = self._memory_history[pid]
        if len(history) > 2:
            first_time = datetime.strptime(history[0][0], "%Y-%m-%d %H:%M:%S")
            last_time = datetime.strptime(history[-1][0], "%Y-%m-%d %H:%M:%S")
            window_sec = (last_time - first_time).total_seconds()

            if window_sec >= window_min * 60:
                growth = history[-1][1] - history[0][1]
                if growth >= growth_threshold:
                    self._emit(
                        "memory_leak_suspect", "warning", pid, proc["name"],
                        f"{proc['name']} (PID {pid}) RSS grew by "
                        f"{growth:.0f} MB over {window_sec/60:.0f} minutes "
                        f"({history[0][1]:.0f} -> {history[-1][1]:.0f} MB)",
                        growth, growth_threshold
                    )
                # Reset window after check
                self._memory_history[pid] = [history[-1]]

    def _check_runaway_threads(self, ts: str, proc: dict):
        threshold = self.config.get("alert_runaway_threads")
        if proc["thread_count"] > threshold:
            self._emit(
                "runaway_threads", "info", proc["pid"], proc["name"],
                f"{proc['name']} (PID {proc['pid']}) has "
                f"{proc['thread_count']} threads",
                proc["thread_count"], threshold
            )

    def _check_hung_process(self, ts: str, proc: dict):
        duration_min = self.config.get("alert_hung_process_min")
        pid = proc["pid"]

        if proc["status"] in ("stopped", "zombie"):
            if pid not in self._hung_process_start:
                self._hung_process_start[pid] = ts
            else:
                start = datetime.strptime(self._hung_process_start[pid], "%Y-%m-%d %H:%M:%S")
                now = datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")
                if (now - start).total_seconds() >= duration_min * 60:
                    self._emit(
                        "hung_process", "warning", pid, proc["name"],
                        f"{proc['name']} (PID {pid}) has been in "
                        f"'{proc['status']}' state for over {duration_min} minutes",
                        (now - start).total_seconds() / 60, duration_min
                    )
                    self._hung_process_start[pid] = ts
        else:
            self._hung_process_start.pop(pid, None)

    def _check_system_ram(self, ts: str, sys_data: dict):
        threshold = self.config.get("alert_ram_system_percent")
        if sys_data["ram_percent"] >= threshold:
            self._emit(
                "system_ram_critical", "critical", 0, "SYSTEM",
                f"System RAM at {sys_data['ram_percent']:.1f}% "
                f"({sys_data['ram_used_mb']:.0f}/{sys_data['ram_total_mb']:.0f} MB)",
                sys_data["ram_percent"], threshold
            )

    def _check_disk_thrash(self, ts: str, sys_data: dict):
        threshold_bps = self.config.get("alert_disk_thrash_mbps") * 1024 * 1024
        total_io = sys_data["disk_read_bytes_sec"] + sys_data["disk_write_bytes_sec"]
        if total_io > threshold_bps:
            self._emit(
                "disk_thrash", "warning", 0, "SYSTEM",
                f"Disk I/O at {total_io/(1024*1024):.1f} MB/s "
                f"(read: {sys_data['disk_read_bytes_sec']/(1024*1024):.1f}, "
                f"write: {sys_data['disk_write_bytes_sec']/(1024*1024):.1f})",
                total_io / (1024 * 1024),
                self.config.get("alert_disk_thrash_mbps")
            )

    def _check_idle_wake_spike(self, ts: str, sys_data: dict):
        """Detect CPU spike when user is idle (background tasks activating)."""
        if self._prev_system_cpu is None:
            return
        low = self.config.get("alert_idle_wake_cpu_low")
        high = self.config.get("alert_idle_wake_cpu_high")
        if (sys_data["is_user_idle"] and
                self._prev_system_cpu < low and
                sys_data["cpu_percent"] > high):
            self._emit(
                "idle_wake_spike", "warning", 0, "SYSTEM",
                f"CPU jumped from {self._prev_system_cpu:.1f}% to "
                f"{sys_data['cpu_percent']:.1f}% during idle period",
                sys_data["cpu_percent"], high
            )
