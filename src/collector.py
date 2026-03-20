"""
Background data collector daemon.
Samples system and per-process metrics at regular intervals.
"""

import time
import signal
import sys
import os
import logging
from datetime import datetime
from pathlib import Path

import psutil

from .config import Config
from .storage import Storage
from .idle_detector import IdleDetector
from .wmi_counters import get_disk_performance
from .hardware import collect_hardware_info
from .alerts import AlertDetector
from .scheduled_tasks import get_recently_run_tasks
from .event_log import get_power_events

logger = logging.getLogger("desktop-monitor")

PID_FILE = Path(__file__).parent.parent / "data" / "monitor.pid"


class Collector:
    def __init__(self, config: Config):
        self.config = config
        self.storage = Storage(config.db_path)
        self.idle_detector = IdleDetector()
        self.alert_detector = AlertDetector(config, self.storage)
        self.running = False

        # Previous I/O counters for delta calculation
        self._prev_disk_io = None
        self._prev_net_io = None
        self._prev_proc_io = {}
        self._prev_time = None
        self._snapshot_count = 0

    def start(self):
        """Start the collection loop."""
        self.running = True
        signal.signal(signal.SIGINT, self._signal_handler)
        signal.signal(signal.SIGTERM, self._signal_handler)

        # Write PID file
        PID_FILE.parent.mkdir(parents=True, exist_ok=True)
        PID_FILE.write_text(str(os.getpid()))

        logger.info("Collector started (PID: %d)", os.getpid())

        # Capture hardware info once
        try:
            hw_info = collect_hardware_info()
            self.storage.insert_hardware_info(hw_info)
            logger.info("Hardware: %s, %s MB RAM, %s",
                        hw_info["cpu_model"], hw_info["ram_total_mb"], hw_info["disk_type"])
        except Exception as e:
            logger.warning("Failed to collect hardware info: %s", e)

        # Initialize I/O baselines
        self._prev_disk_io = psutil.disk_io_counters()
        self._prev_net_io = psutil.net_io_counters()
        self._prev_time = time.time()

        # Initial CPU percent call (first call always returns 0)
        psutil.cpu_percent(interval=None)
        for proc in psutil.process_iter(['pid']):
            try:
                proc.cpu_percent(interval=None)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass

        while self.running:
            try:
                interval = self._get_interval()
                time.sleep(interval)
                self._take_snapshot()
            except Exception as e:
                logger.error("Snapshot error: %s", e, exc_info=True)
                time.sleep(5)

        # Cleanup
        if PID_FILE.exists():
            PID_FILE.unlink()
        logger.info("Collector stopped.")

    def stop(self):
        self.running = False

    def _signal_handler(self, signum, frame):
        logger.info("Received signal %d, stopping...", signum)
        self.running = False

    def _get_interval(self) -> float:
        """Return shorter interval if system is under load."""
        try:
            cpu = psutil.cpu_percent(interval=0)
            ram = psutil.virtual_memory().percent
            if cpu > self.config.get("cpu_spike_threshold") or \
               ram > self.config.get("ram_spike_threshold"):
                return self.config.spike_interval
        except Exception:
            pass
        return self.config.snapshot_interval

    def _take_snapshot(self):
        now = time.time()
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        elapsed = now - self._prev_time if self._prev_time else 1.0
        self._prev_time = now

        # System metrics
        cpu_percent = psutil.cpu_percent(interval=0)
        cpu_freq = psutil.cpu_freq()
        mem = psutil.virtual_memory()
        swap = psutil.swap_memory()

        # Disk I/O delta
        disk_io = psutil.disk_io_counters()
        disk_read_rate = 0.0
        disk_write_rate = 0.0
        if self._prev_disk_io and elapsed > 0:
            disk_read_rate = (disk_io.read_bytes - self._prev_disk_io.read_bytes) / elapsed
            disk_write_rate = (disk_io.write_bytes - self._prev_disk_io.write_bytes) / elapsed
        self._prev_disk_io = disk_io

        # Network I/O delta
        net_io = psutil.net_io_counters()
        net_sent_rate = 0.0
        net_recv_rate = 0.0
        if self._prev_net_io and elapsed > 0:
            net_sent_rate = (net_io.bytes_sent - self._prev_net_io.bytes_sent) / elapsed
            net_recv_rate = (net_io.bytes_recv - self._prev_net_io.bytes_recv) / elapsed
        self._prev_net_io = net_io

        # WMI counters (disk busy %, page faults)
        wmi_data = get_disk_performance()

        # Idle detection
        idle_duration = self.idle_detector.get_idle_duration_sec()
        is_idle = 1 if idle_duration >= 120 else 0

        sys_data = {
            "timestamp": timestamp,
            "cpu_percent": cpu_percent,
            "cpu_freq_mhz": cpu_freq.current if cpu_freq else 0,
            "ram_used_mb": round(mem.used / (1024 * 1024), 1),
            "ram_total_mb": round(mem.total / (1024 * 1024), 1),
            "ram_percent": mem.percent,
            "swap_used_mb": round(swap.used / (1024 * 1024), 1),
            "swap_total_mb": round(swap.total / (1024 * 1024), 1),
            "disk_read_bytes_sec": round(disk_read_rate, 1),
            "disk_write_bytes_sec": round(disk_write_rate, 1),
            "disk_busy_percent": wmi_data["disk_busy_percent"],
            "disk_queue_length": wmi_data["disk_queue_length"],
            "net_sent_bytes_sec": round(net_sent_rate, 1),
            "net_recv_bytes_sec": round(net_recv_rate, 1),
            "page_faults_sec": wmi_data["page_faults_sec"],
            "is_user_idle": is_idle,
            "idle_duration_sec": int(idle_duration),
        }

        snapshot_id = self.storage.insert_system_snapshot(sys_data)

        # Per-process metrics
        processes = []
        current_proc_io = {}

        for proc in psutil.process_iter([
            'pid', 'name', 'exe', 'cmdline', 'cpu_percent',
            'memory_info', 'num_threads', 'status',
            'create_time', 'ppid', 'io_counters'
        ]):
            try:
                info = proc.info
                pid = info['pid']
                mem_info = info.get('memory_info')
                io = info.get('io_counters')

                # Per-process I/O rate
                read_rate = 0.0
                write_rate = 0.0
                if io:
                    current_proc_io[pid] = (io.read_bytes, io.write_bytes)
                    if pid in self._prev_proc_io and elapsed > 0:
                        prev_r, prev_w = self._prev_proc_io[pid]
                        read_rate = max(0, (io.read_bytes - prev_r)) / elapsed
                        write_rate = max(0, (io.write_bytes - prev_w)) / elapsed

                # Connection count
                try:
                    conn_count = len(proc.net_connections())
                except (psutil.AccessDenied, psutil.NoSuchProcess):
                    conn_count = 0

                cmdline = info.get('cmdline')
                cmdline_str = " ".join(cmdline) if cmdline else ""
                if len(cmdline_str) > 500:
                    cmdline_str = cmdline_str[:500]

                create_time = ""
                if info.get('create_time'):
                    try:
                        create_time = datetime.fromtimestamp(info['create_time']).strftime("%Y-%m-%d %H:%M:%S")
                    except (OSError, ValueError):
                        pass

                processes.append({
                    "pid": pid,
                    "name": info.get('name', ''),
                    "exe_path": info.get('exe', '') or '',
                    "cmdline": cmdline_str,
                    "cpu_percent": info.get('cpu_percent', 0) or 0,
                    "memory_rss_mb": round(mem_info.rss / (1024 * 1024), 2) if mem_info else 0,
                    "memory_vms_mb": round(mem_info.vms / (1024 * 1024), 2) if mem_info else 0,
                    "thread_count": info.get('num_threads', 0) or 0,
                    "disk_read_bytes_sec": round(read_rate, 1),
                    "disk_write_bytes_sec": round(write_rate, 1),
                    "page_faults": mem_info.num_page_faults if mem_info and hasattr(mem_info, 'num_page_faults') else 0,
                    "net_connections": conn_count,
                    "status": info.get('status', ''),
                    "create_time": create_time,
                    "parent_pid": info.get('ppid', 0) or 0,
                })
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue

        self._prev_proc_io = current_proc_io

        if processes:
            self.storage.insert_process_snapshots(snapshot_id, processes)

        # Run alert detection
        self.alert_detector.check(sys_data, processes)

        # Periodic tasks (every ~10 snapshots = ~5 minutes)
        self._snapshot_count += 1
        if self._snapshot_count % 10 == 0:
            self._periodic_tasks()

        logger.debug("Snapshot #%d: CPU=%.1f%% RAM=%.1f%% Disk=%.1f%% Idle=%s Procs=%d",
                      self._snapshot_count, cpu_percent, mem.percent,
                      wmi_data["disk_busy_percent"],
                      "yes" if is_idle else "no", len(processes))

    def _periodic_tasks(self):
        """Tasks that run every ~5 minutes."""
        # Log recently run scheduled tasks
        try:
            for task in get_recently_run_tasks():
                self.storage.insert_scheduled_task_event(task)
        except Exception as e:
            logger.debug("Scheduled tasks query failed: %s", e)

        # Log power events
        try:
            for event in get_power_events(hours_back=1):
                self.storage.insert_power_event(event)
        except Exception as e:
            logger.debug("Power events query failed: %s", e)

        # Prune old data
        try:
            self.storage.prune_old_data(self.config.get("retention_days"))
        except Exception as e:
            logger.debug("Data pruning failed: %s", e)


def get_running_pid() -> int:
    """Check if a monitor is already running. Returns PID or 0."""
    if not PID_FILE.exists():
        return 0
    try:
        pid = int(PID_FILE.read_text().strip())
        if psutil.pid_exists(pid):
            proc = psutil.Process(pid)
            if "python" in proc.name().lower():
                return pid
    except (ValueError, psutil.NoSuchProcess, psutil.AccessDenied):
        pass
    # Stale PID file
    PID_FILE.unlink(missing_ok=True)
    return 0
