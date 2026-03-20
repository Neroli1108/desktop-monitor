# Desktop Performance Monitor & Analyzer - Design Document

## Problem Statement

Windows desktop freezes, becomes unresponsive, or slows down significantly after being left idle for a period. The root cause is unknown — suspected to be background processes consuming excessive resources.

## Goal

Build a lightweight background monitor that:
1. Continuously logs process/system metrics
2. Detects anomalies and resource spikes
3. Generates human-readable reports explaining what happened, why, and what to do about it

---

## Architecture Overview

```
┌─────────────────────────────────────────────────────────┐
│                   desktop-monitor                        │
│                                                          │
│  ┌──────────┐    ┌──────────┐    ┌───────────────────┐  │
│  │ Collector │───>│  Logger  │───>│  Log Storage      │  │
│  │ (daemon)  │    │ (SQLite) │    │  (SQLite DB)      │  │
│  └──────────┘    └──────────┘    └────────┬──────────┘  │
│       │                                    │             │
│       │ real-time                          │ on-demand   │
│       v                                    v             │
│  ┌──────────┐                     ┌───────────────────┐  │
│  │ Alert    │                     │  Analyzer &       │  │
│  │ Detector │                     │  Report Generator │  │
│  └──────────┘                     └───────────────────┘  │
│                                            │             │
│                                            v             │
│                                   ┌───────────────────┐  │
│                                   │  HTML/Text Report │  │
│                                   └───────────────────┘  │
└─────────────────────────────────────────────────────────┘
```

---

## Components

### 1. Collector Daemon (`collector.py`)

Runs in the background, sampling system state at regular intervals.

**What it captures every snapshot (default: every 30 seconds):**

| Category | Metrics |
|----------|---------|
| **Per-Process** | PID, name, exe path, CPU %, memory (RSS/VMS), disk read/write bytes, network connections count, thread count, status, create time, parent PID, command line |
| **System-wide** | Total CPU %, per-core CPU %, RAM used/available, disk I/O rates, swap usage, disk space, network I/O rates |
| **Thermal/Power** | Battery status (if laptop), CPU frequency |

**Idle detection:**
- Monitors user input activity (keyboard/mouse) via `ctypes` + Win32 API (`GetLastInputInfo`)
- Tags each snapshot as `active` or `idle` — this is key for correlating slowdowns with idle periods

**Sampling strategy:**
- Normal mode: snapshot every **30 seconds**
- When system load spikes (CPU > 80% or RAM > 85%): switch to **10-second** intervals
- Keeps resource footprint minimal (target: < 0.5% CPU, < 30MB RAM)

---

### 2. Logger / Storage (`storage.py`)

Uses **SQLite** — zero-config, single file, good for time-series-ish queries.

**Tables:**

```sql
-- System-level snapshots
system_snapshots (
    id INTEGER PRIMARY KEY,
    timestamp TEXT,
    cpu_percent REAL,
    cpu_freq_mhz REAL,
    ram_used_mb REAL,
    ram_total_mb REAL,
    ram_percent REAL,
    swap_used_mb REAL,
    disk_read_mb REAL,
    disk_write_mb REAL,
    net_sent_mb REAL,
    net_recv_mb REAL,
    is_user_idle INTEGER,
    idle_duration_sec INTEGER
)

-- Per-process snapshots
process_snapshots (
    id INTEGER PRIMARY KEY,
    snapshot_id INTEGER REFERENCES system_snapshots(id),
    pid INTEGER,
    name TEXT,
    exe_path TEXT,
    cmdline TEXT,
    cpu_percent REAL,
    memory_rss_mb REAL,
    memory_vms_mb REAL,
    thread_count INTEGER,
    disk_read_mb REAL,
    disk_write_mb REAL,
    net_connections INTEGER,
    status TEXT,
    create_time TEXT,
    parent_pid INTEGER
)
```

**Retention:** Auto-prune data older than 7 days (configurable). DB size target: < 500MB.

---

### 3. Alert Detector (`alerts.py`)

Real-time checks on each snapshot. Does NOT block or pop up — just tags events in the DB.

**Alert conditions (configurable thresholds):**

