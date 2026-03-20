"""
Analyzer — queries logged data, identifies root causes, and builds structured analysis.
"""

import logging
from datetime import datetime, timedelta
from collections import defaultdict

from .storage import Storage
from .process_kb import get_process_info, ESSENTIAL, RECOMMENDED, OPTIONAL, SUSPICIOUS
from .config import Config

logger = logging.getLogger("desktop-monitor")


class AnalysisResult:
    """Structured analysis result passed to the reporter."""
    def __init__(self):
        self.time_range = ("", "")
        self.duration_min = 0
        self.idle_duration_min = 0
        self.hardware_info = {}

        # System timeline data
        self.system_timeline = []  # list of sys snapshot dicts

        # Top consumers
        self.top_cpu_processes = []
        self.top_ram_processes = []
        self.top_disk_processes = []

        # Per-process deep dive
        self.process_details = []  # list of ProcessAnalysis

        # Alerts during period
        self.alerts = []

        # Scheduled tasks that ran
        self.scheduled_tasks = []

        # Power events
        self.power_events = []

        # Root cause
        self.root_cause = ""
        self.recommendations = []

        # Overall severity
        self.severity = "normal"  # normal, degraded, critical


class ProcessAnalysis:
    def __init__(self):
        self.name = ""
        self.exe_path = ""
        self.pids = []
        self.avg_cpu = 0.0
        self.peak_cpu = 0.0
        self.avg_ram_mb = 0.0
        self.peak_ram_mb = 0.0
        self.avg_disk_read_mbps = 0.0
        self.avg_disk_write_mbps = 0.0
        self.peak_disk_mbps = 0.0
        self.ram_growth_mb = 0.0
        self.snapshot_count = 0

        # From knowledge base
        self.kb_info = {}
        self.description = ""
        self.category = ""
        self.reliability = ""
        self.safe_to_kill = False
        self.spike_reasons = []
        self.spike_explanation = ""
        self.recommendation = ""


