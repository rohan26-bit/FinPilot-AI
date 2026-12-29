# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Async HTTPX client for local Ollama inference with strict timeouts, token metrics, and reproducibility."""

from __future__ import annotations

import asyncio
import time
import weakref
from dataclasses import dataclass
from typing import Any

import httpx

from backend.app.config.settings import get_settings
from shared.observability.logging import configure_logging, log_event
from shared.observability.metrics import get_metrics_registry

logger = configure_logging("finpilot.host.llm")


class OllamaUnavailableError(RuntimeError):
    """Raised when local Ollama service is unreachable, timed out, or returns an HTTP error."""


class OllamaTimeoutError(OllamaUnavailableError):
    """Raised when an Ollama inference call or overall assistant deadline expires."""


@dataclass(frozen=True, slots=True)
class OllamaChatResult:
    model: str
    content: str
    tool_calls: list[dict[str, Any]]
    total_duration_ms: float | None = None
    prompt_eval_count: int | None = None
    eval_count: int | None = None
    raw_message: dict[str, Any] | None = None


class OllamaClient:
    """Thin async client for Ollama's `/api/chat` endpoint."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        model: str | None = None,
        timeout_seconds: float | None = None,
        num_ctx: int | None = None,
        seed: int | None = 42,
        num_predict: int | None = 512,
        max_concurrent: int | None = None,
    ) -> None:
        settings = get_settings()
        self.base_url = (base_url or settings.ollama_base_url).rstrip("/")
        self.model = model or settings.ollama_model
        self.timeout_seconds = timeout_seconds or settings.ollama_timeout_seconds
        self.num_ctx = num_ctx or settings.ollama_num_ctx
        self.seed = seed
        self.num_predict = num_predict
        self.max_concurrent = max(1, max_concurrent or settings.ollama_max_concurrent_requests)
        self._client: httpx.AsyncClient | None = None
        self._loop_semaphores: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = (
            weakref.WeakKeyDictionary()
        )
        self._last_inference_state: str | None = None  # 'ok' | 'timeout' | 'error'
        self._last_inference_error_class: str | None = None
        self._last_inference_at_mono: float = 0.0

    def _get_semaphore(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        sem = self._loop_semaphores.get(loop)
        if sem is None:
            sem = asyncio.Semaphore(self.max_concurrent)
            self._loop_semaphores[loop] = sem
        return sem

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=self.timeout_seconds,
                limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
        self._client = None

    def _model_is_installed(self, installed_models: list[str]) -> bool:
        target = self.model.strip()
        if target in installed_models:
            return True
        if ":" not in target and f"{target}:latest" in installed_models:
            return True
        return False

    async def health_check(self, *, timeout_seconds: float = 5.0, failure_window_seconds: float = 60.0) -> dict[str, Any]:
        """Distinguish daemon unavailable, missing model, inference timeout/failure, and ready states."""
        now_mono = time.monotonic()
        try:
            client = self._get_client()
            resp = await client.get(f"{self.base_url}/api/tags", timeout=min(5.0, max(0.2, timeout_seconds)))
            resp.raise_for_status()
            data = resp.json()
            models = [str(m.get("name")) for m in data.get("models", []) if m.get("name")]
        except (httpx.TimeoutException, asyncio.TimeoutError, TimeoutError) as exc:
            return {
                "available": False,
                "daemon_available": False,
                "model_available": False,
                "status": "daemon_timeout",
                "model": self.model,
                "installed_models": [],
                "error_class": type(exc).__name__,
            }
        except Exception as exc:
            return {
                "available": False,
                "daemon_available": False,
                "model_available": False,
                "status": "daemon_unavailable",
                "model": self.model,
                "installed_models": [],
                "error_class": type(exc).__name__,
            }

        if not self._model_is_installed(models):
            return {
                "available": False,
                "daemon_available": True,
                "model_available": False,
                "status": "model_missing",
                "model": self.model,
                "installed_models": models,
                "error_class": "ModelNotFound",
            }

        if (
            self._last_inference_state in ("timeout", "error")
            and (now_mono - self._last_inference_at_mono) <= failure_window_seconds
        ):
            status_val = "inference_timeout" if self._last_inference_state == "timeout" else "inference_failed"
            return {
                "available": False,
                "daemon_available": True,
                "model_available": True,
                "status": status_val,
                "model": self.model,
                "installed_models": models,
                "error_class": self._last_inference_error_class,
            }

        return {
            "available": True,
            "daemon_available": True,
            "model_available": True,
            "status": "ready",
            "model": self.model,
            "installed_models": models,
            "error_class": None,
        }

    async def chat(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.0,
        timeout_override: float | None = None,
    ) -> OllamaChatResult:
        effective_timeout = (
            min(float(self.timeout_seconds), max(0.05, float(timeout_override)))
            if timeout_override is not None
            else float(self.timeout_seconds)
        )
        options: dict[str, Any] = {
            "temperature": temperature,
            "num_ctx": self.num_ctx,
        }
        if self.seed is not None:
            options["seed"] = self.seed
        if self.num_predict is not None:
            options["num_predict"] = self.num_predict

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "options": options,
        }
        if tools:
            payload["tools"] = tools

        metrics = get_metrics_registry()
        t0 = time.perf_counter()
        sem = self._get_semaphore()
        acquired = False
        try:
            await asyncio.wait_for(sem.acquire(), timeout=effective_timeout)
            acquired = True
            remaining = effective_timeout - (time.perf_counter() - t0)
            if remaining <= 0.05:
                raise asyncio.TimeoutError("Remaining deadline exhausted while waiting for Ollama slot.")
            client = self._get_client()
            resp = await asyncio.wait_for(
                client.post(f"{self.base_url}/api/chat", json=payload, timeout=remaining),
                timeout=remaining,
            )
            resp.raise_for_status()
            body = resp.json()
        except (httpx.TimeoutException, asyncio.TimeoutError, TimeoutError) as exc:
            self._last_inference_state = "timeout"
            self._last_inference_error_class = "TimeoutException"
            self._last_inference_at_mono = time.monotonic()
            dt_ms = (time.perf_counter() - t0) * 1000.0
            metrics.inc_counter("finpilot_llm_requests_total", model=self.model, outcome="timeout")
            metrics.observe("finpilot_llm_inference_duration_ms", dt_ms, model=self.model)
            metrics.record_event(
                component="llm",
                event="ollama.chat",
                outcome="timeout",
                duration_ms=dt_ms,
                error_class="TimeoutException",
            )
            log_event(
                logger,
                "ollama.chat_timeout",
                component="llm",
                model=self.model,
                duration_ms=dt_ms,
                outcome="timeout",
                error_class="TimeoutException",
            )
            raise OllamaTimeoutError(
                f"Local Ollama model timed out after {effective_timeout:.1f}s."
            ) from exc
        except httpx.HTTPError as exc:
            self._last_inference_state = "error"
            self._last_inference_error_class = type(exc).__name__
            self._last_inference_at_mono = time.monotonic()
            dt_ms = (time.perf_counter() - t0) * 1000.0
            metrics.inc_counter("finpilot_llm_requests_total", model=self.model, outcome="error")
            metrics.observe("finpilot_llm_inference_duration_ms", dt_ms, model=self.model)
            metrics.record_event(
                component="llm",
                event="ollama.chat",
                outcome="error",
                duration_ms=dt_ms,
                error_class=type(exc).__name__,
            )
            log_event(
                logger,
                "ollama.chat_error",
                component="llm",
                model=self.model,
                duration_ms=dt_ms,
                outcome="error",
                error_class=type(exc).__name__,
            )
            raise OllamaUnavailableError(
                f"Local Ollama service is unavailable ({type(exc).__name__})."
            ) from exc
        finally:
            if acquired:
                sem.release()

        self._last_inference_state = "ok"
        self._last_inference_error_class = None
        self._last_inference_at_mono = time.monotonic()
        dt_ms = (time.perf_counter() - t0) * 1000.0
        msg = body.get("message") or {}
        raw_calls = msg.get("tool_calls") or []
        parsed_calls: list[dict[str, Any]] = []
        for call in raw_calls:
            fn = call.get("function") or {}
            name = fn.get("name")
            args = fn.get("arguments") or {}
            if isinstance(name, str) and isinstance(args, dict):
                parsed_calls.append({"name": name, "arguments": args})

        total_ns = body.get("total_duration")
        total_ms = round(float(total_ns) / 1_000_000.0, 2) if total_ns else round(dt_ms, 2)
        p_eval = body.get("prompt_eval_count")
        e_eval = body.get("eval_count")
        metrics.inc_counter("finpilot_llm_requests_total", model=self.model, outcome="ok")
        metrics.observe("finpilot_llm_inference_duration_ms", dt_ms, model=self.model)
        if isinstance(p_eval, int) and p_eval > 0:
            metrics.inc_counter("finpilot_llm_tokens_total", float(p_eval), model=self.model, kind="prompt")
        if isinstance(e_eval, int) and e_eval > 0:
            metrics.inc_counter("finpilot_llm_tokens_total", float(e_eval), model=self.model, kind="completion")
        metrics.record_event(
            component="llm",
            event="ollama.chat",
            outcome="ok",
            duration_ms=dt_ms,
        )
        log_event(
            logger,
            "ollama.chat_completed",
            component="llm",
            model=self.model,
            duration_ms=dt_ms,
            outcome="ok",
            prompt_tokens=p_eval if isinstance(p_eval, int) else None,
            completion_tokens=e_eval if isinstance(e_eval, int) else None,
        )
        return OllamaChatResult(
            model=str(body.get("model") or self.model),
            content=str(msg.get("content") or "").strip(),
            tool_calls=parsed_calls,
            total_duration_ms=total_ms,
            prompt_eval_count=int(p_eval) if isinstance(p_eval, int) else None,
            eval_count=int(e_eval) if isinstance(e_eval, int) else None,
            raw_message=msg,
        )
