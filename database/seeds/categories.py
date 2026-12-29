# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""System-wide standard Indian personal finance categories."""

from __future__ import annotations

SYSTEM_CATEGORIES: list[dict[str, str]] = [
    {"slug": "salary", "name": "Salary", "kind": "income"},
    {"slug": "other_income", "name": "Other Income", "kind": "income"},
    {"slug": "groceries", "name": "Groceries", "kind": "expense"},
    {"slug": "food", "name": "Food & Dining", "kind": "expense"},
    {"slug": "shopping", "name": "Shopping", "kind": "expense"},
    {"slug": "travel", "name": "Travel & Commute", "kind": "expense"},
    {"slug": "entertainment", "name": "Entertainment", "kind": "expense"},
    {"slug": "utilities", "name": "Utilities & Bills", "kind": "expense"},
    {"slug": "healthcare", "name": "Healthcare", "kind": "expense"},
    {"slug": "education", "name": "Education", "kind": "expense"},
    {"slug": "rent", "name": "Rent & Housing", "kind": "expense"},
    {"slug": "subscriptions", "name": "Subscriptions", "kind": "expense"},
    {"slug": "other", "name": "Other", "kind": "both"},
]
