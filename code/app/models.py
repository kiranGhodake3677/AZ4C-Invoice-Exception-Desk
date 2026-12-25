"""Groq and Gemini model calls with retries, safe JSON parsing and audit logging."""
from __future__ import annotations

import hashlib
import json
import os
import time
from typing import Any


from .config import (
    GEMINI_MODEL,
    GROQ_MODEL,
    LLM_MODE,
    MAX_LLM_ATTEMPTS,
    MODEL_LOG,
    MODEL_RATES,
)
from .logging_utils import append_jsonl, utc_now


class ModelRouter:
    """Routes planner/agents only to Groq or Gemini. Missing keys are safe."""

    def __init__(self, trace_id: str, provider_override: str | None = None):
        self.trace_id = trace_id
        self.provider_override = provider_override
        self.clients: dict[str, Any] = {}

    @staticmethod
    def _provider_config(provider: str) -> tuple[str | None, str, str]:
        if provider == "groq":
            return (
                os.environ.get("GROQ_API_KEY"),
                os.environ.get("GROQ_BASE_URL", "https://api.groq.com").rstrip("/") + "/openai/v1",
                GROQ_MODEL,
            )
        if provider == "gemini":
            return (
                os.environ.get("GEMINI_API_KEY"),
                os.environ.get("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com").rstrip("/") + "/v1beta/openai/",
                GEMINI_MODEL,
            )
        raise ValueError(f"Unsupported model provider: {provider}")

    def _available(self, provider: str) -> bool:
        key, _, _ = self._provider_config(provider)
        return bool(key)

    def _preference(self, role: str, agent_name: str | None = None) -> list[str]:
        if self.provider_override:
            return [self.provider_override]
        # Spread parallel work over both permitted providers to reduce rate-limit
        # pressure. If one key is absent, the router falls back to the other.
        if role == "orchestrator":
            return ["groq", "gemini"]
        preferred = {
            "duplicate": "gemini",
            "vendor_risk": "groq",
            "receiving": "gemini",
            "pricing": "groq",
            "tax": "gemini",
            "document_guard": "groq",
            "po_lookup": "gemini",
        }.get(agent_name or "", "gemini")
        other = "groq" if preferred == "gemini" else "gemini"
        return [preferred, other]

    def _client(self, provider: str) -> tuple[Any, str]:
        from openai import OpenAI

        key, base_url, model = self._provider_config(provider)
        if not key:
            raise RuntimeError(f"{provider} API key is not configured")
        if provider not in self.clients:
            self.clients[provider] = OpenAI(api_key=key, base_url=base_url, timeout=25.0, max_retries=0)
        return self.clients[provider], model

    def ask_json(
        self,
        role: str,
        system_prompt: str,
        user_payload: dict[str, Any],
        agent_name: str | None = None,
    ) -> dict[str, Any] | None:
        """Return a JSON object or None; business decisions never depend on it."""
        if LLM_MODE == "off":
            self._log_fallback(role, agent_name, "llm_mode_off")
            return None

        providers = self._preference(role, agent_name)
        chosen = next((name for name in providers if self._available(name)), None)
        if not chosen:
            self._log_fallback(role, agent_name, "no_provider_key_configured")
            return None

        user_text = json.dumps(user_payload, ensure_ascii=False, default=str)
        prompt_hash = hashlib.sha256((system_prompt + user_text).encode("utf-8")).hexdigest()
        last_error = "unknown_error"

        for provider in providers:
            if not self._available(provider):
                continue
            client, model = self._client(provider)
            for attempt in range(1, MAX_LLM_ATTEMPTS + 1):
                started = time.perf_counter()
                timestamp = utc_now()
                input_tokens = 0
                output_tokens = 0
                try:
                    response = client.chat.completions.create(
                        model=model,
                        messages=[
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_text},
                        ],
                        response_format={"type": "json_object"},
                        temperature=0,
                        max_completion_tokens=500,
                    )
                    elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
                    usage = response.usage
                    if usage:
                        input_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
                        output_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
                    content = response.choices[0].message.content or "{}"
                    parsed = json.loads(content)
                    if not isinstance(parsed, dict):
                        raise ValueError("Model response must be a JSON object")
                    self._log_call(
                        role, agent_name, provider, model, attempt, timestamp, elapsed_ms,
                        input_tokens, output_tokens, prompt_hash, "success", None,
                    )
                    return parsed
                except Exception as exc:  # includes rate limits, transport and bad JSON
                    elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
                    last_error = type(exc).__name__
                    self._log_call(
                        role, agent_name, provider, model, attempt, timestamp, elapsed_ms,
                        input_tokens, output_tokens, prompt_hash, "failed", last_error,
                    )
                    # Explicit retries are capped at two total calls per provider.
                    time.sleep(0.4 * attempt)
            # A failed provider may fall back to the other approved provider.
        self._log_fallback(role, agent_name, last_error)
        return None

    def _log_call(
        self, role: str, agent_name: str | None, provider: str, model: str,
        attempt: int, started_at: str, elapsed_ms: float, input_tokens: int,
        output_tokens: int, prompt_hash: str, status: str, error_type: str | None,
    ) -> None:
        rates = MODEL_RATES[provider]
        estimated_cost = (
            input_tokens * rates["input_per_million"]
            + output_tokens * rates["output_per_million"]
        ) / 1_000_000
        append_jsonl(MODEL_LOG, {
            "time": started_at,
            "trace_id": self.trace_id,
            "role": role,
            "agent": agent_name,
            "provider": provider,
            "model": model,
            "attempt": attempt,
            "latency_ms": elapsed_ms,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "estimated_cost_usd": round(estimated_cost, 8),
            "prompt_sha256": prompt_hash,
            "status": status,
            "error_type": error_type,
        })

    def _log_fallback(self, role: str, agent_name: str | None, reason: str) -> None:
        append_jsonl(MODEL_LOG, {
            "time": utc_now(), "trace_id": self.trace_id, "role": role,
            "agent": agent_name, "status": "fallback_no_model_call", "reason": reason,
            "estimated_cost_usd": 0.0,
        })
