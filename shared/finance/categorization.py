# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Explainable hybrid expense categorization engine (deterministic + user prefs + optional LLM).

Priority order:
1. Explicit category choice supplied by the authenticated user.
2. Authenticated user's confirmed merchant-category preference.
3. Normalized merchant mapping and deterministic keyword rules.
4. Optional local LLM classification (when called by the host layer, never overriding 1-3).
5. Fallback to 'other' when evidence is insufficient.

Never invents probabilistic confidence percentages.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from shared.finance.categories import normalize_category_input

_STRIP_SUFFIX_RE = re.compile(
    r"\b(pvt\.?\s*ltd\.?|private\s+limited|limited|ltd\.?|llp|inc\.?|india|online|store|outlet|pos|upi|pay)\b",
    re.IGNORECASE,
)
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def normalize_merchant_name(merchant: str | None) -> str:
    """Normalize merchant text to a stable key for preference lookup, recurrence, and duplicates."""
    raw = (merchant or "").strip().lower()
    if not raw:
        return ""
    cleaned = _STRIP_SUFFIX_RE.sub(" ", raw)
    cleaned = re.sub(r"\b\d{4,}\b", " ", cleaned)  # strip long store/order numbers
    cleaned = _NON_ALNUM_RE.sub(" ", cleaned)
    return " ".join(cleaned.split())[:160]


# Deterministic merchant -> (category_slug, human explanation)
_MERCHANT_RULES: tuple[tuple[tuple[str, ...], str, str], ...] = (
    (
        ("swiggy", "zomato", "dominos", "domino s", "pizza hut", "mcdonald", "kfc", "starbucks", "cafe coffee day", "ccd", "mtr", "haldiram", "saravana bhavan", "barbeque nation", "third wave", "blue tokai"),
        "food",
        "Known food delivery, cafe, or restaurant merchant",
    ),
    (
        ("bigbasket", "blinkit", "zepto", "instamart", "dmart", "d mart", "reliance fresh", "reliance smart", "more supermarket", "spencer", "nature s basket", "jiomart", "star bazaar", "kirana", "supermarket", "grocery"),
        "groceries",
        "Known grocery or supermarket merchant",
    ),
    (
        ("amazon", "flipkart", "myntra", "ajio", "meesho", "nykaa", "croma", "reliance digital", "vijay sales", "decathlon", "ikea", "westside", "zara", "h m", "lifestyle", "shoppers stop"),
        "shopping",
        "Known retail or e-commerce shopping merchant",
    ),
    (
        ("uber", "ola", "rapido", "namma yatri", "irctc", "indigo", "air india", "vistara", "akasa", "spicejet", "makemytrip", "goibibo", "redbus", "easemytrip", "cleartrip", "metro", "fastag", "hpcl", "bpcl", "iocl", "indian oil", "shell"),
        "travel",
        "Known transit, airline, fuel, or cab merchant",
    ),
    (
        ("bookmyshow", "pvr", "inox", "cinepolis", "district", "steam", "playstation", "xbox", "bowling"),
        "entertainment",
        "Known cinema, ticketing, or entertainment merchant",
    ),
    (
        ("bescom", "tata power", "adani electricity", "msedcl", "bwssb", "indane", "hp gas", "bharat gas", "mahanagar gas", "act fibernet", "jiofiber", "airtel broadband", "airtel prepaid", "airtel postpaid", "jio", "vodafone", "vi "),
        "utilities",
        "Known electricity, gas, water, telecom, or broadband provider",
    ),
    (
        ("apollo", "medplus", "1mg", "tata 1mg", "pharmeasy", "netmeds", "practo", "manipal hospital", "fortis", "max healthcare", "narayana", "cloudnine", "thyrocare", "lal path", "diagnostics", "pharmacy", "hospital", "clinic"),
        "healthcare",
        "Known pharmacy, hospital, or diagnostics provider",
    ),
    (
        ("coursera", "udemy", "upgrad", "scaler", "unacademy", "byju", "vedantu", "edx", "pluralsight", "university", "college", "school", "tuition", "books", "crossword"),
        "education",
        "Known education, course, or academic merchant",
    ),
    (
        ("netflix", "spotify", "amazon prime", "prime video", "hotstar", "disney", "sony liv", "zee5", "apple one", "icloud", "google one", "youtube premium", "chatgpt", "notion", "microsoft 365", "adobe", "linkedin premium"),
        "subscriptions",
        "Known digital subscription service",
    ),
    (
        ("nobroker", "magicbricks", "rentmojo", "house rent", "landlord", "apartment maintenance", "mygate"),
        "rent",
        "Known rent or housing maintenance payee",
    ),
)

