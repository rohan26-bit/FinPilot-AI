"""Level 3E Phase 1 regression tests for OllamaClient.health_check() state discrimination."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from backend.app.llm.ollama_client import (
    OllamaClient,
    OllamaTimeoutError,
    OllamaUnavailableError,
)


def _mock_transport(handler):  # type: ignore[no-untyped-def]
    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_health_check_daemon_unavailable() -> None:
    client = OllamaClient(base_url="http://127.0.0.1:19999", model="llama3.2:3b", timeout_seconds=1.0)
    client._client = httpx.AsyncClient(
        transport=_mock_transport(lambda req: (_ for _ in ()).throw(httpx.ConnectError("refused", request=req)))
    )
    try:
        hc = await client.health_check()
        assert hc["available"] is False
        assert hc["daemon_available"] is False
        assert hc["model_available"] is False
        assert hc["status"] == "daemon_unavailable"
        assert hc["error_class"] == "ConnectError"
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_health_check_daemon_timeout() -> None:
    client = OllamaClient(base_url="http://127.0.0.1:19999", model="llama3.2:3b", timeout_seconds=1.0)
    client._client = httpx.AsyncClient(
        transport=_mock_transport(lambda req: (_ for _ in ()).throw(httpx.ReadTimeout("timeout", request=req)))
    )
    try:
        hc = await client.health_check()
        assert hc["available"] is False
        assert hc["daemon_available"] is False
        assert hc["status"] == "daemon_timeout"
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_health_check_model_missing_does_not_false_match_prefix() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"models": [{"name": "llama3.2:3b-instruct"}]})

    client = OllamaClient(base_url="http://127.0.0.1:11434", model="llama3.2:3b", timeout_seconds=2.0)
    client._client = httpx.AsyncClient(transport=_mock_transport(handler))
    try:
        hc = await client.health_check()
        assert hc["available"] is False
        assert hc["daemon_available"] is True
        assert hc["model_available"] is False
        assert hc["status"] == "model_missing"
        assert hc["error_class"] == "ModelNotFound"
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_health_check_configured_model_available_and_latest_alias() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"models": [{"name": "llama3.2:3b"}, {"name": "mistral:latest"}]})

    c1 = OllamaClient(base_url="http://127.0.0.1:11434", model="llama3.2:3b", timeout_seconds=2.0)
    c1._client = httpx.AsyncClient(transport=_mock_transport(handler))
    c2 = OllamaClient(base_url="http://127.0.0.1:11434", model="mistral", timeout_seconds=2.0)
    c2._client = httpx.AsyncClient(transport=_mock_transport(handler))
    try:
        hc1 = await c1.health_check()
        assert hc1["available"] is True and hc1["daemon_available"] is True and hc1["model_available"] is True
        assert hc1["status"] == "ready" and hc1["error_class"] is None
        hc2 = await c2.health_check()
        assert hc2["available"] is True and hc2["status"] == "ready"
    finally:
        await c1.aclose()
        await c2.aclose()


@pytest.mark.asyncio
async def test_health_check_reports_recent_inference_timeout_and_failure_then_recovers() -> None:
    mode = {"chat": "timeout"}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "llama3.2:3b"}]})
        if mode["chat"] == "timeout":
            raise httpx.ReadTimeout("slow model", request=req)
        if mode["chat"] == "error":
            return httpx.Response(500, text="oom")
        return httpx.Response(200, json={"model": "llama3.2:3b", "message": {"content": "ok"}})

    client = OllamaClient(base_url="http://127.0.0.1:11434", model="llama3.2:3b", timeout_seconds=2.0)
    client._client = httpx.AsyncClient(transport=_mock_transport(handler))
    try:
        with pytest.raises(OllamaTimeoutError):
            await client.chat(messages=[{"role": "user", "content": "hi"}])
        hc_to = await client.health_check()
        assert hc_to["available"] is False
        assert hc_to["daemon_available"] is True
        assert hc_to["model_available"] is True
        assert hc_to["status"] == "inference_timeout"

        mode["chat"] = "error"
        with pytest.raises(OllamaUnavailableError):
            await client.chat(messages=[{"role": "user", "content": "hi"}])
        hc_err = await client.health_check()
        assert hc_err["available"] is False
        assert hc_err["status"] == "inference_failed"

        mode["chat"] = "ok"
        res = await client.chat(messages=[{"role": "user", "content": "hi"}])
        assert res.content == "ok"
        hc_ok = await client.health_check()
        assert hc_ok["available"] is True and hc_ok["status"] == "ready"
        await asyncio.sleep(0)
    finally:
        await client.aclose()
