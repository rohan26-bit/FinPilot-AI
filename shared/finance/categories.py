# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Deterministic category normalization backed by authenticated user's categories."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

# Unambiguous domain aliases -> canonical category slug
DEFAULT_CATEGORY_ALIASES: dict[str, str] = {
    "food": "food",
    "dining": "food",
    "restaurant": "food",
    "restaurants": "food",
    "eating out": "food",
    "eat out": "food",
    "lunch": "food",
    "dinner": "food",
    "breakfast": "food",
    "cafe": "food",
    "coffee": "food",
    "groceries": "groceries",
    "grocery": "groceries",
    "supermarket": "groceries",
    "vegetables": "groceries",
    "shopping": "shopping",
    "clothes": "shopping",
    "electronics": "shopping",
    "travel": "travel",
    "transport": "travel",
    "transportation": "travel",
    "commute": "travel",
    "cab": "travel",
    "taxi": "travel",
    "uber": "travel",
    "ola": "travel",
    "flight": "travel",
    "train": "travel",
    "metro": "travel",
    "entertainment": "entertainment",
    "movies": "entertainment",
    "movie": "entertainment",
    "cinema": "entertainment",
    "utilities": "utilities",
    "utility": "utilities",
    "electricity": "utilities",
    "water bill": "utilities",
    "internet": "utilities",
    "broadband": "utilities",
    "mobile recharge": "utilities",
    "healthcare": "healthcare",
    "health": "healthcare",
    "medical": "healthcare",
    "medicines": "healthcare",
    "medicine": "healthcare",
    "pharmacy": "healthcare",
    "doctor": "healthcare",
    "education": "education",
    "tuition": "education",
    "course": "education",
    "courses": "education",
    "books": "education",
    "rent": "rent",
    "housing": "rent",
    "house rent": "rent",
    "subscriptions": "subscriptions",
    "subscription": "subscriptions",
    "streaming": "subscriptions",
    "salary": "salary",
    "paycheck": "salary",
    "other income": "other_income",
    "other_income": "other_income",
    "bonus": "other_income",
    "freelance": "other_income",
    "other": "other",
}

# Inherently ambiguous terms that must NOT silently pick a single category
AMBIGUOUS_CATEGORY_TERMS: dict[str, tuple[str, ...]] = {
    "bills": ("utilities", "rent", "subscriptions"),
    "bill": ("utilities", "rent", "subscriptions"),
    "misc": ("other", "shopping"),
    "miscellaneous": ("other", "shopping"),
    "home": ("rent", "utilities", "groceries"),
}


@dataclass(frozen=True, slots=True)
class CategoryResolution:
    status: Literal["resolved", "ambiguous", "unknown"]
    slug: str | None = None
    name: str | None = None
    candidates: tuple[str, ...] = ()
    normalized_from: str | None = None
    message: str | None = None


def _build_lookup(
    user_categories: list[dict[str, Any]] | None,
) -> tuple[dict[str, tuple[str, str]], set[str]]:
    """Return (phrase -> (slug, display_name), valid_slugs) from authenticated categories."""
    phrase_map: dict[str, tuple[str, str]] = {}
    valid_slugs: set[str] = set()

    if user_categories:
        for cat in user_categories:
            slug = str(cat.get("slug", "")).strip().lower()
            name = str(cat.get("name", slug)).strip()
            if not slug:
                continue
            valid_slugs.add(slug)
            phrase_map[slug] = (slug, name)
            phrase_map[name.lower()] = (slug, name)
            for part in re.split(r"[&/]+", name.lower()):
                cleaned = part.strip()
                if cleaned and cleaned not in AMBIGUOUS_CATEGORY_TERMS:
                    phrase_map.setdefault(cleaned, (slug, name))
    else:
        for slug in {
            "food",
            "groceries",
            "shopping",
            "travel",
            "entertainment",
            "utilities",
            "healthcare",
            "education",
            "rent",
            "subscriptions",
            "salary",
            "other_income",
            "other",
        }:
            valid_slugs.add(slug)
            phrase_map[slug] = (slug, slug.replace("_", " ").title())

    for alias, target_slug in DEFAULT_CATEGORY_ALIASES.items():
        if target_slug in valid_slugs:
            display = phrase_map.get(target_slug, (target_slug, target_slug.title()))[1]
            phrase_map.setdefault(alias, (target_slug, display))

    return phrase_map, valid_slugs


