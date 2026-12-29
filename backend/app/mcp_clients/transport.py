# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Transport abstraction supporting both STDIO and authenticated Streamable HTTP."""

from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import urlparse

TransportType = Literal["stdio", "streamable_http"]
ProtocolMode = Literal["auto", "legacy"]

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _is_allowed_private_mcp_host(hostname: str) -> bool:
    """Allow explicit internal Docker service names or RFC1918/loopback IPs when opted in."""
    if os.environ.get("MCP_ALLOW_PRIVATE_NETWORK", "").strip().lower() not in ("1", "true", "yes"):
        return False
    allowed_env = {
        h.strip().lower().split(":", 1)[0]
        for h in os.environ.get("MCP_ALLOWED_HOSTS", "").split(",")
        if h.strip()
    }
    if hostname in allowed_env:
        return True
    try:
        ip = ipaddress.ip_address(hostname)
        return ip.is_loopback or ip.is_private
    except ValueError:
        return False


@dataclass(frozen=True, slots=True)
class ServerTransportConfig:
    """Generic launch/connection specification for an MCP server across transports."""

    server_name: str
    transport: TransportType = "stdio"
    module: str | None = None
    command: str | None = None
    args: tuple[str, ...] = ()
    endpoint_url: str | None = None
    protocol_mode: ProtocolMode = "auto"
    extra_env: dict[str, str] = field(default_factory=dict)

    def validate_supported(self) -> None:
        if self.transport == "streamable_http":
            if not self.endpoint_url:
                raise ValueError(
                    f"Streamable HTTP server {self.server_name!r} requires endpoint_url."
                )
            parsed = urlparse(self.endpoint_url)
            if parsed.scheme not in ("http", "https"):
                raise ValueError(
                    f"Unsupported URL scheme for {self.server_name!r}: {self.endpoint_url!r}."
                )
            host = (parsed.hostname or "").lower()
            if host not in LOOPBACK_HOSTS and not _is_allowed_private_mcp_host(host):
                raise ValueError(
                    f"HTTP MCP endpoints must be loopback-bound or allowlisted private hosts (got {parsed.hostname!r})."
                )
            if parsed.username or parsed.password:
                raise ValueError("Credentials must not be embedded in MCP endpoint URLs.")
            return
        if self.transport != "stdio":
            raise ValueError(f"Unsupported transport type: {self.transport!r}")
        if not self.module and not self.command:
            raise ValueError(f"STDIO server {self.server_name!r} requires module or command.")