_KEYWORD_RULES: tuple[tuple[tuple[str, ...], str, str], ...] = (
    (("restaurant", "dinner", "lunch", "breakfast", "biryani", "coffee", "tea", "bakery", "cafe", "dining", "meal", "pizza", "burger", "snacks"), "food", "Food or dining keyword detected"),
    (("vegetable", "fruits", "milk", "bread", "provisions", "ration", "supermarket", "grocer", "atta", "dal", "rice"), "groceries", "Grocery item keyword detected"),
    (("medicine", "tablet", "capsule", "prescription", "doctor", "consultation", "dental", "medical", "lab test", "blood test", "clinic", "hospital"), "healthcare", "Healthcare or pharmacy keyword detected"),
    (("flight", "train", "bus", "ticket", "petrol", "diesel", "fuel", "toll", "parking", "cab", "auto", "taxi", "hotel"), "travel", "Travel or commute keyword detected"),
    (("electricity", "power bill", "water bill", "gas bill", "broadband", "internet", "recharge", "mobile bill", "utility"), "utilities", "Utility bill keyword detected"),
    (("subscription", "monthly plan", "annual plan", "renewal", "membership", "streaming", "cloud storage"), "subscriptions", "Subscription or renewal keyword detected"),
    (("rent", "lease", "security deposit", "maintenance"), "rent", "Housing or rent keyword detected"),
    (("movie", "cinema", "concert", "theatre", "game", "bowling", "amusement"), "entertainment", "Entertainment keyword detected"),
    (("course", "tuition", "exam fee", "textbook", "workshop", "certification", "coaching"), "education", "Education keyword detected"),
    (("clothes", "shoes", "electronics", "gadget", "apparel", "furniture", "order"), "shopping", "Retail shopping keyword detected"),
)


@dataclass(slots=True, frozen=True)
class CategorySuggestion:
    category_slug: str
    category_name: str
    source: str  # "explicit_user" | "user_preference" | "merchant_rule" | "keyword_rule" | "llm" | "fallback"
    explanation: str
    normalized_merchant: str
    ambiguous: bool = False
    alternatives: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "category_slug": self.category_slug,
            "category_name": self.category_name,
            "source": self.source,
            "explanation": self.explanation,
            "normalized_merchant": self.normalized_merchant,
            "ambiguous": self.ambiguous,
            "alternatives": list(self.alternatives),
        }


def _name_for_slug(slug: str, available_categories: list[dict[str, Any]] | None) -> str:
    if available_categories:
        for cat in available_categories:
            if str(cat.get("slug", "")).lower() == slug.lower():
                return str(cat.get("name") or slug.replace("_", " ").title())
    return slug.replace("_", " ").title()


