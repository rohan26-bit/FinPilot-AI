"""Independent synthetic financial fixture for the frozen Level 3C.1 blind generalization suite.

Covers September 2026 & October 2026 (plus July 2026 empty baseline) with:
- Separate salary vs other_income entries.
- Exact boundary amounts: ₹3,999.99, ₹4,000.00, ₹4,000.01, ₹7,999.99, ₹8,000.00, ₹8,000.01.
- Multiple merchants sharing the same category (Swiggy & Zomato in food; Myntra & Flipkart in shopping).
- Partial refund (Flipkart shopping), full refund (Uber travel), refund exceeding category spending (October).
- Budgets covering under_budget, near_limit, exactly_at_limit, over_budget, and zero-spending.
- All expected constants are hand-computed independently of production financial code.
"""

from __future__ import annotations

from datetime import date

BLIND_FIXTURE_TRANSACTIONS: list[dict[str, object]] = [
    # --- 2026-09 (September) ---
    # Income: Salary ₹85,000.00 + Other Income ₹15,000.00 = Total ₹1,00,000.00 (10,000,000 paise)
    {"id": "sep-inc-1", "tx_type": "income", "amount_paise": 8_500_000, "category_slug": "salary", "occurred_on": date(2026, 9, 1), "merchant": "Zenith Systems", "description": "September salary"},
    {"id": "sep-inc-2", "tx_type": "income", "amount_paise": 1_500_000, "category_slug": "other_income", "occurred_on": date(2026, 9, 12), "merchant": "Freelance Client", "description": "Consulting fee"},
    # Expenses in Sept:
    # rent: ₹18,000.00 (1,800,000)
    # food: Swiggy ₹3,999.99 (399,999) + Zomato ₹4,000.00 (400,000) = ₹7,999.99 (799,999)
    # groceries: RelFresh ₹4,000.01 (400,001)
    # shopping: Flipkart ₹8,000.00 (800,000) + Myntra ₹2,500.00 (250,000) = gross ₹10,500.00 (1,050,000)
    # travel: Uber ₹1,200.00 (120,000)
    # utilities: BESCOM ₹2,000.00 (200,000)
    # healthcare: Apollo ₹8,000.01 (800,001)
    # Sept Gross Expense = 1,800,000 + 399,999 + 400,000 + 400,001 + 800,000 + 250,000 + 120,000 + 200,000 + 800,001 = 5,170,001 paise (₹51,700.01)
    # Sept Refunds: Flipkart ₹1,500.00 (150,000) + Uber ₹1,200.00 (120,000) = 270,000 paise (₹2,700.00)
    # Sept Net Expense = 5,170,001 - 270,000 = 4,900,001 paise (₹49,000.01)
    # Sept Net Balance = 10,000,000 - 4,900,001 = 5,099,999 paise (₹50,999.99)
    {"id": "sep-exp-rent", "tx_type": "expense", "amount_paise": 1_800_000, "category_slug": "rent", "occurred_on": date(2026, 9, 2), "merchant": "Oakwood Residency", "description": "September rent"},
    {"id": "sep-exp-food-1", "tx_type": "expense", "amount_paise": 399_999, "category_slug": "food", "occurred_on": date(2026, 9, 4), "merchant": "Swiggy", "description": "Biryani order"},
    {"id": "sep-exp-food-2", "tx_type": "expense", "amount_paise": 400_000, "category_slug": "food", "occurred_on": date(2026, 9, 9), "merchant": "Zomato", "description": "Weekend dinner"},
    {"id": "sep-exp-groc", "tx_type": "expense", "amount_paise": 400_001, "category_slug": "groceries", "occurred_on": date(2026, 9, 7), "merchant": "RelFresh", "description": "Pantry restock"},
    {"id": "sep-exp-shop-1", "tx_type": "expense", "amount_paise": 800_000, "category_slug": "shopping", "occurred_on": date(2026, 9, 10), "merchant": "Flipkart", "description": "Monitor stand"},
    {"id": "sep-exp-shop-2", "tx_type": "expense", "amount_paise": 250_000, "category_slug": "shopping", "occurred_on": date(2026, 9, 15), "merchant": "Myntra", "description": "Jacket"},
    {"id": "sep-exp-trav", "tx_type": "expense", "amount_paise": 120_000, "category_slug": "travel", "occurred_on": date(2026, 9, 16), "merchant": "Uber", "description": "Airport cab"},
    {"id": "sep-exp-util", "tx_type": "expense", "amount_paise": 200_000, "category_slug": "utilities", "occurred_on": date(2026, 9, 18), "merchant": "BESCOM", "description": "Electricity bill"},
    {"id": "sep-exp-hlth", "tx_type": "expense", "amount_paise": 800_001, "category_slug": "healthcare", "occurred_on": date(2026, 9, 20), "merchant": "Apollo Diagnostics", "description": "Annual checkup"},
    {"id": "sep-ref-shop", "tx_type": "refund", "amount_paise": 150_000, "category_slug": "shopping", "occurred_on": date(2026, 9, 14), "merchant": "Flipkart", "description": "Partial monitor refund"},
    {"id": "sep-ref-trav", "tx_type": "refund", "amount_paise": 120_000, "category_slug": "travel", "occurred_on": date(2026, 9, 17), "merchant": "Uber", "description": "Full cancelled ride refund"},

    # --- 2026-10 (October) ---
    # Income: Salary ₹90,000.00 (9,000,000) + Dividend/Other ₹5,000.00 (500,000) = Total ₹95,000.00 (9,500,000)
    {"id": "oct-inc-1", "tx_type": "income", "amount_paise": 9_000_000, "category_slug": "salary", "occurred_on": date(2026, 10, 1), "merchant": "Zenith Systems", "description": "October salary"},
    {"id": "oct-inc-2", "tx_type": "income", "amount_paise": 500_000, "category_slug": "other_income", "occurred_on": date(2026, 10, 19), "merchant": "Index Fund", "description": "Quarterly dividend"},
    # Expenses in Oct:
    # rent: ₹18,000.00 (1,800,000)
    # food: Swiggy ₹3,000.00 (300,000) + Zomato ₹2,000.00 (200,000) = ₹5,000.00 (500,000)
    # groceries: RelFresh ₹7,999.99 (799,999)
    # entertainment: PVR ₹1,500.00 (150,000)
    # shopping: Flipkart ₹3,000.00 (300,000)
    # Oct Gross Expense = 1,800,000 + 300,000 + 200,000 + 799,999 + 150,000 + 300,000 = 3,549,999 paise (₹35,499.99)
    # Oct Refunds: Flipkart ₹4,000.00 (400,000) -> exceeds Oct shopping gross ₹3,000.00! (net shopping = -₹1,000.00)
    # Oct Net Expense = 3,549,999 - 400,000 = 3,149,999 paise (₹31,499.99)
    # Oct Net Balance = 9,500,000 - 3,149,999 = 6,350,001 paise (₹63,500.01)
    {"id": "oct-exp-rent", "tx_type": "expense", "amount_paise": 1_800_000, "category_slug": "rent", "occurred_on": date(2026, 10, 2), "merchant": "Oakwood Residency", "description": "October rent"},
    {"id": "oct-exp-food-1", "tx_type": "expense", "amount_paise": 300_000, "category_slug": "food", "occurred_on": date(2026, 10, 5), "merchant": "Swiggy", "description": "Office lunches"},
    {"id": "oct-exp-food-2", "tx_type": "expense", "amount_paise": 200_000, "category_slug": "food", "occurred_on": date(2026, 10, 12), "merchant": "Zomato", "description": "Family meal"},
    {"id": "oct-exp-groc", "tx_type": "expense", "amount_paise": 799_999, "category_slug": "groceries", "occurred_on": date(2026, 10, 8), "merchant": "RelFresh", "description": "Festival groceries"},
    {"id": "oct-exp-ent", "tx_type": "expense", "amount_paise": 150_000, "category_slug": "entertainment", "occurred_on": date(2026, 10, 14), "merchant": "PVR Cinemas", "description": "IMAX tickets"},
    {"id": "oct-exp-shop", "tx_type": "expense", "amount_paise": 300_000, "category_slug": "shopping", "occurred_on": date(2026, 10, 16), "merchant": "Flipkart", "description": "Headphones"},
    {"id": "oct-ref-shop", "tx_type": "refund", "amount_paise": 400_000, "category_slug": "shopping", "occurred_on": date(2026, 10, 22), "merchant": "Flipkart", "description": "Prior-month + Oct return refund"},
]

