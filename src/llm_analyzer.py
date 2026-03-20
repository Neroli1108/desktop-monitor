"""
LLM-powered report analysis.
Supports OpenAI, Anthropic (Claude), Google Gemini, and custom OpenAI-compatible providers.
Uses only stdlib (urllib) — no extra dependencies.
"""

import json
import os
import urllib.request
import urllib.error
import ssl
from typing import Callable, Optional


# ─── System Prompt ───────────────────────────────────────────────────────────

SYSTEM_PROMPT = """\
You are a Windows desktop performance expert. You receive performance monitoring \
reports from a tool that tracks CPU, RAM, disk I/O, network, and per-process metrics.

Analyze the report and provide:

1. **Health Summary** — Overall system health in 2-3 sentences.
2. **Critical Issues** — The most important problems, ranked by impact.
3. **Root Cause Deep Dive** — Explain *why* these issues are occurring in plain language.
4. **Actionable Fixes** — Specific, step-by-step recommendations the user can follow immediately.
5. **Patterns & Trends** — Any concerning trends (memory leaks, recurring spikes, resource contention).

Be concise, practical, and specific. Reference actual process names and numbers \
from the report. Avoid generic advice — tailor everything to this specific system. \
If the system looks healthy, say so briefly and highlight anything worth watching."""


# ─── Provider Registry ───────────────────────────────────────────────────────

PROVIDERS = {
    "openai": {
        "name": "OpenAI (ChatGPT)",
        "default_model": "gpt-4o",
        "models": ["gpt-4o", "gpt-4o-mini", "gpt-4.1", "gpt-4.1-mini", "gpt-4.1-nano", "o3-mini"],
        "env_key": "OPENAI_API_KEY",
    },
    "anthropic": {
        "name": "Anthropic (Claude)",
        "default_model": "claude-sonnet-4-20250514",
        "models": ["claude-sonnet-4-20250514", "claude-opus-4-20250514", "claude-haiku-4-5-20251001"],
        "env_key": "ANTHROPIC_API_KEY",
    },
    "gemini": {
        "name": "Google (Gemini)",
        "default_model": "gemini-2.0-flash",
        "models": ["gemini-2.0-flash", "gemini-2.5-flash", "gemini-2.5-pro"],
        "env_key": "GEMINI_API_KEY",
    },
    "custom": {
        "name": "Custom (OpenAI-compatible)",
        "default_model": "",
        "models": [],
        "env_key": "",
    },
}


def get_provider_names() -> list:
    """Return list of (provider_id, display_name) tuples."""
    return [(k, v["name"]) for k, v in PROVIDERS.items()]


def get_models_for_provider(provider: str) -> list:
    return PROVIDERS.get(provider, {}).get("models", [])


def get_default_model(provider: str) -> str:
    return PROVIDERS.get(provider, {}).get("default_model", "")


def resolve_api_key(provider: str, config_key: str) -> str:
    """Resolve API key: config value first, then environment variable."""
    if config_key:
        return config_key
    env_var = PROVIDERS.get(provider, {}).get("env_key", "")
    if env_var:
        return os.environ.get(env_var, "")
    return ""


# ─── SSL context (for systems with cert issues) ─────────────────────────────

def _make_ssl_context():
    ctx = ssl.create_default_context()
    return ctx


# ─── LLM Analyzer ───────────────────────────────────────────────────────────

