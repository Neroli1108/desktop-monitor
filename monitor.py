#!/usr/bin/env python3
"""
Desktop Performance Monitor & Analyzer
CLI entry point for all operations.
"""

import argparse
import logging
import sys
import os
import subprocess
import signal
from datetime import datetime, timedelta

from src.config import Config
from src.storage import Storage
from src.collector import Collector, get_running_pid
from src.analyzer import Analyzer
from src.reporter import TextReporter, HtmlReporter, save_report
from src.process_kb import get_process_info
from src.hardware import collect_hardware_info


def setup_logging(verbose: bool = False):
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )


def cmd_start(args, config):
    """Start the background monitor."""
    pid = get_running_pid()
    if pid:
        print(f"Monitor is already running (PID: {pid})")
        return

    if args.background:
        # Launch as a detached background process
        script_path = os.path.abspath(__file__)
        cmd = [sys.executable, script_path, "start"]
        if args.verbose:
            cmd.append("--verbose")
        popen_kwargs = dict(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if sys.platform == "win32":
            popen_kwargs["creationflags"] = (
                subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS)
        else:
            popen_kwargs["start_new_session"] = True
        proc = subprocess.Popen(cmd, **popen_kwargs)
        print(f"Monitor started in background (PID: {proc.pid})")
        print(f"  Database: {config.db_path}")
        print(f"  Interval: {config.snapshot_interval}s (normal), {config.spike_interval}s (spike)")
        print(f"  Stop with: python monitor.py stop")
    else:
        # Run in foreground
        print(f"Starting monitor in foreground (Ctrl+C to stop)...")
        print(f"  Database: {config.db_path}")
        print(f"  Interval: {config.snapshot_interval}s (normal), {config.spike_interval}s (spike)")
        print()
        collector = Collector(config)
        collector.start()


def cmd_stop(args, config):
    """Stop the running monitor."""
    pid = get_running_pid()
    if not pid:
        print("No monitor is currently running.")
        return

    try:
        os.kill(pid, signal.SIGTERM)
        print(f"Sent stop signal to monitor (PID: {pid})")
    except OSError as e:
        print(f"Failed to stop monitor: {e}")


def cmd_status(args, config):
    """Show current monitor status and live system snapshot."""
    pid = get_running_pid()
    if pid:
        print(f"Monitor is RUNNING (PID: {pid})")
    else:
        print("Monitor is NOT running")

    storage = Storage(config.db_path)
    hw = storage.get_hardware_info()
    if hw:
        print(f"\nHardware:")
        print(f"  CPU:  {hw.get('cpu_model', 'Unknown')}")
        print(f"  RAM:  {hw.get('ram_total_mb', 0)/1024:.1f} GB")
        print(f"  Disk: {hw.get('disk_type', 'Unknown')}")

    # Count data
    with storage.connection() as conn:
        snap_count = conn.execute("SELECT COUNT(*) FROM system_snapshots").fetchone()[0]
        alert_count = conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0]
        oldest = conn.execute("SELECT MIN(timestamp) FROM system_snapshots").fetchone()[0]
        newest = conn.execute("SELECT MAX(timestamp) FROM system_snapshots").fetchone()[0]

    print(f"\nDatabase: {config.db_path}")
    print(f"  Snapshots: {snap_count}")
    print(f"  Alerts:    {alert_count}")
    if oldest:
        print(f"  Range:     {oldest} to {newest}")

    # Live snapshot
    import psutil
    print(f"\nLive System Status:")
    cpu = psutil.cpu_percent(interval=1)
    mem = psutil.virtual_memory()
    swap = psutil.swap_memory()
    print(f"  CPU:  {cpu:.1f}%")
    print(f"  RAM:  {mem.percent:.1f}% ({mem.used/(1024**3):.1f}/{mem.total/(1024**3):.1f} GB)")
    print(f"  Swap: {swap.used/(1024**2):.0f} MB / {swap.total/(1024**2):.0f} MB")


def cmd_report(args, config):
    """Generate an analysis report."""
    storage = Storage(config.db_path)
    analyzer = Analyzer(config, storage)

    if args.last_idle:
        print("Analyzing last idle period...")
        result = analyzer.analyze_last_idle()
    elif args.from_time and args.to_time:
        result = analyzer.analyze_range(args.from_time, args.to_time)
    else:
        hours = args.hours or 4
        print(f"Analyzing last {hours} hours...")
        result = analyzer.analyze_last_hours(hours)

    if not result.system_timeline and not result.root_cause.startswith("No"):
        print("No monitoring data found. Make sure the monitor has been running.")
        return

    fmt = args.format or "both"
    saved = save_report(result, config.get("reports_dir"), fmt=fmt)

    # Also print text report to console
    if fmt != "html":
        text = TextReporter().generate(result)
        print(text)

    if saved:
        print(f"\nReports saved:")
        for path in saved:
            print(f"  {path}")


