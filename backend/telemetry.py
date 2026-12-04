"""Per-request model measurements. Never retain prompts, images or credentials."""
from __future__ import annotations

from contextvars import ContextVar
from time import perf_counter
from typing import Any

_calls: ContextVar[list[dict[str, Any]] | None] = ContextVar("aegis_model_calls", default=None)


def start_measurement():
    return _calls.set([]), perf_counter()


def record_call(provider: str, started: float, usage: Any = None, error_code: str | None = None):
    calls = _calls.get()
    if calls is None:
        return
    item: dict[str, Any] = {"provider": provider, "elapsedMs": round((perf_counter()-started)*1000, 3), "status": "error" if error_code else "ok"}
    if error_code:
        item["errorCode"] = error_code
    if isinstance(usage, dict):
        mapping = {"inputTokens": ("prompt_tokens", "input_tokens"), "outputTokens": ("completion_tokens", "output_tokens"), "totalTokens": ("total_tokens",), "cachedInputTokens": ("prompt_cache_hit_tokens",)}
        for target, keys in mapping.items():
            for key in keys:
                value = usage.get(key)
                if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 10_000_000:
                    item[target] = value
                    break
    calls.append(item)


def finish_measurement(token, started: float) -> dict[str, Any]:
    calls = list(_calls.get() or [])
    _calls.reset(token)
    return {"elapsedMs": round((perf_counter()-started)*1000, 3), "callCount": len(calls), "calls": calls,
            "usageReported": bool(calls) and all("inputTokens" in call and "outputTokens" in call for call in calls)}
