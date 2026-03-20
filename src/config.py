import json
import os
from pathlib import Path

DEFAULT_CONFIG = {
    "snapshot_interval_sec": 30,
    "spike_interval_sec": 10,
    "cpu_spike_threshold": 80.0,
    "ram_spike_threshold": 85.0,
    "alert_cpu_hog_percent": 50.0,
    "alert_cpu_hog_duration_sec": 120,
    "alert_memory_hog_mb": 1024,
    "alert_ram_system_percent": 90.0,
    "alert_memory_leak_growth_mb": 200,
    "alert_memory_leak_window_min": 30,
    "alert_disk_thrash_mbps": 100,
    "alert_disk_thrash_duration_sec": 60,
    "alert_runaway_threads": 100,
    "alert_hung_process_min": 5,
    "alert_idle_wake_cpu_low": 20.0,
    "alert_idle_wake_cpu_high": 70.0,
    "retention_days": 7,
    "db_path": None,
    "reports_dir": None,
    # LLM analysis settings (per-provider keys so switching is seamless)
    "llm_provider": "openai",
    "llm_openai_key": "",
    "llm_openai_model": "gpt-4o",
    "llm_anthropic_key": "",
    "llm_anthropic_model": "claude-sonnet-4-20250514",
    "llm_gemini_key": "",
    "llm_gemini_model": "gemini-2.0-flash",
    "llm_custom_key": "",
    "llm_custom_model": "",
    "llm_custom_url": "",
}


class Config:
    def __init__(self, base_dir: str = None):
        if base_dir is None:
            base_dir = str(Path(__file__).parent.parent)
        self.base_dir = Path(base_dir)
        self.config_path = self.base_dir / "config.json"
        self.data_dir = self.base_dir / "data"
        self.reports_dir = self.base_dir / "reports"
        self._config = dict(DEFAULT_CONFIG)
        self._load()

    def _load(self):
        if self.config_path.exists():
            with open(self.config_path, "r") as f:
                user_config = json.load(f)
            self._config.update(user_config)

        if self._config["db_path"] is None:
            self._config["db_path"] = str(self.data_dir / "monitor.db")
        if self._config["reports_dir"] is None:
            self._config["reports_dir"] = str(self.reports_dir)

        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.reports_dir.mkdir(parents=True, exist_ok=True)

    def save(self):
        with open(self.config_path, "w") as f:
            json.dump(self._config, f, indent=2)

    def get(self, key: str):
        return self._config[key]

    def set(self, key: str, value):
        self._config[key] = value

    @property
    def db_path(self) -> str:
        return self._config["db_path"]

    @property
    def snapshot_interval(self) -> int:
        return self._config["snapshot_interval_sec"]

    @property
    def spike_interval(self) -> int:
        return self._config["spike_interval_sec"]
