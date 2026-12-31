"""Canonical commercial plans and entitlements for AcidIA tenants.

Amounts are MXN cents. Monthly quotas reset each billing period and never roll over.
This module is intentionally side-effect free; persistence and enforcement live in the
API layer so every channel can share the same tenant-level policy.
"""
from copy import deepcopy
from typing import Any


PLAN_DEFINITIONS: dict[str, dict[str, Any]] = {
    "starter_web": {
        "name": "Starter Web",
        "billing": {"monthly_price_mxn_cents": 250_000, "setup_fee_mxn_cents": 200_000},
        "limits": {
            "tokens_input_monthly": 900_000,
            "tokens_output_monthly": 100_000,
            "tokens_total_monthly": 1_000_000,
            "whatsapp_utility_monthly": 200,
            "catalog_products": 20,
        },
        "features": {
            "website": True,
            "internal_catalog": True,
            "payments": True,
            "meta": True,
            "whatsapp": True,
            "google_calendar": True,
            "shopify": False,
            "mercadolibre": False,
            "bulk_product_import": False,
            "google_sheets_sync": False,
            "analytics": True,
            "tag_manager": True,
            "seo_study": True,
        },
    },
    "founders": {
        "name": "Founders",
        "billing": {"monthly_price_mxn_cents": 50_000, "setup_fee_mxn_cents": 0},
        "limits": {
            "tokens_input_monthly": 900_000,
            "tokens_output_monthly": 100_000,
            "tokens_total_monthly": 1_000_000,
            "whatsapp_utility_monthly": 200,
            "catalog_products": 20,
        },
        "features": {
            "website": True,
            "internal_catalog": True,
            "payments": True,
            "meta": True,
            "whatsapp": True,
            "google_calendar": True,
            "shopify": False,
            "mercadolibre": False,
            "bulk_product_import": False,
            "google_sheets_sync": False,
            "analytics": True,
            "tag_manager": True,
            "seo_study": True,
        },
    },
    "ecommerce": {
        "name": "E-commerce",
        "billing": {"monthly_price_mxn_cents": 400_000, "setup_fee_mxn_cents": 300_000},
        "limits": {
            "tokens_input_monthly": 900_000,
            "tokens_output_monthly": 100_000,
            "tokens_total_monthly": 1_000_000,
            "whatsapp_utility_monthly": 300,
            "catalog_products": 100,
        },
        "features": {
            "website": True,
            "internal_catalog": True,
            "payments": True,
            "meta": True,
            "whatsapp": True,
            "google_calendar": True,
            "shopify": True,
            "mercadolibre": True,
            "bulk_product_import": True,
            "google_sheets_sync": True,
            "analytics": True,
            "tag_manager": True,
            "seo_study": True,
        },
    },
}

_PLAN_ALIASES = {
    "starter": "starter_web",
    "starter-web": "starter_web",
    "starter_web": "starter_web",
    "founder": "founders",
    "founders": "founders",
    "founders-plan": "founders",
    "e-commerce": "ecommerce",
    "e_commerce": "ecommerce",
    "ecommerce": "ecommerce",
}


def normalize_plan_key(plan: str | None) -> str | None:
    """Return a canonical plan key; unknown or empty values return None."""
    key = str(plan or "").strip().lower()
    return _PLAN_ALIASES.get(key)


def get_plan_definition(plan: str | None) -> dict[str, Any] | None:
    """Return a defensive copy of a plan definition."""
    key = normalize_plan_key(plan)
    definition = PLAN_DEFINITIONS.get(key) if key else None
    return deepcopy(definition) if definition else None


def has_feature(plan: str | None, feature: str) -> bool:
    """Fail closed: unknown plans and unknown features are not entitled."""
    definition = get_plan_definition(plan)
    return bool(definition and definition["features"].get(feature, False))


def get_limit(plan: str | None, limit: str) -> int:
    """Fail closed with a zero quota for unknown plans or limits."""
    definition = get_plan_definition(plan)
    if not definition:
        return 0
    return int(definition["limits"].get(limit, 0))
