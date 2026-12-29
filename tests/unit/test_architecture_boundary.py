"""Architecture regression test ensuring Host never imports server business logic or financial ORM models."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parent.parent.parent
BACKEND_APP_DIR = ROOT / "backend" / "app"

FORBIDDEN_IMPORT_PREFIXES = (
    "servers",
    "database.models.finance",
)


def _iter_imported_modules(file_path: Path) -> list[str]:
    tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.append(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imported.append(node.module)
                if node.module == "database.models":
                    for alias in node.names:
                        if alias.name in (
                            "Category",
                            "Transaction",
                            "MonthlyBudget",
                            "IdempotencyRecord",
                            "ReceiptDraft",
                            "ReceiptMetadata",
                            "MerchantCategoryPreference",
                            "BudgetAlertPreference",
                            "BudgetAlert",
                            "RecurringFeedback",
                            "UnusualSpendingAcknowledgement",
                        ):
                            imported.append(f"database.models.finance.{alias.name}")
                elif node.module == "database.models.identity":
                    for alias in node.names:
                        if alias.name in ("RecurringFeedback", "UnusualSpendingAcknowledgement"):
                            imported.append(f"database.models.finance.{alias.name}")
    return imported


def test_host_never_imports_servers_or_financial_models() -> None:
    violations: list[str] = []
    for py_file in BACKEND_APP_DIR.rglob("*.py"):
        for mod in _iter_imported_modules(py_file):
            if any(mod == p or mod.startswith(p + ".") for p in FORBIDDEN_IMPORT_PREFIXES):
                violations.append(f"{py_file.relative_to(ROOT)} imports forbidden module {mod!r}")
    assert not violations, "Host boundary violation(s):\n" + "\n".join(violations)


def test_generic_mcp_client_has_no_hardcoded_financial_tool_names() -> None:
    client_mgr = (BACKEND_APP_DIR / "mcp_clients" / "client_manager.py").read_text(encoding="utf-8")
    registry = (BACKEND_APP_DIR / "mcp_clients" / "registry.py").read_text(encoding="utf-8")
    forbidden_names = (
        "add_transaction",
        "get_transactions",
        "create_budget",
        "generate_monthly_report",
        "detect_unusual_transactions",
    )
    for name in forbidden_names:
        assert name not in client_mgr, f"Generic client_manager.py hardcodes tool {name!r}"
        assert name not in registry, f"Generic registry.py hardcodes tool {name!r}"