| Alert | Default Trigger |
|-------|----------------|
| CPU hog | Single process > 50% CPU for > 2 minutes |
| Memory hog | Single process > 1GB RSS or system RAM > 90% |
| Memory leak suspect | Process RSS grows > 200MB over 30 minutes without releasing |
| Disk thrash | System disk I/O > 100MB/s sustained for > 1 minute |
| Runaway threads | Process thread count > 100 |
| Zombie/hung process | Process status = "stopped" or not responding for > 5 minutes |
| Idle-wake spike | CPU jumps from < 20% to > 70% during idle period |

```sql
alerts (
    id INTEGER PRIMARY KEY,
    timestamp TEXT,
    alert_type TEXT,
    severity TEXT,       -- info, warning, critical
    pid INTEGER,
    process_name TEXT,
    description TEXT,
    metric_value REAL,
    threshold REAL
)
```

---

### 4. Process Knowledge Base (`process_kb.py`)

A local dictionary + online lookup that explains what common Windows processes do.

**Built-in knowledge for ~200 common processes:**
- `svchost.exe` — Windows service host, runs multiple OS services
- `SearchIndexer.exe` — Windows Search indexing
- `MsMpEng.exe` — Windows Defender antimalware
- `OneDrive.exe` — Microsoft OneDrive sync
- `RuntimeBroker.exe` — UWP app permission broker
- ... etc.

**For each known process, stores:**
- What it does (plain English)
- Is it a Windows system process?
- Is it safe to kill?
- Common reasons it spikes
- Reliability rating (essential / recommended / optional / suspicious)

**For unknown processes:**
- Checks if the exe is digitally signed
- Checks the file publisher info
- Flags unsigned/unknown executables as "investigate"

---

### 5. Analyzer & Report Generator (`analyzer.py`)

This is the brain. Run on-demand or automatically after detecting idle-period anomalies.

**Analysis pipeline:**

```
1. Query time range (e.g., last 2 hours, or "last idle period")
2. Aggregate per-process resource usage over time
3. Identify top resource consumers (CPU, RAM, disk, network)
4. Detect patterns:
   - Processes that spike during idle (scheduled tasks, updates, indexing)
   - Memory that grows over time (leaks)
   - Disk thrashing patterns (defrag, search indexing, antivirus scans)
   - Cascading slowdowns (one hog causing others to swap)
5. Cross-reference with process knowledge base
6. Generate root cause hypothesis
7. Build prioritized recommendations
```

**Report sections:**

#### Report: System Performance Analysis
```
=== Summary ===
- Time range analyzed: 2026-03-18 10:00 — 12:30
- User was idle for: 1h 45m
- Slowdown detected at: ~11:15
- Primary cause: Windows Defender full scan + OneDrive sync storm

=== System Resource Timeline ===
[ASCII/text chart showing CPU, RAM, Disk over time]

=== Top Resource Consumers ===
┌──────────────────────┬────────┬──────────┬───────────┬──────────┐
│ Process              │ Avg CPU│ Peak CPU │ Avg RAM   │ Disk I/O │
├──────────────────────┼────────┼──────────┼───────────┼──────────┤
│ MsMpEng.exe          │ 35%    │ 89%      │ 450 MB    │ 120 MB/s │
│ OneDrive.exe         │ 12%    │ 45%      │ 380 MB    │ 85 MB/s  │
│ SearchIndexer.exe    │ 8%     │ 30%      │ 200 MB    │ 60 MB/s  │
└──────────────────────┴────────┴──────────┴───────────┴──────────┘

=== Per-Process Deep Dive ===

### MsMpEng.exe (Windows Defender Antimalware Service)
- What it does: Real-time antivirus scanning engine
- Why it spiked: Triggered a scheduled full scan at 11:00 during idle
- Resource impact: HIGH — consumed 35% CPU avg, heavy disk reads
- Is it safe to kill: NO — this is your antivirus protection
- Recommendation: Reschedule Defender scans to off-hours, or exclude
  large folders (e.g., game installs, node_modules) from scanning
- Reliability: ESSENTIAL (Windows security component)

### OneDrive.exe (Microsoft OneDrive)
- What it does: Syncs local files to cloud storage
- Why it spiked: Detected 2.3GB of changed files, started bulk upload
- Resource impact: MEDIUM — network + disk I/O contention
- Is it safe to kill: YES — sync will resume later
- Recommendation: Set OneDrive to "pause syncing" during work hours,
  or limit upload bandwidth in OneDrive settings
- Reliability: OPTIONAL (user app, not system-critical)

=== Root Cause Analysis ===
The system slowdown was caused by THREE processes competing for disk I/O
simultaneously during your idle period:
1. Windows Defender started its scheduled scan (disk read-heavy)
2. OneDrive detected file changes and began syncing (disk read + network)
3. Search Indexer was rebuilding its index (disk read + write)

Combined disk I/O exceeded 250 MB/s sustained, causing I/O wait that
made the entire system unresponsive when you returned.

=== Recommendations (Priority Order) ===
1. [HIGH] Reschedule Windows Defender scan to nighttime
2. [MEDIUM] Limit OneDrive bandwidth or pause during work hours
3. [LOW] Reduce Search Indexer scope — exclude build/temp folders
4. [INFO] Consider adding an SSD if currently using HDD
```

