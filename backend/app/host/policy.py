# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Financial tool authorization and human-approval policy (kept separate from generic MCP infra)."""

from __future__ import annotations

from dataclasses import dataclass

from backend.app.mcp_clients.registry import ToolPolicyProvider


@dataclass(frozen=True, slots=True)
class ToolPolicyRule:
    server_name: str
    tool_name: str
    requires_approval: bool
    action_type: str


# Explicit allowlist policy: any unknown tool is unauthorized by default.
DEFAULT_FINANCIAL_TOOL_POLICIES: tuple[ToolPolicyRule, ...] = (
    # Server 1: transactions (original 6 + Level 2B receipts & categorization)
    ToolPolicyRule("transactions", "get_transactions", False, "read_transactions"),
    ToolPolicyRule("transactions", "filter_transactions", False, "filter_transactions"),
    ToolPolicyRule("transactions", "add_transaction", True, "add_transaction"),
    ToolPolicyRule("transactions", "update_transaction", True, "update_transaction"),
    ToolPolicyRule("transactions", "delete_transaction", True, "delete_transaction"),
    ToolPolicyRule("transactions", "categorize_transaction", True, "categorize_transaction"),
    ToolPolicyRule("transactions", "suggest_category", False, "suggest_category"),
    ToolPolicyRule("transactions", "list_merchant_preferences", False, "list_merchant_preferences"),
    ToolPolicyRule("transactions", "save_merchant_preference", False, "save_merchant_preference"),
    ToolPolicyRule("transactions", "create_receipt_draft", False, "create_receipt_draft"),
    ToolPolicyRule("transactions", "get_receipt_draft", False, "read_receipt_draft"),
    ToolPolicyRule("transactions", "list_receipt_drafts", False, "list_receipt_drafts"),
    ToolPolicyRule("transactions", "update_receipt_draft", False, "update_receipt_draft"),
    ToolPolicyRule("transactions", "delete_receipt_draft", False, "delete_receipt_draft"),
    ToolPolicyRule("transactions", "check_receipt_duplicate", False, "check_receipt_duplicate"),
    ToolPolicyRule("transactions", "commit_receipt_transaction", True, "commit_receipt_transaction"),
    # Server 2: budgets (original 6 + Level 2B budget alerts)
    ToolPolicyRule("budgets", "get_budget", False, "read_budget"),
    ToolPolicyRule("budgets", "get_remaining_budget", False, "read_budget"),
    ToolPolicyRule("budgets", "check_budget_status", False, "check_budget"),
    ToolPolicyRule("budgets", "get_budget_summary", False, "read_budget_summary"),
    ToolPolicyRule("budgets", "create_budget", True, "create_budget"),
    ToolPolicyRule("budgets", "update_budget", True, "update_budget"),
    ToolPolicyRule("budgets", "get_budget_alert_preferences", False, "read_alert_preferences"),
    ToolPolicyRule("budgets", "update_budget_alert_preferences", False, "update_alert_preferences"),
    ToolPolicyRule("budgets", "evaluate_budget_alerts", False, "evaluate_budget_alerts"),
    ToolPolicyRule("budgets", "get_budget_alerts", False, "read_budget_alerts"),
    ToolPolicyRule("budgets", "acknowledge_budget_alert", False, "acknowledge_budget_alert"),
    ToolPolicyRule("budgets", "dismiss_budget_alert", False, "dismiss_budget_alert"),
    ToolPolicyRule("budgets", "save_recurring_feedback", False, "save_recurring_feedback"),
    ToolPolicyRule("budgets", "list_recurring_feedback", False, "list_recurring_feedback"),
    ToolPolicyRule("budgets", "save_unusual_acknowledgement", False, "save_unusual_acknowledgement"),
    ToolPolicyRule("budgets", "list_unusual_acknowledgements", False, "list_unusual_acknowledgements"),
    # Server 3: analytics (original 6 + Level 2B recurring, subscriptions, upcoming, trends)
    ToolPolicyRule("analytics", "get_monthly_expenses", False, "monthly_analytics"),
    ToolPolicyRule("analytics", "get_top_categories", False, "top_categories"),
    ToolPolicyRule("analytics", "compare_monthly_expenses", False, "compare_months"),
    ToolPolicyRule("analytics", "calculate_average_spending", False, "average_spending"),
    ToolPolicyRule("analytics", "detect_unusual_transactions", False, "unusual_transactions"),
    ToolPolicyRule("analytics", "generate_monthly_report", False, "monthly_report"),
    ToolPolicyRule("analytics", "detect_recurring_expenses", False, "recurring_expenses"),
    ToolPolicyRule("analytics", "get_subscription_summary", False, "subscription_summary"),
    ToolPolicyRule("analytics", "get_upcoming_recurring_payments", False, "upcoming_recurring"),
    ToolPolicyRule("analytics", "get_category_trends", False, "category_trends"),
    ToolPolicyRule("analytics", "get_overview_metrics", False, "overview_metrics"),
    ToolPolicyRule("analytics", "get_daily_spending", False, "daily_spending"),
    ToolPolicyRule("analytics", "get_merchant_rankings", False, "merchant_rankings"),
)


class PolicyRegistry(ToolPolicyProvider):
    """Explicit deny-by-default authorization and approval policy."""

    def __init__(self, rules: tuple[ToolPolicyRule, ...] = DEFAULT_FINANCIAL_TOOL_POLICIES) -> None:
        self._rules: dict[tuple[str, str], ToolPolicyRule] = {
            (r.server_name, r.tool_name): r for r in rules
        }

    def get_rule(self, server_name: str, tool_name: str) -> ToolPolicyRule | None:
        return self._rules.get((server_name, tool_name))

    def is_authorized(self, server_name: str, tool_name: str) -> bool:
        return (server_name, tool_name) in self._rules

    def requires_approval(self, server_name: str, tool_name: str) -> bool:
        rule = self._rules.get((server_name, tool_name))
        if rule is None:
            return True
        return rule.requires_approval
