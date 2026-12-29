# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Fixed regression-test financial fixtures with independently verified expected totals.

IMPORTANT: Expected values below are hand-computed constants, never computed by calling
production financial logic under test.
"""

from __future__ import annotations

from datetime import date

# Fixed November & December 2026 fixture for deterministic workflow & analytics testing.
FIXTURE_TRANSACTIONS: list[dict[str, object]] = [
    # --- 2026-11 (November) ---
    {
        "id": "nov-inc-1",
        "tx_type": "income",
        "amount_paise": 10_000_000,  # ₹1,00,000.00
        "category_slug": "salary",
        "category_name": "Salary",
        "occurred_on": date(2026, 11, 1),
        "merchant": "Acme Tech",
        "description": "November salary",
    },
    {
        "id": "nov-exp-1",
        "tx_type": "expense",
        "amount_paise": 2_000_000,  # ₹20,000.00
        "category_slug": "rent",
        "category_name": "Rent & Housing",
        "occurred_on": date(2026, 11, 2),
        "merchant": "Skyline Homes",
        "description": "November rent",
    },
    {
        "id": "nov-exp-2",
        "tx_type": "expense",
        "amount_paise": 450_000,  # ₹4,500.00
        "category_slug": "food",
        "category_name": "Food & Dining",
        "occurred_on": date(2026, 11, 5),
        "merchant": "Swiggy",
        "description": "Meals",
    },
    {
        "id": "nov-exp-3",
        "tx_type": "expense",
        "amount_paise": 600_000,  # ₹6,000.00
        "category_slug": "groceries",
        "category_name": "Groceries",
        "occurred_on": date(2026, 11, 10),
        "merchant": "DMart",
        "description": "Monthly groceries",
    },
    {
        "id": "nov-exp-4",
        "tx_type": "expense",
        "amount_paise": 350_000,  # ₹3,500.00
        "category_slug": "shopping",
        "category_name": "Shopping",
        "occurred_on": date(2026, 11, 14),
        "merchant": "Amazon India",
        "description": "Desk lamp",
    },
    {
        "id": "nov-ref-1",
        "tx_type": "refund",
        "amount_paise": 100_000,  # ₹1,000.00
        "category_slug": "shopping",
        "category_name": "Shopping",
        "occurred_on": date(2026, 11, 18),
        "merchant": "Amazon India",
        "description": "Partial refund",
    },
    # --- 2026-12 (December) ---
    {
        "id": "dec-inc-1",
        "tx_type": "income",
        "amount_paise": 10_000_000,  # ₹1,00,000.00
        "category_slug": "salary",
        "category_name": "Salary",
        "occurred_on": date(2026, 12, 1),
        "merchant": "Acme Tech",
        "description": "December salary",
    },
    {
        "id": "dec-exp-1",
        "tx_type": "expense",
        "amount_paise": 2_000_000,  # ₹20,000.00
        "category_slug": "rent",
        "category_name": "Rent & Housing",
        "occurred_on": date(2026, 12, 2),
        "merchant": "Skyline Homes",
        "description": "December rent",
    },
    {
        "id": "dec-exp-2",
        "tx_type": "expense",
        "amount_paise": 420_000,  # ₹4,200.00
        "category_slug": "food",
        "category_name": "Food & Dining",
        "occurred_on": date(2026, 12, 4),
        "merchant": "Zomato",
        "description": "Dinner",
    },
    {
        "id": "dec-exp-3",
        "tx_type": "expense",
        "amount_paise": 330_000,  # ₹3,300.00
        "category_slug": "food",
        "category_name": "Food & Dining",
        "occurred_on": date(2026, 12, 11),
        "merchant": "Swiggy",
        "description": "Lunch",
    },
    {
        "id": "dec-exp-4",
        "tx_type": "expense",
        "amount_paise": 500_000,  # ₹5,000.00
        "category_slug": "groceries",
        "category_name": "Groceries",
        "occurred_on": date(2026, 12, 8),
        "merchant": "BigBasket",
        "description": "Groceries",
    },
    {
        "id": "dec-exp-5",
        "tx_type": "expense",
        "amount_paise": 900_000,  # ₹9,000.00
        "category_slug": "travel",
        "category_name": "Travel & Commute",
        "occurred_on": date(2026, 12, 15),
        "merchant": "IRCTC",
        "description": "Holiday train tickets",
    },
    {
        "id": "dec-ref-1",
        "tx_type": "refund",
        "amount_paise": 150_000,  # ₹1,500.00
        "category_slug": "travel",
        "category_name": "Travel & Commute",
        "occurred_on": date(2026, 12, 17),
        "merchant": "IRCTC",
        "description": "Ticket cancellation refund",
    },
]

# Hand-calculated expected values for November 2026:
# Income: 10,000,000 paise (₹1,00,000.00)
# Gross expenses: 2,000,000 + 450,000 + 600,000 + 350,000 = 3,400,000 paise (₹34,000.00)
# Refunds: 100,000 paise (₹1,000.00)
# Net expenses: 3,400,000 - 100,000 = 3,300,000 paise (₹33,000.00)
# Net balance: 10,000,000 - 3,300,000 = 6,700,000 paise (₹67,000.00)
EXPECTED_NOV_2026 = {
    "total_income_paise": 10_000_000,
    "gross_expense_paise": 3_400_000,
    "total_refund_paise": 100_000,
    "net_expense_paise": 3_300_000,
    "net_balance_paise": 6_700_000,
    "top_category_slug": "rent",
}

# Hand-calculated expected values for December 2026:
# Income: 10,000,000 paise (₹1,00,000.00)
# Gross expenses: 2,000,000 + 420,000 + 330,000 + 500,000 + 900,000 = 4,150,000 paise (₹41,500.00)
# Refunds: 150,000 paise (₹1,500.00)
# Net expenses: 4,150,000 - 150,000 = 4,000,000 paise (₹40,000.00)
# Net balance: 10,000,000 - 4,000,000 = 6,000,000 paise (₹60,000.00)
# Food net spent: 420,000 + 330,000 = 750,000 paise (₹7,500.00)
# Travel net spent: 900,000 - 150,000 = 750,000 paise (₹7,500.00)
# Nov -> Dec net expense change: (4,000,000 - 3,300,000) / 3,300,000 * 100 = +21.21%
EXPECTED_DEC_2026 = {
    "total_income_paise": 10_000_000,
    "gross_expense_paise": 4_150_000,
    "total_refund_paise": 150_000,
    "net_expense_paise": 4_000_000,
    "net_balance_paise": 6_000_000,
    "food_net_spent_paise": 750_000,
    "travel_net_spent_paise": 750_000,
    "top_category_slug": "rent",
    "nov_to_dec_net_diff_paise": 700_000,
    "nov_to_dec_pct_change": "21.21",
}

# Fixed food budget fixture in December 2026: limit ₹6,000.00 (600,000 paise)
# Food net spent = 750,000 paise -> remaining = -150,000 paise, utilization = 125.00%, over_budget
EXPECTED_DEC_2026_FOOD_BUDGET = {
    "limit_paise": 600_000,
    "net_spent_paise": 750_000,
    "remaining_paise": -150_000,
    "utilization_pct": "125.00",
    "status": "over_budget",
}
