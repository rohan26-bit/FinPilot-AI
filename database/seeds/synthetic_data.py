# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Deterministic synthetic Indian financial dataset generator (idempotent, configurable clock/RNG)."""

from __future__ import annotations

import random
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


@dataclass(frozen=True, slots=True)
class SyntheticTransactionSpec:
    tx_type: str
    amount_paise: int
    category_slug: str
    occurred_on: date
    merchant: str
    description: str
    source: str = "seed"


@dataclass(frozen=True, slots=True)
class SyntheticBudgetSpec:
    month: str
    category_slug: str
    limit_paise: int
    notes: str = ""


@dataclass(frozen=True, slots=True)
class SyntheticUserDataset:
    email: str
    full_name: str
    transactions: list[SyntheticTransactionSpec]
    budgets: list[SyntheticBudgetSpec]


def _month_shift(anchor_year: int, anchor_month: int, delta_months: int) -> tuple[int, int]:
    total = (anchor_year * 12 + (anchor_month - 1)) + delta_months
    year, zero_month = divmod(total, 12)
    return year, zero_month + 1


def _safe_day(year: int, month: int, day: int) -> date:
    if month == 12:
        next_m = date(year + 1, 1, 1)
    else:
        next_m = date(year, month + 1, 1)
    last_day = (next_m - timedelta(days=1)).day
    return date(year, month, min(day, last_day))