class LLMAnalyzer:
    """Sends a performance report to an LLM and returns the analysis."""

    def __init__(self, provider: str, api_key: str, model: str = "",
                 base_url: str = "", timeout: int = 120):
        self.provider = provider
        self.api_key = api_key
        self.model = model or get_default_model(provider)
        self.base_url = base_url.rstrip("/") if base_url else ""
        self.timeout = timeout

    def analyze(self, report_text: str) -> str:
        """Send report to LLM and return the full analysis text."""
        if not self.api_key:
            env_var = PROVIDERS.get(self.provider, {}).get("env_key", "")
            hint = f" Set it in Settings or via ${env_var} environment variable." if env_var else ""
            raise ValueError(f"No API key configured for {self.provider}.{hint}")

        if not self.model:
            raise ValueError(f"No model specified for {self.provider}.")

        # Truncate extremely long reports
        if len(report_text) > 60000:
            report_text = report_text[:60000] + "\n\n[... report truncated ...]"

        user_msg = f"Analyze this desktop performance monitoring report:\n\n{report_text}"

        dispatch = {
            "openai": self._call_openai,
            "anthropic": self._call_anthropic,
            "gemini": self._call_gemini,
            "custom": self._call_openai,  # custom uses OpenAI-compatible API
        }

        fn = dispatch.get(self.provider)
        if not fn:
            raise ValueError(f"Unknown provider: {self.provider}")

        return fn(user_msg)

    def analyze_stream(self, report_text: str,
                       on_chunk: Callable[[str], None],
                       on_done: Optional[Callable[[], None]] = None,
                       on_error: Optional[Callable[[str], None]] = None):
        """Stream analysis to callbacks. Falls back to non-streaming if needed."""
        try:
            if not self.api_key:
                env_var = PROVIDERS.get(self.provider, {}).get("env_key", "")
                hint = f" Set it in Settings or via ${env_var}." if env_var else ""
                raise ValueError(f"No API key for {self.provider}.{hint}")

            if not self.model:
                raise ValueError(f"No model specified for {self.provider}.")

            if len(report_text) > 60000:
                report_text = report_text[:60000] + "\n\n[... report truncated ...]"

            user_msg = f"Analyze this desktop performance monitoring report:\n\n{report_text}"

            if self.provider in ("openai", "custom"):
                self._stream_openai(user_msg, on_chunk)
            elif self.provider == "anthropic":
                self._stream_anthropic(user_msg, on_chunk)
            else:
                # Gemini and others: non-streaming fallback
                result = self.analyze(report_text)
                on_chunk(result)

            if on_done:
                on_done()

        except Exception as e:
            if on_error:
                on_error(self._format_error(e))
            else:
                raise

    # ─── OpenAI / OpenAI-compatible ──────────────────────────────────────

    def _call_openai(self, user_msg: str) -> str:
        url = (self.base_url or "https://api.openai.com/v1") + "/chat/completions"

        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_msg},
            ],
            "temperature": 0.3,
        }

        data = self._http_post(url, payload, {
            "Authorization": f"Bearer {self.api_key}",
        })

        return data["choices"][0]["message"]["content"]

    def _stream_openai(self, user_msg: str, on_chunk: Callable):
        url = (self.base_url or "https://api.openai.com/v1") + "/chat/completions"

        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_msg},
            ],
            "temperature": 0.3,
            "stream": True,
        }

        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }

        req = urllib.request.Request(url,
                                     data=json.dumps(payload).encode("utf-8"),
                                     headers=headers, method="POST")

        with urllib.request.urlopen(req, timeout=self.timeout,
                                     context=_make_ssl_context()) as resp:
            for raw_line in resp:
                line = raw_line.decode("utf-8").strip()
                if not line.startswith("data: "):
                    continue
                data_str = line[6:]
                if data_str == "[DONE]":
                    break
                try:
                    chunk = json.loads(data_str)
                    delta = chunk.get("choices", [{}])[0].get("delta", {})
                    text = delta.get("content", "")
                    if text:
                        on_chunk(text)
                except (json.JSONDecodeError, IndexError, KeyError):
                    continue

    # ─── Anthropic (Claude) ──────────────────────────────────────────────

    def _call_anthropic(self, user_msg: str) -> str:
        url = "https://api.anthropic.com/v1/messages"

        payload = {
            "model": self.model,
            "max_tokens": 4096,
            "system": SYSTEM_PROMPT,
            "messages": [{"role": "user", "content": user_msg}],
        }

        data = self._http_post(url, payload, {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
        })

        return data["content"][0]["text"]

    def _stream_anthropic(self, user_msg: str, on_chunk: Callable):
        url = "https://api.anthropic.com/v1/messages"

        payload = {
            "model": self.model,
            "max_tokens": 4096,
            "system": SYSTEM_PROMPT,
            "messages": [{"role": "user", "content": user_msg}],
            "stream": True,
        }

        headers = {
            "Content-Type": "application/json",
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
        }

        req = urllib.request.Request(url,
                                     data=json.dumps(payload).encode("utf-8"),
                                     headers=headers, method="POST")

        with urllib.request.urlopen(req, timeout=self.timeout,
                                     context=_make_ssl_context()) as resp:
            for raw_line in resp:
                line = raw_line.decode("utf-8").strip()
                if not line.startswith("data: "):
                    continue
                try:
                    data = json.loads(line[6:])
                    evt_type = data.get("type", "")
                    if evt_type == "content_block_delta":
                        text = data.get("delta", {}).get("text", "")
                        if text:
                            on_chunk(text)
                    elif evt_type == "message_stop":
                        break
                except (json.JSONDecodeError, KeyError):
                    continue

    # ─── Google Gemini ───────────────────────────────────────────────────

    def _call_gemini(self, user_msg: str) -> str:
        url = (f"https://generativelanguage.googleapis.com/v1beta/"
               f"models/{self.model}:generateContent?key={self.api_key}")

        payload = {
            "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [{"parts": [{"text": user_msg}]}],
            "generationConfig": {"temperature": 0.3},
        }

        data = self._http_post_raw(url, payload)
        return data["candidates"][0]["content"]["parts"][0]["text"]

    # ─── HTTP helpers ────────────────────────────────────────────────────

    def _http_post(self, url: str, payload: dict, extra_headers: dict) -> dict:
        headers = {"Content-Type": "application/json"}
        headers.update(extra_headers)

        req = urllib.request.Request(url,
                                     data=json.dumps(payload).encode("utf-8"),
                                     headers=headers, method="POST")

        try:
            with urllib.request.urlopen(req, timeout=self.timeout,
                                         context=_make_ssl_context()) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"API error {e.code}: {self._extract_error(body)}") from None

    def _http_post_raw(self, url: str, payload: dict) -> dict:
        """POST without auth header (key is in URL for Gemini)."""
        headers = {"Content-Type": "application/json"}
        req = urllib.request.Request(url,
                                     data=json.dumps(payload).encode("utf-8"),
                                     headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout,
                                         context=_make_ssl_context()) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"API error {e.code}: {self._extract_error(body)}") from None

    @staticmethod
    def _extract_error(body: str) -> str:
        """Try to pull a readable message from an API error response."""
        try:
            data = json.loads(body)
            # OpenAI format
            if "error" in data and "message" in data["error"]:
                return data["error"]["message"]
            # Anthropic format
            if "error" in data and "message" in data["error"]:
                return data["error"]["message"]
            # Gemini format
            if "error" in data and "message" in data["error"]:
                return data["error"]["message"]
        except Exception:
            pass
        return body[:300]

    @staticmethod
    def _format_error(e: Exception) -> str:
        msg = str(e)
        if isinstance(e, urllib.error.URLError):
            if isinstance(e.reason, ConnectionRefusedError):
                return "Connection refused. Check the API URL."
            return f"Network error: {e.reason}"
        if isinstance(e, TimeoutError):
            return "Request timed out. The API may be slow or the report too large."
        return msg
