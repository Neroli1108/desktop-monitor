# Desktop Performance Monitor & Analyzer

A lightweight, background-running system monitor that continuously tracks desktop performance, detects resource anomalies, identifies root causes, and generates human-readable analysis reports. Designed to help you understand why your system becomes sluggish or freezes.

![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue)
![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20macOS-0078d6)
![License](https://img.shields.io/badge/License-MIT-green)

## Features

### Real-Time Background Monitoring
- Continuous sampling of system and per-process metrics every 30s (normal) or 10s (spike mode)
- Adaptive interval switching when CPU > 80% or RAM > 85%
- 40+ metrics captured: CPU, RAM, disk I/O, network, threads, page faults, etc.
- User idle detection (Win32 API on Windows, IOKit on macOS)
- Hardware detection, power event logging, and scheduled task tracking

### Alert Detection
Automatic alerts for:
- **CPU Hog** — Process consuming >50% CPU for >2 minutes
- **Memory Hog** — Process using >1GB RAM or system >90% RAM
- **Memory Leak** — Process RSS grows >200MB over 30 minutes
- **Disk Thrash** — Disk I/O >100MB/s sustained >1 minute
- **Runaway Threads** — Process with >100 threads
- **Hung Process** — Process stopped/unresponsive >5 minutes
- **Idle-Wake Spike** — CPU jumps from <20% to >70% during idle

### Intelligent Analysis
- Time-range queries: last N hours, specific timestamps, or most recent idle period
- Per-process resource aggregation and pattern detection
- Cross-references with a 200+ process knowledge base (descriptions, safety ratings, spike reasons)
- Root cause hypotheses with prioritized recommendations
- Text and HTML report generation (HTML includes interactive Plotly charts)

### GUI Dashboard
Dark-themed tkinter application with 7 tabs:

| Tab | Description |
|-----|-------------|
| **Dashboard** | Real-time arc gauges (CPU, RAM, Disk), sparkline charts, network stats, idle status |
| **Processes** | Live sortable process table with search filter |
| **Memory Map** | Visual memory allocation grid — each square = 16MB, color-coded by process, with hover tooltips |
| **Alerts** | Alert history with severity filtering |
| **Reports** | Report browser, generation controls, one-click open |
| **AI Analysis** | LLM-powered report interpretation with streaming output |
| **Settings** | Configure thresholds, API keys, sampling intervals |

### AI-Powered Analysis
Integrates with multiple LLM providers (no extra HTTP dependencies — uses stdlib `urllib`):
- **OpenAI** — GPT-4o, GPT-4o-mini, o3-mini
- **Anthropic** — Claude Sonnet, Opus, Haiku
- **Google Gemini** — Gemini 2.0 Flash, 2.5 Flash/Pro
- **Custom** — Any OpenAI-compatible endpoint

## Installation

```bash
git clone https://github.com/Neroli1108/desktop-monitor.git
cd desktop-monitor
pip install -r requirements.txt
```

### Requirements
- Python 3.10+
- Windows 10/11 or macOS 12+
- Dependencies: `psutil`, `plotly`
- Windows-only: `wmi`, `pywin32` (for WMI counters and advanced features)

## Usage

### Quick Start

```bash
# Start monitoring in the foreground
python monitor.py start

# Or run as a detached background process
python monitor.py start --background

# Check status
python monitor.py status

# Stop the monitor
python monitor.py stop
```

### Generate Reports

```bash
# Analyze last 4 hours (default)
python monitor.py report

# Analyze last 24 hours, HTML only
python monitor.py report --hours 24 --format html

# Analyze a specific time range
python monitor.py report --from "2025-03-18 10:00:00" --to "2025-03-18 14:00:00"

# Analyze the most recent idle period
python monitor.py report --last-idle
```

### GUI Dashboard

```bash
python monitor.py gui
```

### AI Analysis

```bash
# Analyze latest report with default provider
python monitor.py analyze

# Use a specific provider/model
python monitor.py analyze --provider anthropic --model claude-sonnet-4-20250514
```

### Other Commands

```bash
# View recent alerts
python monitor.py alerts --hours 12

# Explain what a process does
python monitor.py explain svchost.exe

# Export raw data to CSV
python monitor.py export --hours 24 --type process -o data.csv

# Show detected hardware
python monitor.py hardware

# View/update configuration
python monitor.py config --show
python monitor.py config --cpu-alert 60 --interval 15
```

## Configuration

Settings are stored in `config.json` (auto-created on first run). Key options:

| Setting | Default | Description |
|---------|---------|-------------|
| `snapshot_interval_sec` | 30 | Sampling interval (seconds) |
| `spike_interval_sec` | 10 | Interval during high load |
| `cpu_spike_threshold` | 80% | CPU threshold to trigger spike mode |
| `ram_spike_threshold` | 85% | RAM threshold to trigger spike mode |
| `alert_cpu_hog_percent` | 50% | Per-process CPU alert threshold |
| `alert_ram_system_percent` | 90% | System RAM alert threshold |
| `retention_days` | 7 | Days of data to keep |

### LLM API Keys

Set via config or environment variables:

```bash
# Environment variables
export OPENAI_API_KEY=sk-...
export ANTHROPIC_API_KEY=sk-ant-...
export GEMINI_API_KEY=AI...

# Or configure in the GUI Settings tab / config.json
```

## Architecture

```
Collector (background daemon)
├── psutil — system + per-process metrics
├── Win32 API — idle detection
├── PowerShell — WMI counters, event logs, scheduled tasks
└── Writes to SQLite (WAL mode)
      │
      ├── AlertDetector — real-time anomaly detection
      ├── Analyzer — time-range analysis, root cause identification
      │     └── Reporter — text + HTML report generation
      ├── CSV Exporter — raw data export
      └── GUI Dashboard — live visualization
            └── LLM Analyzer — AI-powered report interpretation
```

## Project Structure

```
desktop-monitor/
├── monitor.py              # CLI entry point (11 subcommands)
├── requirements.txt        # Python dependencies
├── DESIGN.md               # Architecture documentation
├── config.json             # User configuration (auto-created)
├── data/
│   └── monitor.db          # SQLite database (auto-created)
├── reports/                # Generated reports (text + HTML)
└── src/
    ├── collector.py        # Background sampling daemon
    ├── storage.py          # SQLite abstraction layer
    ├── analyzer.py         # Analysis engine & root cause detection
    ├── reporter.py         # Text & HTML report generation
    ├── alerts.py           # Real-time alert detection
    ├── gui.py              # Tkinter GUI dashboard (7 tabs)
    ├── llm_analyzer.py     # Multi-provider LLM integration
    ├── process_kb.py       # 200+ Windows process knowledge base
    ├── config.py           # JSON configuration management
    ├── idle_detector.py    # Win32 idle detection
    ├── hardware.py         # Hardware detection
    ├── wmi_counters.py     # WMI performance counters
    ├── event_log.py        # Windows Event Log queries
    └── scheduled_tasks.py  # Task Scheduler queries
```

## Resource Footprint

The monitor itself is designed to be lightweight:

| Metric | Target |
|--------|--------|
| CPU | < 0.5% average |
| RAM | < 30 MB |
| Disk writes | < 1 MB/min (normal) |
| Database size | < 500 MB (7-day retention) |

## License

MIT