def cmd_alerts(args, config):
    """List recent alerts."""
    storage = Storage(config.db_path)
    hours = args.hours or 24
    from_ts = (datetime.now() - timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")
    to_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    alerts = storage.get_alerts(from_ts, to_ts)
    if not alerts:
        print(f"No alerts in the last {hours} hours.")
        return

    print(f"Alerts in the last {hours} hours ({len(alerts)} total):")
    print()
    for a in alerts:
        severity = a["severity"].upper()
        print(f"  [{severity:8s}] {a['timestamp']} | {a['alert_type']:20s}")
        print(f"             {a['description']}")
        print()


def cmd_explain(args, config):
    """Explain what a process is and whether it's safe."""
    name = args.process_name
    info = get_process_info(name)

    print(f"\n  Process: {name}")
    print(f"  {'=' * 50}")
    print(f"  Description:  {info['description']}")
    print(f"  Category:     {info.get('category', 'Unknown')}")
    print(f"  Reliability:  {info.get('reliability', 'Unknown')}")
    print(f"  Safe to kill: {'YES' if info.get('safe_to_kill') else 'NO'}")
    print(f"  Known:        {'YES' if info.get('known') else 'NO — unknown process'}")

    reasons = info.get("spike_reasons", [])
    if reasons:
        print(f"  Spike reasons:")
        for r in reasons:
            print(f"    - {r}")

    sig = info.get("signature", {})
    if sig:
        print(f"  Signed:       {'YES' if sig.get('signed') else 'NO'}")
        print(f"  Publisher:    {sig.get('publisher', 'Unknown')}")
    print()


def cmd_export(args, config):
    """Export raw data as CSV."""
    import csv

    storage = Storage(config.db_path)
    hours = args.hours or 24
    from_ts = (datetime.now() - timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")
    to_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    output = args.output or f"export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"

    if args.type == "system":
        data = storage.get_system_snapshots(from_ts, to_ts)
    else:
        data = storage.get_process_snapshots(from_ts, to_ts)

    if not data:
        print("No data to export.")
        return

    with open(output, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=data[0].keys())
        writer.writeheader()
        writer.writerows(data)

    print(f"Exported {len(data)} rows to {output}")


def cmd_config(args, config):
    """View or update configuration."""
    if args.show:
        print("Current configuration:")
        for key, val in sorted(config._config.items()):
            print(f"  {key}: {val}")
        return

    changed = False
    if args.cpu_alert is not None:
        config.set("alert_cpu_hog_percent", args.cpu_alert)
        changed = True
    if args.ram_alert is not None:
        config.set("alert_ram_system_percent", args.ram_alert)
        changed = True
    if args.interval is not None:
        config.set("snapshot_interval_sec", args.interval)
        changed = True

    if changed:
        config.save()
        print("Configuration updated and saved.")
    else:
        print("No changes specified. Use --show to view current config.")


def cmd_gui(args, config):
    """Launch the GUI dashboard."""
    from src.gui import MonitorApp
    app = MonitorApp()
    app.run()


def cmd_analyze(args, config):
    """Analyze a report using an LLM."""
    from src.llm_analyzer import LLMAnalyzer, PROVIDERS, resolve_api_key, get_default_model
    from pathlib import Path
    import sys

    # Find report to analyze
    reports_dir = config.get("reports_dir")
    if args.report:
        report_path = args.report
    else:
        # Find latest .txt report
        files = sorted(Path(reports_dir).glob("report_*.txt"), reverse=True)
        if not files:
            # Generate a report first
            print("No reports found. Generating one...")
            storage = Storage(config.db_path)
            analyzer = Analyzer(config, storage)
            hours = args.hours or 4
            result = analyzer.analyze_last_hours(hours)
            from src.reporter import save_report as _save
            saved = _save(result, reports_dir, fmt="text")
            if not saved:
                print("Failed to generate report.")
                return
            report_path = saved[0]
        else:
            report_path = str(files[0])

    # Read report
    try:
        with open(report_path, "r", encoding="utf-8") as f:
            report_text = f.read()
    except Exception as e:
        print(f"Cannot read report: {e}")
        return

    # Resolve provider
    provider = args.provider or config.get("llm_provider")
    model = args.model or config.get(f"llm_{provider}_model") or get_default_model(provider)
    config_key = config.get(f"llm_{provider}_key") if f"llm_{provider}_key" in config._config else ""
    api_key = resolve_api_key(provider, config_key)
    base_url = config.get("llm_custom_url") if provider == "custom" and "llm_custom_url" in config._config else ""

    if not api_key:
        env_var = PROVIDERS.get(provider, {}).get("env_key", "")
        print(f"No API key for {provider}.")
        if env_var:
            print(f"Set it via: python monitor.py config (or export {env_var})")
        return

    provider_name = PROVIDERS.get(provider, {}).get("name", provider)
    print(f"Analyzing with {provider_name} ({model})...")
    print(f"Report: {report_path}")
    print()

    llm = LLMAnalyzer(provider, api_key, model, base_url)

    # Stream output to terminal
    try:
        def on_chunk(text):
            sys.stdout.write(text)
            sys.stdout.flush()

        llm.analyze_stream(report_text, on_chunk)
        print()  # Final newline
    except Exception as e:
        print(f"\nError: {e}")


def cmd_hardware(args, config):
    """Show detected hardware information."""
    print("Detecting hardware...")
    hw = collect_hardware_info()
    print(f"\n  CPU:       {hw['cpu_model']}")
    print(f"  Cores:     {hw['cpu_cores_physical']} physical, {hw['cpu_cores_logical']} logical")
    print(f"  RAM:       {hw['ram_total_mb'] / 1024:.1f} GB ({hw['ram_total_mb']:.0f} MB)")
    print(f"  Disk:      {hw['disk_type']} ({hw['disk_total_gb']:.0f} GB)")
    print(f"  OS:        {hw['os_version']}")

    if hw['disk_type'].upper().startswith("HDD"):
        print(f"\n  WARNING: HDD detected. This is likely contributing to your")
        print(f"  system freezes. Upgrading to SSD is the #1 recommended fix.")
    if hw['ram_total_mb'] <= 8192:
        print(f"\n  NOTE: {hw['ram_total_mb']/1024:.0f} GB RAM is on the low side for")
        print(f"  modern Windows with multiple apps. Consider upgrading to 16 GB.")


def main():
    parser = argparse.ArgumentParser(
        prog="monitor",
        description="Desktop Performance Monitor & Analyzer",
    )
    subparsers = parser.add_subparsers(dest="command", help="Available commands")

    # start
    p_start = subparsers.add_parser("start", help="Start the background monitor")
    p_start.add_argument("--background", "-b", action="store_true",
                         help="Run as detached background process")
    p_start.add_argument("--verbose", "-v", action="store_true",
                         help="Enable verbose logging")

    # stop
    subparsers.add_parser("stop", help="Stop the running monitor")

    # status
    subparsers.add_parser("status", help="Show monitor status and live snapshot")

    # report
    p_report = subparsers.add_parser("report", help="Generate analysis report")
    p_report.add_argument("--hours", type=float, help="Analyze last N hours (default: 4)")
    p_report.add_argument("--from", dest="from_time",
                          help="Start time (YYYY-MM-DD HH:MM:SS)")
    p_report.add_argument("--to", dest="to_time",
                          help="End time (YYYY-MM-DD HH:MM:SS)")
    p_report.add_argument("--last-idle", action="store_true",
                          help="Analyze most recent idle period")
    p_report.add_argument("--format", choices=["text", "html", "both"],
                          default="both", help="Report format (default: both)")

    # alerts
    p_alerts = subparsers.add_parser("alerts", help="List recent alerts")
    p_alerts.add_argument("--hours", type=float, default=24,
                          help="Show alerts from last N hours (default: 24)")

    # explain
    p_explain = subparsers.add_parser("explain",
                                       help="Explain what a process does")
    p_explain.add_argument("process_name", help="Process name (e.g. svchost.exe)")

    # export
    p_export = subparsers.add_parser("export", help="Export raw data as CSV")
    p_export.add_argument("--hours", type=float, default=24,
                          help="Export last N hours (default: 24)")
    p_export.add_argument("--output", "-o", help="Output file path")
    p_export.add_argument("--type", choices=["system", "process"],
                          default="process", help="Data type to export")

    # config
    p_config = subparsers.add_parser("config", help="View/update configuration")
    p_config.add_argument("--show", action="store_true", help="Show current config")
    p_config.add_argument("--cpu-alert", type=float, help="CPU alert threshold %%")
    p_config.add_argument("--ram-alert", type=float, help="RAM alert threshold %%")
    p_config.add_argument("--interval", type=int, help="Snapshot interval (seconds)")

    # analyze
    p_analyze = subparsers.add_parser("analyze", help="Analyze a report with an LLM")
    p_analyze.add_argument("--provider", choices=["openai", "anthropic", "gemini", "custom"],
                            help="LLM provider (default: from config)")
    p_analyze.add_argument("--model", help="Model name (default: from config)")
    p_analyze.add_argument("--report", help="Path to report file (default: latest)")
    p_analyze.add_argument("--hours", type=float,
                            help="If no report exists, generate one for last N hours")

    # gui
    subparsers.add_parser("gui", help="Launch the GUI dashboard")

    # hardware
    subparsers.add_parser("hardware", help="Show detected hardware info")

    args = parser.parse_args()
    config = Config()

    commands = {
        "start": cmd_start,
        "stop": cmd_stop,
        "status": cmd_status,
        "report": cmd_report,
        "alerts": cmd_alerts,
        "explain": cmd_explain,
        "export": cmd_export,
        "config": cmd_config,
        "analyze": cmd_analyze,
        "gui": cmd_gui,
        "hardware": cmd_hardware,
    }

    if args.command in commands:
        verbose = getattr(args, 'verbose', False)
        setup_logging(verbose)
        commands[args.command](args, config)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