def normalize_category_input(
    raw_value: str,
    user_categories: list[dict[str, Any]] | None = None,
) -> CategoryResolution:
    """Resolve an explicit category name, slug, or safe alias against user_categories."""
    cleaned = raw_value.strip().lower()
    if not cleaned:
        return CategoryResolution(status="unknown", message="Category value cannot be empty.")

    if cleaned in AMBIGUOUS_CATEGORY_TERMS:
        cands = AMBIGUOUS_CATEGORY_TERMS[cleaned]
        return CategoryResolution(
            status="ambiguous",
            candidates=cands,
            message=f"'{raw_value}' could refer to multiple categories ({', '.join(cands)}). Please clarify which one you mean.",
        )

    phrase_map, valid_slugs = _build_lookup(user_categories)
    if cleaned in phrase_map:
        slug, name = phrase_map[cleaned]
        return CategoryResolution(
            status="resolved",
            slug=slug,
            name=name,
            normalized_from=raw_value if cleaned != slug else None,
        )

    # Multi-word combined phrasing of aliases resolving to same canonical slug (e.g. "dining and food")
    matched_slugs = extract_categories_from_text(cleaned, user_categories)
    if len(matched_slugs) == 1:
        slug = matched_slugs[0]
        return CategoryResolution(
            status="resolved",
            slug=slug,
            name=phrase_map.get(slug, (slug, slug))[1],
            normalized_from=raw_value,
        )
    if len(matched_slugs) > 1:
        return CategoryResolution(
            status="ambiguous",
            candidates=tuple(matched_slugs),
            message=f"Multiple distinct categories referenced ({', '.join(matched_slugs)}). Please specify one category.",
        )

    valid_list = ", ".join(sorted(valid_slugs))
    return CategoryResolution(
        status="unknown",
        message=f"Unknown category '{raw_value}'. Available categories: {valid_list}.",
    )


def extract_categories_from_text(
    text: str,
    user_categories: list[dict[str, Any]] | None = None,
) -> list[str]:
    """Extract ordered unique canonical category slugs present in natural-language text."""
    lower = text.lower()
    phrase_map, _ = _build_lookup(user_categories)

    # Sort longest phrases first ("eating out", "other income", "water bill")
    ordered_phrases = sorted(phrase_map.keys(), key=lambda p: (-len(p), p))
    hits: list[tuple[int, str]] = []
    seen_slugs: set[str] = set()
    consumed_spans: list[tuple[int, int]] = []

    for phrase in ordered_phrases:
        for m in re.finditer(rf"(?<![a-z0-9_]){re.escape(phrase)}(?![a-z0-9_])", lower):
            s, e = m.span()
            if any(not (e <= cs or s >= ce) for cs, ce in consumed_spans):
                continue
            consumed_spans.append((s, e))
            slug, _ = phrase_map[phrase]
            if slug not in seen_slugs:
                seen_slugs.add(slug)
                hits.append((s, slug))

    hits.sort(key=lambda pair: pair[0])
    return [slug for _, slug in hits]


def resolve_single_category_from_text(
    text: str,
    user_categories: list[dict[str, Any]] | None = None,
) -> CategoryResolution:
    """Resolve at most one unambiguous category from free text, requesting clarification if ambiguous."""
    lower = text.lower()
    slugs = extract_categories_from_text(lower, user_categories)

    # Check explicitly ambiguous terms only when no concrete category resolved
    if not slugs:
        for term, cands in AMBIGUOUS_CATEGORY_TERMS.items():
            if re.search(rf"(?<![a-z0-9_]){re.escape(term)}(?![a-z0-9_])", lower):
                return CategoryResolution(
                    status="ambiguous",
                    candidates=cands,
                    message=f"Could you clarify which category you mean by '{term}' ({', '.join(cands)})?",
                )
        return CategoryResolution(status="unknown", message="No recognized category found.")

    if len(slugs) > 1:
        return CategoryResolution(
            status="ambiguous",
            candidates=tuple(slugs),
            message=f"Multiple categories mentioned ({', '.join(slugs)}). Please specify one category.",
        )

    phrase_map, _ = _build_lookup(user_categories)
    slug = slugs[0]
    return CategoryResolution(status="resolved", slug=slug, name=phrase_map.get(slug, (slug, slug))[1])