def suggest_category_hybrid(
    *,
    merchant: str = "",
    description: str = "",
    explicit_category: str | None = None,
    user_preferences: dict[str, str] | None = None,
    available_categories: list[dict[str, Any]] | None = None,
    llm_suggestion: tuple[str, str] | None = None,
) -> CategorySuggestion:
    """Return an explainable category suggestion following strict deterministic precedence."""
    norm_merch = normalize_merchant_name(merchant)
    cats_list = available_categories or []

    # 1. Explicit user category NEVER gets overridden
    if explicit_category and explicit_category.strip():
        norm_explicit = normalize_category_input(explicit_category, cats_list)
        if norm_explicit.status == "resolved" and norm_explicit.slug:
            return CategorySuggestion(
                category_slug=norm_explicit.slug,
                category_name=_name_for_slug(norm_explicit.slug, cats_list),
                source="explicit_user",
                explanation="Explicit category chosen by the user.",
                normalized_merchant=norm_merch,
            )

    # 2. Authenticated user's confirmed merchant-category preference
    if norm_merch and user_preferences:
        pref_slug = user_preferences.get(norm_merch)
        if pref_slug:
            return CategorySuggestion(
                category_slug=pref_slug,
                category_name=_name_for_slug(pref_slug, cats_list),
                source="user_preference",
                explanation=f"Matched your saved preference for '{merchant.strip()}'.",
                normalized_merchant=norm_merch,
            )

    # 3. Deterministic merchant mapping rules (handles both spaced and OCR space-collapsed text)
    combined_merch = f" {norm_merch} "
    compact_merch = norm_merch.replace(" ", "")
    matched_merch_cats: list[tuple[str, str]] = []
    if norm_merch:
        for tokens, slug, reason in _MERCHANT_RULES:
            if any(
                (tok in norm_merch) or (tok.replace(" ", "") in compact_merch and len(tok.replace(" ", "")) >= 4)
                for tok in tokens
            ):
                matched_merch_cats.append((slug, reason))
                break
        if matched_merch_cats:
            slug, reason = matched_merch_cats[0]
            # Handle ambiguous multi-purpose merchants like Amazon (shopping vs groceries/prime)
            if "amazon" in combined_merch and description:
                desc_l = description.lower()
                if any(k in desc_l for k in ("fresh", "grocery", "pantry", "milk", "vegetable")):
                    return CategorySuggestion(
                        category_slug="groceries",
                        category_name=_name_for_slug("groceries", cats_list),
                        source="keyword_rule",
                        explanation="Amazon order description indicates groceries.",
                        normalized_merchant=norm_merch,
                        ambiguous=False,
                    )
                if "prime" in desc_l and any(k in desc_l for k in ("membership", "subscription", "annual")):
                    return CategorySuggestion(
                        category_slug="subscriptions",
                        category_name=_name_for_slug("subscriptions", cats_list),
                        source="keyword_rule",
                        explanation="Amazon Prime membership indicates a subscription.",
                        normalized_merchant=norm_merch,
                        ambiguous=False,
                    )
            is_ambig = any(tok in norm_merch for tok in ("swiggy", "amazon", "reliance", "apple")) and not description.strip()
            alts: tuple[str, ...] = ()
            if "swiggy" in norm_merch and is_ambig:
                alts = ("food", "groceries")
            elif "amazon" in norm_merch and is_ambig:
                alts = ("shopping", "groceries", "subscriptions")
            elif "reliance" in norm_merch and is_ambig:
                alts = ("groceries", "shopping")
            return CategorySuggestion(
                category_slug=slug,
                category_name=_name_for_slug(slug, cats_list),
                source="merchant_rule",
                explanation=reason + (" (multi-purpose merchant; please verify)" if is_ambig else "."),
                normalized_merchant=norm_merch,
                ambiguous=is_ambig,
                alternatives=alts,
            )

    # 4. Deterministic keyword rules across merchant + description (handles OCR collapsed words >= 6 chars)
    blob = f"{merchant} {description}".lower()
    compact_blob = blob.replace(" ", "")
    keyword_hits: dict[str, str] = {}
    for tokens, slug, reason in _KEYWORD_RULES:
        if any(
            re.search(rf"\b{re.escape(tok)}\b", blob)
            or (len(tok) >= 6 and tok.replace(" ", "") in compact_blob)
            for tok in tokens
        ):
            keyword_hits[slug] = reason
    if len(keyword_hits) == 1:
        slug, reason = next(iter(keyword_hits.items()))
        return CategorySuggestion(
            category_slug=slug,
            category_name=_name_for_slug(slug, cats_list),
            source="keyword_rule",
            explanation=f"{reason}.",
            normalized_merchant=norm_merch,
        )
    if len(keyword_hits) >= 2:
        slugs = tuple(keyword_hits.keys())
        first_slug = slugs[0]
        return CategorySuggestion(
            category_slug=first_slug,
            category_name=_name_for_slug(first_slug, cats_list),
            source="keyword_rule",
            explanation=f"Multiple categories matched ({', '.join(slugs)}); please review.",
            normalized_merchant=norm_merch,
            ambiguous=True,
            alternatives=slugs,
        )

    # 5. Optional local LLM classification (only when provided and valid)
    if llm_suggestion is not None:
        llm_cat, llm_reason = llm_suggestion
        norm_llm = normalize_category_input(llm_cat, cats_list)
        if norm_llm.status == "resolved" and norm_llm.slug:
            return CategorySuggestion(
                category_slug=norm_llm.slug,
                category_name=_name_for_slug(norm_llm.slug, cats_list),
                source="llm",
                explanation=llm_reason or "Suggested by local AI classifier based on text cues.",
                normalized_merchant=norm_merch,
                ambiguous=True,
            )

    # 6. Safe unclassified fallback
    return CategorySuggestion(
        category_slug="other",
        category_name=_name_for_slug("other", cats_list),
        source="fallback",
        explanation="Insufficient merchant or description cues; defaulted to Other for review.",
        normalized_merchant=norm_merch,
        ambiguous=True,
    )