class Analyzer:
    def __init__(self, config: Config, storage: Storage):
        self.config = config
        self.storage = storage

    def analyze_range(self, from_ts: str, to_ts: str) -> AnalysisResult:
        """Analyze a specific time range."""
        result = AnalysisResult()
        result.time_range = (from_ts, to_ts)

        start = datetime.strptime(from_ts, "%Y-%m-%d %H:%M:%S")
        end = datetime.strptime(to_ts, "%Y-%m-%d %H:%M:%S")
        result.duration_min = (end - start).total_seconds() / 60

        # Hardware context
        result.hardware_info = self.storage.get_hardware_info()

        # System timeline
        result.system_timeline = self.storage.get_system_snapshots(from_ts, to_ts)
        if not result.system_timeline:
            logger.warning("No data found for range %s to %s", from_ts, to_ts)
            result.root_cause = "No monitoring data available for this time range."
            return result

        # Idle duration
        idle_snapshots = [s for s in result.system_timeline if s["is_user_idle"]]
        if idle_snapshots and result.system_timeline:
            interval = self.config.snapshot_interval
            result.idle_duration_min = len(idle_snapshots) * interval / 60

        # Process data
        proc_snapshots = self.storage.get_process_snapshots(from_ts, to_ts)

        # Alerts
        result.alerts = self.storage.get_alerts(from_ts, to_ts)

        # Scheduled tasks
        result.scheduled_tasks = self.storage.get_scheduled_task_events(from_ts, to_ts)

        # Power events
        result.power_events = self.storage.get_power_events(from_ts, to_ts)

        # Aggregate per process (by name, since PIDs can change)
        proc_agg = self._aggregate_processes(proc_snapshots)

        # Top consumers
        result.top_cpu_processes = sorted(
            proc_agg.values(), key=lambda p: p.avg_cpu, reverse=True
        )[:15]
        result.top_ram_processes = sorted(
            proc_agg.values(), key=lambda p: p.avg_ram_mb, reverse=True
        )[:15]
        result.top_disk_processes = sorted(
            proc_agg.values(),
            key=lambda p: p.avg_disk_read_mbps + p.avg_disk_write_mbps,
            reverse=True
        )[:15]

        # Deep dive: top 20 by combined impact
        impact_sorted = sorted(
            proc_agg.values(),
            key=lambda p: (p.avg_cpu / 10) + (p.avg_ram_mb / 500) +
                          ((p.avg_disk_read_mbps + p.avg_disk_write_mbps) * 10),
            reverse=True
        )[:20]

        for pa in impact_sorted:
            self._enrich_process(pa, result)
        result.process_details = impact_sorted

        # Root cause analysis
        self._determine_root_cause(result)

        return result

    def analyze_last_hours(self, hours: float) -> AnalysisResult:
        now = datetime.now()
        from_ts = (now - timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")
        to_ts = now.strftime("%Y-%m-%d %H:%M:%S")
        return self.analyze_range(from_ts, to_ts)

    def analyze_last_idle(self) -> AnalysisResult:
        idle_start, idle_end = self.storage.get_last_idle_period()
        if not idle_start or not idle_end:
            result = AnalysisResult()
            result.root_cause = "No idle period found in recent data."
            return result

        # Extend window 5 minutes before and after idle
        start = datetime.strptime(idle_start, "%Y-%m-%d %H:%M:%S") - timedelta(minutes=5)
        end = datetime.strptime(idle_end, "%Y-%m-%d %H:%M:%S") + timedelta(minutes=5)
        return self.analyze_range(
            start.strftime("%Y-%m-%d %H:%M:%S"),
            end.strftime("%Y-%m-%d %H:%M:%S")
        )

    def _aggregate_processes(self, proc_snapshots: list) -> dict:
        """Aggregate process snapshots by process name."""
        by_name = defaultdict(list)
        for snap in proc_snapshots:
            by_name[snap["name"]].append(snap)

        result = {}
        for name, snaps in by_name.items():
            if not name:
                continue
            pa = ProcessAnalysis()
            pa.name = name
            pa.exe_path = snaps[0].get("exe_path", "")
            pa.pids = list(set(s["pid"] for s in snaps))
            pa.snapshot_count = len(snaps)

            cpu_vals = [s["cpu_percent"] for s in snaps if s["cpu_percent"] is not None]
            ram_vals = [s["memory_rss_mb"] for s in snaps if s["memory_rss_mb"] is not None]
            dr_vals = [s["disk_read_bytes_sec"] for s in snaps if s["disk_read_bytes_sec"] is not None]
            dw_vals = [s["disk_write_bytes_sec"] for s in snaps if s["disk_write_bytes_sec"] is not None]

            if cpu_vals:
                pa.avg_cpu = sum(cpu_vals) / len(cpu_vals)
                pa.peak_cpu = max(cpu_vals)
            if ram_vals:
                pa.avg_ram_mb = sum(ram_vals) / len(ram_vals)
                pa.peak_ram_mb = max(ram_vals)
                pa.ram_growth_mb = ram_vals[-1] - ram_vals[0]
            if dr_vals:
                pa.avg_disk_read_mbps = (sum(dr_vals) / len(dr_vals)) / (1024 * 1024)
            if dw_vals:
                pa.avg_disk_write_mbps = (sum(dw_vals) / len(dw_vals)) / (1024 * 1024)
            if dr_vals and dw_vals:
                pa.peak_disk_mbps = max(
                    (dr + dw) / (1024 * 1024)
                    for dr, dw in zip(dr_vals, dw_vals)
                )

            result[name] = pa
        return result

    def _enrich_process(self, pa: ProcessAnalysis, result: AnalysisResult):
        """Add knowledge base info and spike explanation."""
        info = get_process_info(pa.name, pa.exe_path)
        pa.kb_info = info
        pa.description = info.get("description", "Unknown process")
        pa.category = info.get("category", "Unknown")
        pa.reliability = info.get("reliability", SUSPICIOUS)
        pa.safe_to_kill = info.get("safe_to_kill", True)
        pa.spike_reasons = info.get("spike_reasons", [])

        # Generate contextual explanation
        pa.spike_explanation = self._explain_spike(pa, result)
        pa.recommendation = self._recommend(pa, result)

    def _explain_spike(self, pa: ProcessAnalysis, result: AnalysisResult) -> str:
        """Generate a plain-English explanation of why this process is using resources."""
        parts = []
        name_lower = pa.name.lower()

        # CPU analysis
        if pa.avg_cpu > 20:
            parts.append(f"High CPU usage (avg {pa.avg_cpu:.1f}%, peak {pa.peak_cpu:.1f}%)")

        # RAM analysis
        if pa.avg_ram_mb > 500:
            parts.append(f"High memory usage (avg {pa.avg_ram_mb:.0f} MB)")
        if pa.ram_growth_mb > 100:
            parts.append(f"Memory grew by {pa.ram_growth_mb:.0f} MB — possible memory leak")

        # Disk analysis
        total_disk = pa.avg_disk_read_mbps + pa.avg_disk_write_mbps
        if total_disk > 1.0:
            parts.append(f"Heavy disk I/O ({total_disk:.1f} MB/s avg)")

        # Context-specific explanations
        if result.idle_duration_min > 10:
            if name_lower in ("msmpeng.exe",):
                parts.append("Windows Defender likely triggered a scheduled scan during idle")
            elif name_lower in ("searchindexer.exe", "searchprotocolhost.exe"):
                parts.append("Search indexer activated during idle period to rebuild index")
            elif name_lower in ("tiworker.exe", "trustedinstaller.exe"):
                parts.append("Windows Update maintenance triggered during idle")
            elif name_lower in ("onedrive.exe",):
                parts.append("OneDrive started syncing files during idle")
            elif name_lower in ("defrag.exe",):
                parts.append("Disk optimization/defrag ran during idle")
            elif name_lower in ("compattelrunner.exe",):
                parts.append("Microsoft telemetry collection activated during idle")

        if not parts:
            parts.append("Resource usage within normal range")

        return ". ".join(parts) + "."

    def _recommend(self, pa: ProcessAnalysis, result: AnalysisResult) -> str:
        """Generate actionable recommendation for a process."""
        name_lower = pa.name.lower()
        hw = result.hardware_info

        # Check if disk type is HDD — makes disk I/O issues much worse
        is_hdd = hw.get("disk_type", "").upper().startswith("HDD")
        total_disk = pa.avg_disk_read_mbps + pa.avg_disk_write_mbps

        if name_lower == "msmpeng.exe" and (pa.avg_cpu > 15 or total_disk > 5):
            rec = "Reschedule Windows Defender scan to off-hours via Windows Security > Virus & threat protection > Manage settings. Exclude large folders (game installs, node_modules, build outputs) from scanning."
            if is_hdd:
                rec += " On HDD, Defender scans are especially impactful — consider upgrading to SSD."
            return rec

        if name_lower == "searchindexer.exe" and total_disk > 2:
            return "Reduce Search Indexer scope: Settings > Search > Searching Windows > Advanced indexer settings. Remove large/unnecessary folders from the index."

        if name_lower in ("tiworker.exe", "trustedinstaller.exe"):
            return "Windows Update maintenance — usually temporary. If frequent, check Settings > Windows Update > Advanced options > Delivery Optimization to reduce bandwidth."

        if name_lower == "onedrive.exe" and total_disk > 2:
            return "Limit OneDrive sync: right-click OneDrive tray icon > Settings > Network tab > limit upload/download rate. Or pause sync during work hours."

        if name_lower in ("chrome.exe", "msedge.exe") and pa.avg_ram_mb > 800:
            return f"Browser using {pa.avg_ram_mb:.0f} MB. Close unused tabs, disable heavy extensions, or use tab suspender extension."

        if name_lower in ("teams.exe", "slack.exe", "discord.exe") and pa.avg_ram_mb > 500:
            return f"Electron app using {pa.avg_ram_mb:.0f} MB. Consider using the web version instead, or close when not needed."

        if name_lower == "defrag.exe":
            if is_hdd:
                return "Disk defragmentation on HDD — normal but slow. Reschedule to off-hours via 'Defragment and Optimize Drives'."
            else:
                return "SSD optimization (TRIM) — should be quick and lightweight. Normal operation."

        if name_lower == "compattelrunner.exe":
            return "Disable Microsoft Compatibility Telemetry: Task Scheduler > Microsoft > Windows > Application Experience > disable 'Microsoft Compatibility Appraiser'."

        if pa.ram_growth_mb > 200:
            return f"Possible memory leak — RSS grew {pa.ram_growth_mb:.0f} MB. Consider restarting this application periodically."

        if pa.reliability == SUSPICIOUS:
            return "Unknown/unsigned process. Investigate: check file location, run antivirus scan, and verify if you installed this intentionally."

        if pa.avg_cpu > 30 and pa.safe_to_kill:
            return f"High CPU usage. If not needed, consider closing this application."

        return "No action needed — resource usage is acceptable."

    def _determine_root_cause(self, result: AnalysisResult):
        """Determine the overall root cause of system slowdown."""
        hw = result.hardware_info
        timeline = result.system_timeline
        if not timeline:
            result.root_cause = "Insufficient data to determine root cause."
            return

        # Calculate averages
        avg_cpu = sum(s["cpu_percent"] for s in timeline) / len(timeline)
        avg_ram = sum(s["ram_percent"] for s in timeline) / len(timeline)
        avg_disk_busy = sum(s.get("disk_busy_percent", 0) for s in timeline) / len(timeline)
        max_cpu = max(s["cpu_percent"] for s in timeline)
        max_ram = max(s["ram_percent"] for s in timeline)
        max_disk_busy = max(s.get("disk_busy_percent", 0) for s in timeline)
        avg_page_faults = sum(s.get("page_faults_sec", 0) for s in timeline) / len(timeline)
        max_swap = max(s.get("swap_used_mb", 0) for s in timeline)

        is_hdd = hw.get("disk_type", "").upper().startswith("HDD")
        ram_total = hw.get("ram_total_mb", 0)
        is_low_ram = ram_total > 0 and ram_total <= 8192

        causes = []
        recommendations = []
        severity = "normal"

        # Disk I/O bottleneck (most common cause of freezes)
        if avg_disk_busy > 60 or max_disk_busy > 90:
            severity = "critical" if avg_disk_busy > 80 else "degraded"
            disk_hogs = [p for p in result.top_disk_processes
                         if (p.avg_disk_read_mbps + p.avg_disk_write_mbps) > 1.0]
            hog_names = ", ".join(p.name for p in disk_hogs[:5])
            causes.append(
                f"DISK I/O BOTTLENECK — Disk was at {avg_disk_busy:.0f}% busy "
                f"(peaked {max_disk_busy:.0f}%). Main disk consumers: {hog_names}."
            )
            if is_hdd:
                causes.append(
                    "CRITICAL: System is running on HDD. "
                    "Multiple processes competing for disk I/O on an HDD causes severe "
                    "system freezes. This is very likely the primary root cause."
                )
                recommendations.append(
                    "[CRITICAL] Upgrade to SSD — this single change will likely eliminate "
                    "your freezing issues. HDD cannot handle concurrent I/O from multiple "
                    "background processes."
                )
            if len(disk_hogs) > 2:
                causes.append(
                    f"{len(disk_hogs)} processes were competing for disk I/O simultaneously, "
                    "causing I/O wait that made the system unresponsive."
                )

        # RAM/swap pressure
        if max_ram > 90 or (max_swap > 1000 and avg_page_faults > 1000):
            if severity == "normal":
                severity = "degraded"
            causes.append(
                f"MEMORY PRESSURE — RAM peaked at {max_ram:.0f}%, "
                f"swap usage reached {max_swap:.0f} MB. "
                "System was forced to page memory to disk, causing additional I/O load."
            )
            ram_hogs = [p for p in result.top_ram_processes if p.avg_ram_mb > 300]
            hog_names = ", ".join(f"{p.name} ({p.avg_ram_mb:.0f}MB)" for p in ram_hogs[:5])
            if hog_names:
                causes.append(f"Top memory consumers: {hog_names}.")
            if is_low_ram:
                recommendations.append(
                    f"[HIGH] System has only {ram_total/1024:.0f} GB RAM. "
                    "Consider upgrading to 16 GB to avoid swap thrashing."
                )
            # Check for memory leaks
            leakers = [p for p in result.process_details if p.ram_growth_mb > 200]
            if leakers:
                names = ", ".join(f"{p.name} (+{p.ram_growth_mb:.0f}MB)" for p in leakers)
                causes.append(f"Suspected memory leaks: {names}.")
                recommendations.append(
                    f"[MEDIUM] Restart these applications periodically to reclaim memory: {names}."
                )

        # CPU saturation
        if avg_cpu > 70 or max_cpu > 95:
            if severity == "normal":
                severity = "degraded"
            cpu_hogs = [p for p in result.top_cpu_processes if p.avg_cpu > 15]
            hog_names = ", ".join(f"{p.name} ({p.avg_cpu:.0f}%)" for p in cpu_hogs[:5])
            causes.append(
                f"CPU OVERLOAD — Average {avg_cpu:.0f}%, peaked {max_cpu:.0f}%. "
                f"Top consumers: {hog_names}."
            )

        # Idle-period specific analysis
        if result.idle_duration_min > 10:
            idle_alerts = [a for a in result.alerts if a["alert_type"] == "idle_wake_spike"]
            if idle_alerts:
                causes.append(
                    "IDLE-TRIGGERED ACTIVITY — Background processes activated during idle period, "
                    "consistent with Windows scheduled maintenance (Defender scans, updates, indexing, sync)."
                )

            # Check what ran during idle
            idle_procs = [p for p in result.process_details
                          if p.name.lower() in (
                              "msmpeng.exe", "searchindexer.exe", "tiworker.exe",
                              "trustedinstaller.exe", "onedrive.exe", "defrag.exe",
                              "compattelrunner.exe"
                          ) and (p.avg_cpu > 10 or
                                 (p.avg_disk_read_mbps + p.avg_disk_write_mbps) > 1)]
            if idle_procs:
                names = ", ".join(p.name for p in idle_procs)
                causes.append(
                    f"These idle-triggered processes were active: {names}. "
                    "This is a common cause of 'slow after leaving idle' symptoms."
                )

        # Scheduled tasks
        if result.scheduled_tasks:
            task_names = list(set(t["task_name"] for t in result.scheduled_tasks))
            if len(task_names) > 3:
                causes.append(
                    f"{len(task_names)} scheduled tasks ran during this period, "
                    "which may have contributed to resource contention."
                )

        # Add per-process recommendations from the top impact processes
        for pa in result.process_details[:10]:
            if pa.recommendation and pa.recommendation != "No action needed — resource usage is acceptable.":
                recommendations.append(f"[{pa.name}] {pa.recommendation}")

        if not causes:
            result.root_cause = (
                "No significant resource bottleneck detected during this period. "
                "System appeared to be operating within normal parameters. "
                "If you experienced slowness, it may have occurred outside the monitored window, "
                "or the issue was too brief to capture at the current sampling interval."
            )
            result.severity = "normal"
        else:
            result.root_cause = "\n\n".join(causes)
            result.severity = severity

        result.recommendations = recommendations