def build_synthetic_datasets(
    *,
    anchor_clock: datetime | None = None,
    seed: int = 20260728,
) -> list[SyntheticUserDataset]:
    """Build reproducible synthetic datasets for 3 isolated Indian users spanning 6+ months.

    Includes:
    - 6 calendar months up to `anchor_clock` (default 2026-12-24 IST)
    - Explicit November and December fixtures for month-over-month comparison
    - Refunds, budget overruns, under-budget categories, and unusual high-value expenses
    - Several hundred realistic Indian personal finance transactions across 3 users
    """
    if anchor_clock is None:
        anchor_clock = datetime(2026, 12, 24, 12, 0, tzinfo=IST)
    elif anchor_clock.tzinfo is None:
        anchor_clock = anchor_clock.replace(tzinfo=IST)
    else:
        anchor_clock = anchor_clock.astimezone(IST)

    rng = random.Random(seed)
    today_ist = anchor_clock.date()
    cur_y, cur_m = today_ist.year, today_ist.month

    # --- USER 1: Aarav Sharma (rich 6-month history, ~200+ transactions) ---
    aarav_txs: list[SyntheticTransactionSpec] = []
    aarav_budgets: list[SyntheticBudgetSpec] = []

    merchant_catalog: dict[str, list[tuple[str, str, int, int]]] = {
        "groceries": [
            ("BigBasket", "Weekly fruits and staples", 110000, 260000),
            ("Blinkit", "Quick grocery top-up", 35000, 95000),
            ("DMart", "Monthly household groceries", 240000, 420000),
            ("Zepto", "Dairy and fresh vegetables", 28000, 75000),
        ],
        "food": [
            ("Swiggy", "Dinner order", 32000, 78000),
            ("Zomato", "Weekend lunch order", 41000, 92000),
            ("Third Wave Coffee", "Coffee and snack", 26000, 54000),
            ("Haldiram's", "Family meal", 65000, 145000),
            ("Saravana Bhavan", "South Indian breakfast", 28000, 62000),
        ],
        "shopping": [
            ("Amazon India", "Household electronics & accessories", 85000, 340000),
            ("Myntra", "Apparel purchase", 120000, 320000),
            ("Flipkart", "Home essentials", 75000, 220000),
        ],
        "travel": [
            ("Uber India", "Office & city cab rides", 22000, 68000),
            ("Ola Cabs", "Airport / station cab", 45000, 115000),
            ("IRCTC", "Intercity train booking", 95000, 240000),
            ("IndianOil", "Fuel refill", 150000, 280000),
        ],
        "entertainment": [
            ("BookMyShow", "Movie tickets and snacks", 45000, 110000),
            ("PVR INOX", "Weekend cinema outing", 62000, 135000),
        ],
        "utilities": [
            ("BESCOM", "Monthly electricity bill", 165000, 265000),
            ("Airtel Fiber", "Broadband internet bill", 99900, 99900),
            ("Jio Postpaid", "Mobile recharge bill", 59900, 69900),
        ],
        "healthcare": [
            ("Apollo Pharmacy", "Medicines and vitamins", 42000, 145000),
            ("1mg", "Lab test & health check", 89900, 199900),
        ],
        "education": [
            ("Coursera India", "Technical specialization course", 180000, 340000),
            ("Crossword Bookstore", "Engineering reference books", 65000, 145000),
        ],
        "subscriptions": [
            ("Netflix India", "Monthly streaming plan", 64900, 64900),
            ("Spotify India", "Duo music plan", 14900, 14900),
            ("Google One", "Cloud storage plan", 13000, 13000),
        ],
    }

    for offset in range(-5, 1):
        y, m = _month_shift(cur_y, cur_m, offset)
        month_str = f"{y:04d}-{m:02d}"
        max_day = today_ist.day if offset == 0 else 28

        # Monthly salary + rent + core utilities
        aarav_txs.append(
            SyntheticTransactionSpec(
                tx_type="income",
                amount_paise=12_500_000,  # ₹1,25,000.00
                category_slug="salary",
                occurred_on=_safe_day(y, m, 1),
                merchant="TechCorp India Pvt Ltd",
                description=f"Monthly salary credit for {month_str}",
            )
        )
        if offset % 2 == 0:
            aarav_txs.append(
                SyntheticTransactionSpec(
                    tx_type="income",
                    amount_paise=1_800_000,  # ₹18,000.00
                    category_slug="other_income",
                    occurred_on=_safe_day(y, m, min(14, max_day)),
                    merchant="Freelance Advisory",
                    description="Weekend architecture consulting payout",
                )
            )

        aarav_txs.append(
            SyntheticTransactionSpec(
                tx_type="expense",
                amount_paise=2_400_000,  # ₹24,000.00
                category_slug="rent",
                occurred_on=_safe_day(y, m, 2),
                merchant="Prestige Residency Owners",
                description=f"Monthly apartment rent for {month_str}",
            )
        )

        # Subscriptions on day 4
        for merch, desc, low, high in merchant_catalog["subscriptions"]:
            if 4 <= max_day:
                aarav_txs.append(
                    SyntheticTransactionSpec(
                        tx_type="expense",
                        amount_paise=low,
                        category_slug="subscriptions",
                        occurred_on=_safe_day(y, m, 4),
                        merchant=merch,
                        description=desc,
                    )
                )

        # Utilities
        for idx, (merch, desc, low, high) in enumerate(merchant_catalog["utilities"], start=5):
            day = min(idx, max_day)
            amt = low if low == high else rng.randrange(low, high + 1, 100)
            aarav_txs.append(
                SyntheticTransactionSpec(
                    tx_type="expense",
                    amount_paise=amt,
                    category_slug="utilities",
                    occurred_on=_safe_day(y, m, day),
                    merchant=merch,
                    description=desc,
                )
            )

        # Variable category expenses
        counts = {
            "groceries": 5,
            "food": 8 if offset == 0 else 6,
            "shopping": 3,
            "travel": 4,
            "entertainment": 2,
            "healthcare": 1,
            "education": 1 if offset in (-4, -2, 0) else 0,
        }
        for cat_slug, count in counts.items():
            choices = merchant_catalog[cat_slug]
            for i in range(count):
                merch, desc, low, high = choices[(i + abs(offset)) % len(choices)]
                day = rng.randint(1, max_day)
                amt = rng.randrange(low, high + 1, 500)
                # Keep current month food deterministic enough to clearly overrun ₹6,000 budget
                if offset == 0 and cat_slug == "food":
                    amt = 95_000 + (i * 5_000)  # ₹950..₹1,300 each -> ~₹9,000 total
                aarav_txs.append(
                    SyntheticTransactionSpec(
                        tx_type="expense",
                        amount_paise=amt,
                        category_slug=cat_slug,
                        occurred_on=_safe_day(y, m, day),
                        merchant=merch,
                        description=desc,
                    )
                )

        # Refunds in select months
        if offset in (-3, -1, 0):
            aarav_txs.append(
                SyntheticTransactionSpec(
                    tx_type="refund",
                    amount_paise=145_000 if offset == 0 else 120_000,  # ₹1,450 or ₹1,200
                    category_slug="shopping",
                    occurred_on=_safe_day(y, m, min(18, max_day)),
                    merchant="Amazon India",
                    description="Returned accessory refund credited",
                )
            )

        # Unusual high-value expenses for anomaly detection
        if offset == -2:
            aarav_txs.append(
                SyntheticTransactionSpec(
                    tx_type="expense",
                    amount_paise=3_250_000,  # ₹32,500.00
                    category_slug="travel",
                    occurred_on=_safe_day(y, m, 19),
                    merchant="IndiGo Airlines",
                    description="Urgent round-trip family flight booking",
                )
            )
        if offset == 0:
            aarav_txs.append(
                SyntheticTransactionSpec(
                    tx_type="expense",
                    amount_paise=2_850_000,  # ₹28,500.00
                    category_slug="shopping",
                    occurred_on=_safe_day(y, m, min(15, max_day)),
                    merchant="Apple Store India",
                    description="Noise-cancelling headphones and charger",
                )
            )

        # Monthly budgets for Aarav (food overruns in current month; groceries/utilities under budget)
        aarav_budgets.extend(
            [
                SyntheticBudgetSpec(month=month_str, category_slug="food", limit_paise=600_000, notes="Dining & delivery cap"),
                SyntheticBudgetSpec(month=month_str, category_slug="groceries", limit_paise=1_200_000, notes="Monthly household groceries"),
                SyntheticBudgetSpec(month=month_str, category_slug="shopping", limit_paise=1_000_000, notes="Discretionary shopping"),
                SyntheticBudgetSpec(month=month_str, category_slug="travel", limit_paise=800_000, notes="Cab, fuel & transit"),
                SyntheticBudgetSpec(month=month_str, category_slug="utilities", limit_paise=500_000, notes="Power, internet & mobile"),
                SyntheticBudgetSpec(month=month_str, category_slug="entertainment", limit_paise=350_000, notes="Movies & leisure"),
            ]
        )

    # --- USER 2: Priya Nair (isolated multi-month user, ~90 transactions) ---
    priya_txs: list[SyntheticTransactionSpec] = []
    priya_budgets: list[SyntheticBudgetSpec] = []
    for offset in range(-5, 1):
        y, m = _month_shift(cur_y, cur_m, offset)
        month_str = f"{y:04d}-{m:02d}"
        max_day = today_ist.day if offset == 0 else 28
        priya_txs.append(
            SyntheticTransactionSpec(
                tx_type="income",
                amount_paise=9_500_000,  # ₹95,000.00
                category_slug="salary",
                occurred_on=_safe_day(y, m, 1),
                merchant="FinEdge Analytics",
                description=f"Salary credit {month_str}",
            )
        )
        priya_txs.append(
            SyntheticTransactionSpec(
                tx_type="expense",
                amount_paise=1_850_000,  # ₹18,500.00
                category_slug="rent",
                occurred_on=_safe_day(y, m, 3),
                merchant="GreenView Apartments",
                description=f"Monthly rent {month_str}",
            )
        )
        for i in range(4):
            priya_txs.append(
                SyntheticTransactionSpec(
                    tx_type="expense",
                    amount_paise=rng.randrange(40000, 125000, 500),
                    category_slug="groceries",
                    occurred_on=_safe_day(y, m, rng.randint(1, max_day)),
                    merchant="Nature's Basket",
                    description="Grocery shopping",
                )
            )
        for i in range(4):
            priya_txs.append(
                SyntheticTransactionSpec(
                    tx_type="expense",
                    amount_paise=rng.randrange(30000, 85000, 500),
                    category_slug="food",
                    occurred_on=_safe_day(y, m, rng.randint(1, max_day)),
                    merchant="Swiggy",
                    description="Meal order",
                )
            )
        for i in range(2):
            priya_txs.append(
                SyntheticTransactionSpec(
                    tx_type="expense",
                    amount_paise=rng.randrange(60000, 190000, 500),
                    category_slug="education",
                    occurred_on=_safe_day(y, m, rng.randint(1, max_day)),
                    merchant="Udemy",
                    description="Skill certification",
                )
            )
        if offset == 0:
            priya_txs.append(
                SyntheticTransactionSpec(
                    tx_type="refund",
                    amount_paise=55_000,
                    category_slug="food",
                    occurred_on=_safe_day(y, m, min(12, max_day)),
                    merchant="Swiggy",
                    description="Cancelled order refund",
                )
            )
        priya_budgets.extend(
            [
                SyntheticBudgetSpec(month=month_str, category_slug="food", limit_paise=500_000, notes="Priya food budget"),
                SyntheticBudgetSpec(month=month_str, category_slug="groceries", limit_paise=700_000, notes="Priya groceries budget"),
            ]
        )

    # --- USER 3: Rohan Verma (sparse / edge-case synthetic user: current month + zero Nov spending) ---
    rohan_txs: list[SyntheticTransactionSpec] = []
    rohan_budgets: list[SyntheticBudgetSpec] = []
    cur_month_str = f"{cur_y:04d}-{cur_m:02d}"
    rohan_txs.extend(
        [
            SyntheticTransactionSpec(
                tx_type="income",
                amount_paise=6_500_000,  # ₹65,000.00
                category_slug="salary",
                occurred_on=_safe_day(cur_y, cur_m, 1),
                merchant="StartUp Labs",
                description="First month salary",
            ),
            SyntheticTransactionSpec(
                tx_type="expense",
                amount_paise=420_000,  # ₹4,200.00
                category_slug="food",
                occurred_on=_safe_day(cur_y, cur_m, min(6, today_ist.day)),
                merchant="Zomato",
                description="Team dinner",
            ),
            SyntheticTransactionSpec(
                tx_type="expense",
                amount_paise=180_000,  # ₹1,800.00
                category_slug="groceries",
                occurred_on=_safe_day(cur_y, cur_m, min(10, today_ist.day)),
                merchant="Blinkit",
                description="Kitchen staples",
            ),
        ]
    )
    rohan_budgets.append(
        SyntheticBudgetSpec(
            month=cur_month_str,
            category_slug="food",
            limit_paise=400_000,
            notes="Starter food budget",
        )
    )

    return [
        SyntheticUserDataset(
            email="aarav.sharma@finpilot.demo",
            full_name="Aarav Sharma",
            transactions=aarav_txs,
            budgets=aarav_budgets,
        ),
        SyntheticUserDataset(
            email="priya.nair@finpilot.demo",
            full_name="Priya Nair",
            transactions=priya_txs,
            budgets=priya_budgets,
        ),
        SyntheticUserDataset(
            email="rohan.verma@finpilot.demo",
            full_name="Rohan Verma",
            transactions=rohan_txs,
            budgets=rohan_budgets,
        ),
    ]


def ist_noon_for_date(d: date) -> datetime:
    return datetime.combine(d, time(12, 0), tzinfo=IST)


def deterministic_uuid(namespace: str, key: str) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_DNS, f"finpilot.demo.{namespace}.{key}")