**Report formats:**
- **Text** (`.txt`) — for quick terminal viewing
- **HTML** (`.html`) — with charts, color-coded tables, interactive timeline

---

## Tech Stack

| Component | Technology |
|-----------|-----------|
| Language | **Python 3.10+** |
| Process monitoring | `psutil` |
| Idle detection | `ctypes` + Win32 API |
| Storage | `sqlite3` (stdlib) |
| Charts (HTML report) | `plotly` (generates self-contained HTML) |
| Process digital signature check | `wintrust` via `ctypes` |
| CLI interface | `argparse` |
| Scheduling | Runs as a background script, or registered as Windows Task |

---

## CLI Interface

```bash
# Start the background monitor
python monitor.py start

# Stop the monitor
python monitor.py stop

# Check current status (live snapshot)
python monitor.py status

# Generate a report for the last N hours
python monitor.py report --hours 4

# Generate a report for a specific time range
python monitor.py report --from "2026-03-18 10:00" --to "2026-03-18 14:00"

# Generate report for the most recent idle period
python monitor.py report --last-idle

# List all triggered alerts
python monitor.py alerts --last 24h

# Show what a specific process is and whether it's safe
python monitor.py explain svchost.exe

# Export raw data as CSV
python monitor.py export --hours 24 --output data.csv

# Configure thresholds
python monitor.py config --cpu-alert 60 --ram-alert 85 --interval 15
```

---

## File Structure

```
desktop-monitor/
├── DESIGN.md              # This document
├── requirements.txt       # Python dependencies
├── monitor.py             # CLI entry point
├── src/
│   ├── __init__.py
│   ├── collector.py       # Background data collector daemon
│   ├── storage.py         # SQLite database layer
│   ├── alerts.py          # Real-time alert detection
│   ├── analyzer.py        # Log analysis engine
│   ├── reporter.py        # Report generation (text + HTML)
│   ├── process_kb.py      # Process knowledge base
│   ├── idle_detector.py   # Win32 idle detection
│   └── config.py          # Configuration management
├── data/                  # Runtime data (created automatically)
│   └── monitor.db         # SQLite database
├── reports/               # Generated reports
└── tests/
    ├── test_collector.py
    ├── test_analyzer.py
    └── test_alerts.py
```

---

## Resource Budget (Self-Monitoring)

The monitor itself must stay lightweight:

| Metric | Target |
|--------|--------|
| CPU usage | < 0.5% average |
| RAM usage | < 30 MB |
| Disk writes | < 1 MB/min (normal), < 3 MB/min (high-freq mode) |
| DB size | < 500 MB (with 7-day retention) |

---

## Future Enhancements (Out of Scope for v1)

- System tray icon with mini status dashboard
- Windows service registration (auto-start on boot)
- Email/notification alerts for critical events
- Historical trend comparison (this week vs last week)
- GPU monitoring (for GPU-heavy processes)
- Network per-process bandwidth tracking
- Integration with Windows Event Log for crash/BSOD correlation
