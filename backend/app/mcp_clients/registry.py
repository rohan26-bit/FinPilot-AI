# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Dynamic capability registry with stable namespacing and policy separation."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import jsonschema

from shared.contracts.schemas import ToolCapabilityEntry


@dataclass(frozen=True, slots=True)
class DiscoveredResource:
    qualified_uri: str
    server_name: str
    uri: str
    name: str
    title: str | None
    description: str | None
    mime_type: str | None


@dataclass(frozen=True, slots=True)
class DiscoveredPrompt:
    qualified_name: str
    server_name: str
    prompt_name: str
    title: str | None
    description: str | None
    arguments: list[dict[str, Any]] = field(default_factory=list)


class ToolPolicyProvider:
    """Policy interface decoupling authorization rules from generic MCP discovery."""

    def is_authorized(self, server_name: str, tool_name: str) -> bool:
        return False

    def requires_approval(self, server_name: str, tool_name: str) -> bool:
        return True


class CapabilityRegistry:
    """Stores dynamically discovered MCP tools, resources, and prompts without hardcoding tool names."""

    def __init__(self, policy: ToolPolicyProvider) -> None:
        self._policy = policy
        self._tools: dict[str, ToolCapabilityEntry] = {}
        self._tool_validators: dict[str, Any] = {}
        self._resources: dict[str, DiscoveredResource] = {}
        self._prompts: dict[str, DiscoveredPrompt] = {}
        self._server_metadata: dict[str, dict[str, Any]] = {}

    @staticmethod
    def qualify_tool(server_name: str, tool_name: str) -> str:
        return f"{server_name}__{tool_name}"

    @staticmethod
    def qualify_prompt(server_name: str, prompt_name: str) -> str:
        return f"{server_name}__{prompt_name}"

    def clear_server(self, server_name: str) -> None:
        drop_keys = [k for k, v in self._tools.items() if v.server_name == server_name]
        for k in drop_keys:
            self._tool_validators.pop(k, None)
        self._tools = {k: v for k, v in self._tools.items() if v.server_name != server_name}
        self._resources = {k: v for k, v in self._resources.items() if v.server_name != server_name}
        self._prompts = {k: v for k, v in self._prompts.items() if v.server_name != server_name}
        self._server_metadata.pop(server_name, None)

    def register_server_discovery(
        self,
        *,
        server_name: str,
        transport: str = "stdio",
        protocol_version: str | None,
        server_info: dict[str, Any] | None,
        capabilities: dict[str, Any] | None,
        tools: list[Any],
        resources: list[Any],
        prompts: list[Any],
    ) -> None:
        self.clear_server(server_name)
        self._server_metadata[server_name] = {
            "server_name": server_name,
            "transport": transport,
            "protocol_version": protocol_version,
            "server_info": server_info,
            "capabilities": capabilities,
        }

        for tool in tools:
            raw_name = str(tool.name)
            qualified = self.qualify_tool(server_name, raw_name)
            authorized = self._policy.is_authorized(server_name, raw_name)
            requires_approval = self._policy.requires_approval(server_name, raw_name)
            annotations = (
                tool.annotations.model_dump(by_alias=True, exclude_none=True)
                if getattr(tool, "annotations", None) is not None
                else None
            )
            input_schema = dict(getattr(tool, "input_schema", None) or {"type": "object", "properties": {}})
            val_schema = dict(input_schema)
            if val_schema.get("type") == "object":
                val_schema.setdefault("additionalProperties", False)
            try:
                validator_cls = jsonschema.validators.validator_for(val_schema)
                self._tool_validators[qualified] = validator_cls(val_schema)
            except Exception:
                self._tool_validators.pop(qualified, None)
            self._tools[qualified] = ToolCapabilityEntry(
                qualified_name=qualified,
                server_name=server_name,
                tool_name=raw_name,
                description=str(getattr(tool, "description", "") or ""),
                input_schema=input_schema,
                output_schema=getattr(tool, "output_schema", None),
                annotations=annotations,
                requires_approval=requires_approval,
                authorized=authorized,
            )

        for res in resources:
            uri_str = str(res.uri)
            q_uri = f"{server_name}::{uri_str}"
            self._resources[q_uri] = DiscoveredResource(
                qualified_uri=q_uri,
                server_name=server_name,
                uri=uri_str,
                name=str(getattr(res, "name", uri_str)),
                title=getattr(res, "title", None),
                description=getattr(res, "description", None),
                mime_type=getattr(res, "mime_type", None),
            )

        for prompt in prompts:
            p_name = str(prompt.name)
            q_prompt = self.qualify_prompt(server_name, p_name)
            args = [
                a.model_dump(exclude_none=True)
                for a in (getattr(prompt, "arguments", None) or [])
            ]
            self._prompts[q_prompt] = DiscoveredPrompt(
                qualified_name=q_prompt,
                server_name=server_name,
                prompt_name=p_name,
                title=getattr(prompt, "title", None),
                description=getattr(prompt, "description", None),
                arguments=args,
            )

    def get_tool(self, qualified_name: str) -> ToolCapabilityEntry | None:
        return self._tools.get(qualified_name)

    def get_tool_validator(self, qualified_name: str) -> Any | None:
        return self._tool_validators.get(qualified_name)

    def resolve_tool_by_raw_name(self, raw_name: str) -> list[ToolCapabilityEntry]:
        return [t for t in self._tools.values() if t.tool_name == raw_name]

    def list_tools(self, *, authorized_only: bool = False) -> list[ToolCapabilityEntry]:
        items = list(self._tools.values())
        if authorized_only:
            items = [t for t in items if t.authorized]
        items.sort(key=lambda t: t.qualified_name)
        return items

    def list_resources(self) -> list[DiscoveredResource]:
        return sorted(self._resources.values(), key=lambda r: r.qualified_uri)

    def find_resource_by_uri(self, uri: str) -> DiscoveredResource | None:
        for res in self._resources.values():
            if res.uri == uri:
                return res
        return None

    def list_prompts(self) -> list[DiscoveredPrompt]:
        return sorted(self._prompts.values(), key=lambda p: p.qualified_name)

    def find_prompt(self, name: str) -> DiscoveredPrompt | None:
        if name in self._prompts:
            return self._prompts[name]
        matches = [p for p in self._prompts.values() if p.prompt_name == name]
        return matches[0] if len(matches) == 1 else None

    def get_server_metadata(self) -> dict[str, dict[str, Any]]:
        return dict(self._server_metadata)
