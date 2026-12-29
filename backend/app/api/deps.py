# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Application service container and FastAPI dependency helpers."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import Request

from backend.app.approvals.service import ApprovalService
from backend.app.host.orchestrator import HostOrchestrator
from backend.app.host.policy import PolicyRegistry
from backend.app.host.workflows import FinancialWorkflowCoordinator
from backend.app.llm.assistant import FinanceAssistantService
from backend.app.llm.ollama_client import OllamaClient
from backend.app.mcp_clients.client_manager import MCPHostManager


@dataclass
class AppServices:
    policy: PolicyRegistry
    mcp_manager: MCPHostManager
    approval_service: ApprovalService
    orchestrator: HostOrchestrator
    workflow_coordinator: FinancialWorkflowCoordinator
    ollama_client: OllamaClient
    assistant_service: FinanceAssistantService


def build_app_services() -> AppServices:
    policy = PolicyRegistry()
    mcp_manager = MCPHostManager(policy=policy)
    approval_service = ApprovalService(policy=policy, mcp_manager=mcp_manager)
    orchestrator = HostOrchestrator(
        mcp_manager=mcp_manager,
        policy=policy,
        approval_service=approval_service,
    )
    workflow_coordinator = FinancialWorkflowCoordinator(orchestrator)
    ollama_client = OllamaClient()
    assistant_service = FinanceAssistantService(
        orchestrator=orchestrator,
        ollama_client=ollama_client,
        workflow_coordinator=workflow_coordinator,
    )
    return AppServices(
        policy=policy,
        mcp_manager=mcp_manager,
        approval_service=approval_service,
        orchestrator=orchestrator,
        workflow_coordinator=workflow_coordinator,
        ollama_client=ollama_client,
        assistant_service=assistant_service,
    )


def get_services(request: Request) -> AppServices:
    return request.app.state.services