# Budgets for 2026-09 (Sept):
# - food: limit ₹6,000.00 (600,000), spent ₹7,999.99 (799,999) -> over_budget, remaining -₹1,999.99, overspent ₹1,999.99, util 133.33%
# - utilities: limit ₹2,000.00 (200,000), spent ₹2,000.00 (200,000) -> near_limit (exact 100.00%), remaining ₹0.00
# - groceries: limit ₹5,000.00 (500,000), spent ₹4,000.01 (400,001) -> near_limit (80.00%), remaining ₹999.99
# - shopping: limit ₹12,000.00 (1,200,000), gross ₹10,500.00 - refund ₹1,500.00 = net ₹9,000.00 (900,000) -> under_budget (75.00%), remaining ₹3,000.00
# - education: limit ₹4,000.00 (400,000), spent ₹0.00 -> under_budget (0.00%), remaining ₹4,000.00
BLIND_FIXTURE_BUDGETS: list[dict[str, object]] = [
    {"category_slug": "food", "month": "2026-09", "limit_paise": 600_000, "notes": "Sept dining cap"},
    {"category_slug": "utilities", "month": "2026-09", "limit_paise": 200_000, "notes": "Sept utilities exact cap"},
    {"category_slug": "groceries", "month": "2026-09", "limit_paise": 500_000, "notes": "Sept groceries cap"},
    {"category_slug": "shopping", "month": "2026-09", "limit_paise": 1_200_000, "notes": "Sept shopping cap"},
    {"category_slug": "education", "month": "2026-09", "limit_paise": 400_000, "notes": "Sept zero-spend cap"},
    {"category_slug": "food", "month": "2026-10", "limit_paise": 800_000, "notes": "Oct dining cap"},
    {"category_slug": "shopping", "month": "2026-10", "limit_paise": 500_000, "notes": "Oct shopping cap (refund exceeds spend)"},
]

# Hand-computed reference totals
EXPECTED_SEP_2026 = {
    "total_income_paise": 10_000_000,
    "salary_income_paise": 8_500_000,
    "other_income_paise": 1_500_000,
    "gross_expense_paise": 5_170_001,
    "total_refund_paise": 270_000,
    "net_expense_paise": 4_900_001,
    "net_balance_paise": 5_099_999,
    "avg_daily_paise": 163_333,  # 4,900,001 / 30 days = 163,333.366 -> 163,333
}

EXPECTED_OCT_2026 = {
    "total_income_paise": 9_500_000,
    "salary_income_paise": 9_000_000,
    "other_income_paise": 500_000,
    "gross_expense_paise": 3_549_999,
    "total_refund_paise": 400_000,
    "net_expense_paise": 3_149_999,
    "net_balance_paise": 6_350_001,
    "avg_daily_paise": 101_613,  # 3,149,999 / 31 days = 101,612.87 -> 101,613
}

# Sep -> Oct net expense diff: 3,149,999 - 4,900,001 = -1,750,002 paise (-35.71%)
EXPECTED_SEP_TO_OCT = {
    "diff_paise": -1_750_002,
    "pct_change": "-35.71",
    "direction": "decreased",
}
