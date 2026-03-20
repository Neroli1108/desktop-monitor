"""
Report generator — produces text and HTML reports from AnalysisResult.
"""

import os
from datetime import datetime
from pathlib import Path

from .analyzer import AnalysisResult, ProcessAnalysis


class TextReporter:
    """Generates plain text reports."""

    def generate(self, result: AnalysisResult) -> str:
        lines = []
        lines.append("=" * 78)
        lines.append("  DESKTOP PERFORMANCE ANALYSIS REPORT")
        lines.append("=" * 78)
        lines.append("")

        # Summary
        lines.append("--- SUMMARY ---")
        lines.append(f"  Time range:    {result.time_range[0]}  to  {result.time_range[1]}")
        lines.append(f"  Duration:      {result.duration_min:.0f} minutes")
        lines.append(f"  Idle time:     {result.idle_duration_min:.0f} minutes")
        lines.append(f"  Severity:      {result.severity.upper()}")
        lines.append(f"  Alerts fired:  {len(result.alerts)}")

        if result.hardware_info:
            hw = result.hardware_info
            lines.append("")
            lines.append("--- HARDWARE ---")
            lines.append(f"  CPU:       {hw.get('cpu_model', 'Unknown')}")
            lines.append(f"  Cores:     {hw.get('cpu_cores_physical', '?')} physical, {hw.get('cpu_cores_logical', '?')} logical")
            lines.append(f"  RAM:       {hw.get('ram_total_mb', 0) / 1024:.1f} GB")
            lines.append(f"  Disk:      {hw.get('disk_type', 'Unknown')} ({hw.get('disk_total_gb', 0):.0f} GB)")
            lines.append(f"  OS:        {hw.get('os_version', 'Unknown')}")

        # System timeline summary
        if result.system_timeline:
            lines.append("")
            lines.append("--- SYSTEM RESOURCE TIMELINE ---")
            lines.append(self._timeline_chart(result.system_timeline))

        # Top CPU consumers
        if result.top_cpu_processes:
            lines.append("")
            lines.append("--- TOP CPU CONSUMERS ---")
            lines.append(self._process_table(
                result.top_cpu_processes[:10],
                lambda p: [
                    f"{p.avg_cpu:6.1f}%",
                    f"{p.peak_cpu:6.1f}%",
                    f"{p.avg_ram_mb:8.0f} MB",
                ]
            ))

        # Top RAM consumers
        if result.top_ram_processes:
            lines.append("")
            lines.append("--- TOP MEMORY CONSUMERS ---")
            lines.append(self._process_table(
                result.top_ram_processes[:10],
                lambda p: [
                    f"{p.avg_ram_mb:8.0f} MB",
                    f"{p.peak_ram_mb:8.0f} MB",
                    f"{p.ram_growth_mb:+8.0f} MB",
                ],
                headers=["Process", "Avg RAM", "Peak RAM", "Growth"]
            ))

        # Top Disk consumers
        if result.top_disk_processes:
            lines.append("")
            lines.append("--- TOP DISK I/O CONSUMERS ---")
            total_disk = [(p, p.avg_disk_read_mbps + p.avg_disk_write_mbps)
                          for p in result.top_disk_processes]
            active = [(p, t) for p, t in total_disk if t > 0.01]
            if active:
                lines.append(self._process_table(
                    [p for p, _ in active[:10]],
                    lambda p: [
                        f"{p.avg_disk_read_mbps:7.2f} MB/s",
                        f"{p.avg_disk_write_mbps:7.2f} MB/s",
                        f"{p.peak_disk_mbps:7.2f} MB/s",
                    ],
                    headers=["Process", "Avg Read", "Avg Write", "Peak Total"]
                ))

        # Process deep dive
        if result.process_details:
            lines.append("")
            lines.append("=" * 78)
            lines.append("  PER-PROCESS DEEP DIVE")
            lines.append("=" * 78)
            for pa in result.process_details:
                if pa.avg_cpu < 1 and pa.avg_ram_mb < 50 and \
                   (pa.avg_disk_read_mbps + pa.avg_disk_write_mbps) < 0.1:
                    continue
                lines.append("")
                lines.append(self._process_deep_dive(pa))

        # Alerts
        if result.alerts:
            lines.append("")
            lines.append("--- ALERTS ---")
            for a in result.alerts:
                lines.append(f"  [{a['severity'].upper():8s}] {a['timestamp']} "
                             f"| {a['alert_type']:20s} | {a['description']}")

        # Scheduled tasks
        if result.scheduled_tasks:
            lines.append("")
            lines.append("--- SCHEDULED TASKS THAT RAN ---")
            seen = set()
            for t in result.scheduled_tasks:
                key = t["task_name"]
                if key not in seen:
                    seen.add(key)
                    lines.append(f"  {t['last_run']}  {t['task_name']}  (status: {t['status']})")

        # Power events
        if result.power_events:
            lines.append("")
            lines.append("--- POWER EVENTS ---")
            for e in result.power_events:
                lines.append(f"  {e['timestamp']}  [{e['event_type']}]  {e['description'][:100]}")

        # Root cause
        lines.append("")
        lines.append("=" * 78)
        lines.append("  ROOT CAUSE ANALYSIS")
        lines.append("=" * 78)
        lines.append("")
        for line in result.root_cause.split("\n"):
            lines.append(f"  {line}")

        # Recommendations
        if result.recommendations:
            lines.append("")
            lines.append("=" * 78)
            lines.append("  RECOMMENDATIONS (Priority Order)")
            lines.append("=" * 78)
            lines.append("")
            for i, rec in enumerate(result.recommendations, 1):
                lines.append(f"  {i}. {rec}")
                lines.append("")

        lines.append("")
        lines.append("-" * 78)
        lines.append(f"  Report generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        lines.append(f"  Desktop Monitor v1.0")
        lines.append("-" * 78)

        return "\n".join(lines)

    def _timeline_chart(self, timeline: list) -> str:
        """ASCII chart of CPU, RAM, Disk over time."""
        width = 60
        lines = []
        step = max(1, len(timeline) // width)
        sampled = timeline[::step][:width]

        # CPU line
        lines.append("  CPU %  " + "".join(
            self._bar_char(s["cpu_percent"]) for s in sampled
        ) + f"  (avg {sum(s['cpu_percent'] for s in timeline)/len(timeline):.0f}%)")

        # RAM line
        lines.append("  RAM %  " + "".join(
            self._bar_char(s["ram_percent"]) for s in sampled
        ) + f"  (avg {sum(s['ram_percent'] for s in timeline)/len(timeline):.0f}%)")

        # Disk busy line
        disk_vals = [s.get("disk_busy_percent", 0) for s in sampled]
        if any(v > 0 for v in disk_vals):
            lines.append("  Disk%  " + "".join(
                self._bar_char(v) for v in disk_vals
            ) + f"  (avg {sum(s.get('disk_busy_percent', 0) for s in timeline)/len(timeline):.0f}%)")

        # Time axis
        if sampled:
            lines.append(f"         {sampled[0]['timestamp'][11:16]}"
                         f"{' ' * (len(sampled) - 10)}"
                         f"{sampled[-1]['timestamp'][11:16]}")

        lines.append("         Legend: . <25%  o 25-50%  O 50-75%  # 75-90%  X >90%")
        return "\n".join(lines)

    def _bar_char(self, percent: float) -> str:
        if percent >= 90:
            return "X"
        elif percent >= 75:
            return "#"
        elif percent >= 50:
            return "O"
        elif percent >= 25:
            return "o"
        else:
            return "."

    def _process_table(self, processes: list, col_fn, headers=None) -> str:
        if not processes:
            return "  (no data)"
        if headers is None:
            headers = ["Process", "Avg CPU", "Peak CPU", "Avg RAM"]

        # Build rows
        rows = []
        for p in processes:
            cols = col_fn(p)
            rows.append([p.name[:25]] + cols)

        # Calculate widths
        widths = [max(len(h), max(len(r[i]) for r in rows))
                  for i, h in enumerate(headers)]

        # Format
        header_line = "  " + " | ".join(h.ljust(w) for h, w in zip(headers, widths))
        sep_line = "  " + "-+-".join("-" * w for w in widths)

        lines = [header_line, sep_line]
        for row in rows:
            lines.append("  " + " | ".join(
                v.ljust(w) if i == 0 else v.rjust(w)
                for i, (v, w) in enumerate(zip(row, widths))
            ))
        return "\n".join(lines)

    def _process_deep_dive(self, pa: ProcessAnalysis) -> str:
        lines = []
        lines.append(f"  ### {pa.name}" + (f" ({pa.category})" if pa.category else ""))
        lines.append(f"  What it does:       {pa.description}")
        lines.append(f"  Avg CPU:            {pa.avg_cpu:.1f}%  (peak: {pa.peak_cpu:.1f}%)")
        lines.append(f"  Avg RAM:            {pa.avg_ram_mb:.0f} MB  (peak: {pa.peak_ram_mb:.0f} MB)")
        if pa.ram_growth_mb > 10 or pa.ram_growth_mb < -10:
            lines.append(f"  RAM growth:         {pa.ram_growth_mb:+.0f} MB")
        total_disk = pa.avg_disk_read_mbps + pa.avg_disk_write_mbps
        if total_disk > 0.01:
            lines.append(f"  Avg Disk I/O:       {total_disk:.2f} MB/s  (peak: {pa.peak_disk_mbps:.2f} MB/s)")
        lines.append(f"  Reliability:        {pa.reliability}")
        lines.append(f"  Safe to kill:       {'YES' if pa.safe_to_kill else 'NO'}")
        lines.append(f"  Why it spiked:      {pa.spike_explanation}")
        lines.append(f"  Recommendation:     {pa.recommendation}")
        return "\n".join(lines)


class HtmlReporter:
    """Generates interactive HTML reports with Plotly charts."""

    def generate(self, result: AnalysisResult) -> str:
        severity_colors = {
            "normal": "#22c55e",
            "degraded": "#f59e0b",
            "critical": "#ef4444",
        }
        severity_color = severity_colors.get(result.severity, "#6b7280")

        html_parts = []
        html_parts.append(f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>Desktop Performance Report</title>
<script src="https://cdn.plot.ly/plotly-2.27.0.min.js"></script>
<style>
  body {{ font-family: 'Segoe UI', system-ui, sans-serif; margin: 0; padding: 20px; background: #0f172a; color: #e2e8f0; }}
  .container {{ max-width: 1200px; margin: 0 auto; }}
  h1 {{ color: #f8fafc; border-bottom: 2px solid #334155; padding-bottom: 10px; }}
  h2 {{ color: #94a3b8; margin-top: 40px; border-bottom: 1px solid #1e293b; padding-bottom: 8px; }}
  h3 {{ color: #cbd5e1; }}
  .summary-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 16px; margin: 20px 0; }}
  .summary-card {{ background: #1e293b; border-radius: 8px; padding: 16px; border-left: 4px solid #3b82f6; }}
  .summary-card.severity {{ border-left-color: {severity_color}; }}
  .card-label {{ font-size: 12px; color: #64748b; text-transform: uppercase; }}
  .card-value {{ font-size: 24px; font-weight: bold; margin-top: 4px; }}
  .chart {{ background: #1e293b; border-radius: 8px; padding: 16px; margin: 20px 0; }}
  table {{ width: 100%; border-collapse: collapse; margin: 16px 0; }}
  th {{ background: #1e293b; color: #94a3b8; padding: 10px 12px; text-align: left; font-size: 13px; text-transform: uppercase; }}
  td {{ padding: 10px 12px; border-bottom: 1px solid #1e293b; }}
  tr:hover {{ background: #1e293b; }}
  .process-card {{ background: #1e293b; border-radius: 8px; padding: 20px; margin: 16px 0; }}
  .process-card h3 {{ margin-top: 0; }}
  .badge {{ display: inline-block; padding: 2px 8px; border-radius: 4px; font-size: 12px; font-weight: bold; }}
  .badge-essential {{ background: #dc2626; color: white; }}
  .badge-recommended {{ background: #2563eb; color: white; }}
  .badge-optional {{ background: #059669; color: white; }}
  .badge-suspicious {{ background: #d97706; color: white; }}
  .root-cause {{ background: #1e293b; border-radius: 8px; padding: 24px; margin: 20px 0; border-left: 4px solid {severity_color}; white-space: pre-wrap; line-height: 1.8; }}
  .rec-list {{ list-style: none; padding: 0; }}
  .rec-list li {{ background: #1e293b; padding: 12px 16px; margin: 8px 0; border-radius: 6px; border-left: 3px solid #3b82f6; }}
  .alert-row {{ padding: 8px 12px; margin: 4px 0; border-radius: 4px; }}
  .alert-critical {{ background: rgba(239, 68, 68, 0.15); border-left: 3px solid #ef4444; }}
  .alert-warning {{ background: rgba(245, 158, 11, 0.15); border-left: 3px solid #f59e0b; }}
  .alert-info {{ background: rgba(59, 130, 246, 0.15); border-left: 3px solid #3b82f6; }}
  .metric-row {{ display: flex; gap: 24px; margin: 8px 0; flex-wrap: wrap; }}
  .metric {{ }}
  .metric-label {{ font-size: 12px; color: #64748b; }}
  .metric-value {{ font-size: 16px; font-weight: 600; }}
</style>
</head>
<body>
<div class="container">
<h1>Desktop Performance Report</h1>
""")

        # Summary cards
        html_parts.append('<div class="summary-grid">')
        html_parts.append(self._summary_card("Time Range",
            f"{result.time_range[0]}<br>to {result.time_range[1]}"))
        html_parts.append(self._summary_card("Duration", f"{result.duration_min:.0f} min"))
        html_parts.append(self._summary_card("Idle Time", f"{result.idle_duration_min:.0f} min"))
        html_parts.append(f'<div class="summary-card severity"><div class="card-label">Severity</div>'
                          f'<div class="card-value" style="color:{severity_color}">'
                          f'{result.severity.upper()}</div></div>')
        html_parts.append(self._summary_card("Alerts", str(len(result.alerts))))

        if result.hardware_info:
            hw = result.hardware_info
            html_parts.append(self._summary_card("Disk Type", hw.get("disk_type", "Unknown")))
            html_parts.append(self._summary_card("RAM",
                f"{hw.get('ram_total_mb', 0)/1024:.0f} GB"))
        html_parts.append('</div>')

        # Timeline chart
        if result.system_timeline:
            html_parts.append('<h2>System Resource Timeline</h2>')
            html_parts.append('<div class="chart" id="timeline-chart"></div>')
            html_parts.append(self._timeline_chart_js(result.system_timeline))

        # Top consumers table
        if result.top_cpu_processes:
            html_parts.append('<h2>Top Resource Consumers</h2>')
            html_parts.append(self._consumers_table(result))

        # Process deep dive
        significant = [p for p in result.process_details
                       if p.avg_cpu >= 1 or p.avg_ram_mb >= 50 or
                       (p.avg_disk_read_mbps + p.avg_disk_write_mbps) >= 0.1]
        if significant:
            html_parts.append('<h2>Per-Process Deep Dive</h2>')
            for pa in significant:
                html_parts.append(self._process_card(pa))

        # Alerts
        if result.alerts:
            html_parts.append('<h2>Alerts</h2>')
            for a in result.alerts:
                css_class = f"alert-{a['severity']}"
                html_parts.append(
                    f'<div class="alert-row {css_class}">'
                    f'<strong>[{a["severity"].upper()}]</strong> '
                    f'{a["timestamp"]} &mdash; {a["alert_type"]} &mdash; '
                    f'{self._esc(a["description"])}</div>'
                )

        # Root cause
        html_parts.append('<h2>Root Cause Analysis</h2>')
        html_parts.append(f'<div class="root-cause">{self._esc(result.root_cause)}</div>')

        # Recommendations
        if result.recommendations:
            html_parts.append('<h2>Recommendations</h2>')
            html_parts.append('<ol class="rec-list">')
            for rec in result.recommendations:
                html_parts.append(f'<li>{self._esc(rec)}</li>')
            html_parts.append('</ol>')

        html_parts.append(f"""
<hr style="border-color: #334155; margin-top: 40px;">
<p style="color: #475569; font-size: 13px;">
  Report generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | Desktop Monitor v1.0
</p>
</div>
</body>
</html>""")

        return "\n".join(html_parts)

    def _esc(self, text: str) -> str:
        return (text.replace("&", "&amp;").replace("<", "&lt;")
                .replace(">", "&gt;").replace("\n", "<br>"))

    def _summary_card(self, label: str, value: str) -> str:
        return (f'<div class="summary-card"><div class="card-label">{label}</div>'
                f'<div class="card-value">{value}</div></div>')

    def _timeline_chart_js(self, timeline: list) -> str:
        timestamps = [s["timestamp"] for s in timeline]
        cpu = [s["cpu_percent"] for s in timeline]
        ram = [s["ram_percent"] for s in timeline]
        disk = [s.get("disk_busy_percent", 0) for s in timeline]
        idle = [s["is_user_idle"] for s in timeline]

        return f"""<script>
        Plotly.newPlot('timeline-chart', [
            {{ x: {timestamps}, y: {cpu}, name: 'CPU %', type: 'scatter',
               line: {{ color: '#3b82f6', width: 2 }} }},
            {{ x: {timestamps}, y: {ram}, name: 'RAM %', type: 'scatter',
               line: {{ color: '#22c55e', width: 2 }} }},
            {{ x: {timestamps}, y: {disk}, name: 'Disk Busy %', type: 'scatter',
               line: {{ color: '#f59e0b', width: 2 }} }},
            {{ x: {timestamps}, y: {[v * 100 for v in idle]}, name: 'User Idle',
               type: 'scatter', fill: 'tozeroy',
               line: {{ color: '#6366f1', width: 0 }},
               fillcolor: 'rgba(99,102,241,0.1)' }},
        ], {{
            paper_bgcolor: '#1e293b', plot_bgcolor: '#1e293b',
            font: {{ color: '#94a3b8' }},
            xaxis: {{ gridcolor: '#334155' }},
            yaxis: {{ gridcolor: '#334155', title: '%', range: [0, 105] }},
            legend: {{ orientation: 'h', y: -0.15 }},
            margin: {{ t: 20, r: 20, b: 60, l: 50 }},
            hovermode: 'x unified',
        }}, {{ responsive: true }});
        </script>"""

    def _consumers_table(self, result: AnalysisResult) -> str:
        # Merge top lists, deduplicate by name
        seen = set()
        merged = []
        for p in (result.top_cpu_processes + result.top_ram_processes + result.top_disk_processes):
            if p.name not in seen and (p.avg_cpu >= 0.5 or p.avg_ram_mb >= 30):
                seen.add(p.name)
                merged.append(p)

        merged.sort(key=lambda p: p.avg_cpu, reverse=True)

        rows = ""
        for p in merged[:20]:
            total_disk = p.avg_disk_read_mbps + p.avg_disk_write_mbps
            rows += f"""<tr>
                <td><strong>{self._esc(p.name)}</strong></td>
                <td>{p.avg_cpu:.1f}%</td>
                <td>{p.peak_cpu:.1f}%</td>
                <td>{p.avg_ram_mb:.0f} MB</td>
                <td>{p.peak_ram_mb:.0f} MB</td>
                <td>{total_disk:.2f} MB/s</td>
            </tr>"""

        return f"""<table>
            <thead><tr>
                <th>Process</th><th>Avg CPU</th><th>Peak CPU</th>
                <th>Avg RAM</th><th>Peak RAM</th><th>Disk I/O</th>
            </tr></thead>
            <tbody>{rows}</tbody>
        </table>"""

    def _process_card(self, pa: ProcessAnalysis) -> str:
        badge_class = {
            "ESSENTIAL": "badge-essential",
            "RECOMMENDED": "badge-recommended",
            "OPTIONAL": "badge-optional",
            "SUSPICIOUS": "badge-suspicious",
        }.get(pa.reliability, "badge-optional")

        total_disk = pa.avg_disk_read_mbps + pa.avg_disk_write_mbps

        return f"""<div class="process-card">
            <h3>{self._esc(pa.name)}
                <span class="badge {badge_class}">{pa.reliability}</span>
                {'<span class="badge badge-optional">Safe to kill</span>' if pa.safe_to_kill else ''}
            </h3>
            <p style="color:#94a3b8">{self._esc(pa.description)}</p>
            <div class="metric-row">
                <div class="metric"><div class="metric-label">Avg CPU</div><div class="metric-value">{pa.avg_cpu:.1f}%</div></div>
                <div class="metric"><div class="metric-label">Peak CPU</div><div class="metric-value">{pa.peak_cpu:.1f}%</div></div>
                <div class="metric"><div class="metric-label">Avg RAM</div><div class="metric-value">{pa.avg_ram_mb:.0f} MB</div></div>
                <div class="metric"><div class="metric-label">Peak RAM</div><div class="metric-value">{pa.peak_ram_mb:.0f} MB</div></div>
                <div class="metric"><div class="metric-label">Disk I/O</div><div class="metric-value">{total_disk:.2f} MB/s</div></div>
                <div class="metric"><div class="metric-label">RAM Growth</div><div class="metric-value">{pa.ram_growth_mb:+.0f} MB</div></div>
            </div>
            <p><strong>Why it spiked:</strong> {self._esc(pa.spike_explanation)}</p>
            <p><strong>Recommendation:</strong> {self._esc(pa.recommendation)}</p>
        </div>"""


def save_report(result: AnalysisResult, reports_dir: str, fmt: str = "both") -> list:
    """Generate and save report files. Returns list of saved file paths."""
    Path(reports_dir).mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    saved = []

    if fmt in ("text", "both"):
        text_path = os.path.join(reports_dir, f"report_{ts}.txt")
        text = TextReporter().generate(result)
        with open(text_path, "w", encoding="utf-8") as f:
            f.write(text)
        saved.append(text_path)

    if fmt in ("html", "both"):
        html_path = os.path.join(reports_dir, f"report_{ts}.html")
        html = HtmlReporter().generate(result)
        with open(html_path, "w", encoding="utf-8") as f:
            f.write(html)
        saved.append(html_path)

    return saved
