import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path


class Storage:
    def __init__(self, db_path: str):
        self.db_path = db_path
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    @contextmanager
    def connection(self):
        conn = self._connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self):
        with self.connection() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS hardware_info (
                    id INTEGER PRIMARY KEY,
                    captured_at TEXT DEFAULT (datetime('now','localtime')),
                    cpu_model TEXT,
                    cpu_cores_physical INTEGER,
                    cpu_cores_logical INTEGER,
                    ram_total_mb REAL,
                    disk_type TEXT,
                    disk_total_gb REAL,
                    os_version TEXT
                );

                CREATE TABLE IF NOT EXISTS system_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT DEFAULT (datetime('now','localtime')),
                    cpu_percent REAL,
                    cpu_freq_mhz REAL,
                    ram_used_mb REAL,
                    ram_total_mb REAL,
                    ram_percent REAL,
                    swap_used_mb REAL,
                    swap_total_mb REAL,
                    disk_read_bytes_sec REAL,
                    disk_write_bytes_sec REAL,
                    disk_busy_percent REAL,
                    disk_queue_length REAL,
                    net_sent_bytes_sec REAL,
                    net_recv_bytes_sec REAL,
                    page_faults_sec REAL,
                    is_user_idle INTEGER DEFAULT 0,
                    idle_duration_sec INTEGER DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS process_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    snapshot_id INTEGER REFERENCES system_snapshots(id),
                    pid INTEGER,
                    name TEXT,
                    exe_path TEXT,
                    cmdline TEXT,
                    cpu_percent REAL,
                    memory_rss_mb REAL,
                    memory_vms_mb REAL,
                    thread_count INTEGER,
                    disk_read_bytes_sec REAL,
                    disk_write_bytes_sec REAL,
                    page_faults REAL,
                    net_connections INTEGER,
                    status TEXT,
                    create_time TEXT,
                    parent_pid INTEGER
                );

                CREATE TABLE IF NOT EXISTS alerts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT DEFAULT (datetime('now','localtime')),
                    alert_type TEXT,
                    severity TEXT,
                    pid INTEGER,
                    process_name TEXT,
                    description TEXT,
                    metric_value REAL,
                    threshold REAL
                );

                CREATE TABLE IF NOT EXISTS scheduled_task_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT DEFAULT (datetime('now','localtime')),
                    task_name TEXT,
                    task_path TEXT,
                    last_run TEXT,
                    result_code INTEGER,
                    status TEXT
                );

                CREATE TABLE IF NOT EXISTS power_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT,
                    event_type TEXT,
                    description TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_sys_snap_ts ON system_snapshots(timestamp);
                CREATE INDEX IF NOT EXISTS idx_proc_snap_sid ON process_snapshots(snapshot_id);
                CREATE INDEX IF NOT EXISTS idx_proc_snap_name ON process_snapshots(name);
                CREATE INDEX IF NOT EXISTS idx_alerts_ts ON alerts(timestamp);
                CREATE INDEX IF NOT EXISTS idx_alerts_type ON alerts(alert_type);
            """)

    def insert_system_snapshot(self, data: dict) -> int:
        with self.connection() as conn:
            cursor = conn.execute("""
                INSERT INTO system_snapshots (
                    timestamp, cpu_percent, cpu_freq_mhz,
                    ram_used_mb, ram_total_mb, ram_percent,
                    swap_used_mb, swap_total_mb,
                    disk_read_bytes_sec, disk_write_bytes_sec,
                    disk_busy_percent, disk_queue_length,
                    net_sent_bytes_sec, net_recv_bytes_sec,
                    page_faults_sec, is_user_idle, idle_duration_sec
                ) VALUES (
                    :timestamp, :cpu_percent, :cpu_freq_mhz,
                    :ram_used_mb, :ram_total_mb, :ram_percent,
                    :swap_used_mb, :swap_total_mb,
                    :disk_read_bytes_sec, :disk_write_bytes_sec,
                    :disk_busy_percent, :disk_queue_length,
                    :net_sent_bytes_sec, :net_recv_bytes_sec,
                    :page_faults_sec, :is_user_idle, :idle_duration_sec
                )
            """, data)
            return cursor.lastrowid

    def insert_process_snapshots(self, snapshot_id: int, processes: list):
        with self.connection() as conn:
            for p in processes:
                p["snapshot_id"] = snapshot_id
            conn.executemany("""
                INSERT INTO process_snapshots (
                    snapshot_id, pid, name, exe_path, cmdline,
                    cpu_percent, memory_rss_mb, memory_vms_mb,
                    thread_count, disk_read_bytes_sec, disk_write_bytes_sec,
                    page_faults, net_connections, status,
                    create_time, parent_pid
                ) VALUES (
                    :snapshot_id, :pid, :name, :exe_path, :cmdline,
                    :cpu_percent, :memory_rss_mb, :memory_vms_mb,
                    :thread_count, :disk_read_bytes_sec, :disk_write_bytes_sec,
                    :page_faults, :net_connections, :status,
                    :create_time, :parent_pid
                )
            """, processes)

    def insert_alert(self, data: dict):
        with self.connection() as conn:
            conn.execute("""
                INSERT INTO alerts (
                    timestamp, alert_type, severity, pid,
                    process_name, description, metric_value, threshold
                ) VALUES (
                    :timestamp, :alert_type, :severity, :pid,
                    :process_name, :description, :metric_value, :threshold
                )
            """, data)

    def insert_hardware_info(self, data: dict):
        with self.connection() as conn:
            conn.execute("DELETE FROM hardware_info")
            conn.execute("""
                INSERT INTO hardware_info (
                    cpu_model, cpu_cores_physical, cpu_cores_logical,
                    ram_total_mb, disk_type, disk_total_gb, os_version
                ) VALUES (
                    :cpu_model, :cpu_cores_physical, :cpu_cores_logical,
                    :ram_total_mb, :disk_type, :disk_total_gb, :os_version
                )
            """, data)

    def insert_power_event(self, data: dict):
        with self.connection() as conn:
            conn.execute("""
                INSERT INTO power_events (timestamp, event_type, description)
                VALUES (:timestamp, :event_type, :description)
            """, data)

    def insert_scheduled_task_event(self, data: dict):
        with self.connection() as conn:
            conn.execute("""
                INSERT INTO scheduled_task_events (
                    timestamp, task_name, task_path, last_run, result_code, status
                ) VALUES (
                    :timestamp, :task_name, :task_path, :last_run, :result_code, :status
                )
            """, data)

    def get_system_snapshots(self, from_ts: str, to_ts: str) -> list:
        with self.connection() as conn:
            rows = conn.execute("""
                SELECT * FROM system_snapshots
                WHERE timestamp BETWEEN ? AND ?
                ORDER BY timestamp
            """, (from_ts, to_ts)).fetchall()
            return [dict(r) for r in rows]

    def get_process_snapshots(self, from_ts: str, to_ts: str) -> list:
        with self.connection() as conn:
            rows = conn.execute("""
                SELECT ps.* FROM process_snapshots ps
                JOIN system_snapshots ss ON ps.snapshot_id = ss.id
                WHERE ss.timestamp BETWEEN ? AND ?
                ORDER BY ss.timestamp
            """, (from_ts, to_ts)).fetchall()
            return [dict(r) for r in rows]

    def get_process_snapshots_by_name(self, name: str, from_ts: str, to_ts: str) -> list:
        with self.connection() as conn:
            rows = conn.execute("""
                SELECT ps.*, ss.timestamp as snap_time FROM process_snapshots ps
                JOIN system_snapshots ss ON ps.snapshot_id = ss.id
                WHERE ps.name = ? AND ss.timestamp BETWEEN ? AND ?
                ORDER BY ss.timestamp
            """, (name, from_ts, to_ts)).fetchall()
            return [dict(r) for r in rows]

    def get_alerts(self, from_ts: str, to_ts: str) -> list:
        with self.connection() as conn:
            rows = conn.execute("""
                SELECT * FROM alerts
                WHERE timestamp BETWEEN ? AND ?
                ORDER BY timestamp
            """, (from_ts, to_ts)).fetchall()
            return [dict(r) for r in rows]

    def get_hardware_info(self) -> dict:
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM hardware_info LIMIT 1").fetchone()
            return dict(row) if row else {}

    def get_last_idle_period(self) -> tuple:
        with self.connection() as conn:
            rows = conn.execute("""
                SELECT timestamp, is_user_idle FROM system_snapshots
                ORDER BY timestamp DESC LIMIT 500
            """).fetchall()

        if not rows:
            return None, None

        idle_end = None
        idle_start = None
        found_active = False

        for row in rows:
            if not found_active and row["is_user_idle"] == 0:
                found_active = True
                idle_end = row["timestamp"]
            elif found_active and row["is_user_idle"] == 1:
                idle_start = row["timestamp"]
            elif found_active and row["is_user_idle"] == 0 and idle_start:
                break

        return idle_start, idle_end

    def get_power_events(self, from_ts: str, to_ts: str) -> list:
        with self.connection() as conn:
            rows = conn.execute("""
                SELECT * FROM power_events
                WHERE timestamp BETWEEN ? AND ?
                ORDER BY timestamp
            """, (from_ts, to_ts)).fetchall()
            return [dict(r) for r in rows]

    def get_scheduled_task_events(self, from_ts: str, to_ts: str) -> list:
        with self.connection() as conn:
            rows = conn.execute("""
                SELECT * FROM scheduled_task_events
                WHERE timestamp BETWEEN ? AND ?
                ORDER BY timestamp
            """, (from_ts, to_ts)).fetchall()
            return [dict(r) for r in rows]

    def prune_old_data(self, retention_days: int):
        with self.connection() as conn:
            cutoff = f"datetime('now','localtime','-{retention_days} days')"
            conn.execute(f"DELETE FROM process_snapshots WHERE snapshot_id IN (SELECT id FROM system_snapshots WHERE timestamp < {cutoff})")
            conn.execute(f"DELETE FROM system_snapshots WHERE timestamp < {cutoff}")
            conn.execute(f"DELETE FROM alerts WHERE timestamp < {cutoff}")
            conn.execute(f"DELETE FROM power_events WHERE timestamp < {cutoff}")
            conn.execute(f"DELETE FROM scheduled_task_events WHERE timestamp < {cutoff}")
            conn.execute("PRAGMA optimize")
