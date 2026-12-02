"""Service catalog and deterministic pricing, loaded from the business owner's config (business.json).
Agents call these functions as tools, so prices, timelines and deposits are never invented by a model."""
import json
from pathlib import Path

from .config import settings

_path = Path(settings.business_config)
BUSINESS = json.loads((_path if _path.is_absolute() else Path(__file__).resolve().parent.parent / _path).read_text(encoding="utf-8"))
SERVICES = BUSINESS["services"]
SIZES = BUSINESS["scopes"]  # project scope -> extra units on top of the base package (NOT the client's business size)
CURRENCY = BUSINESS["catalog_currency"]
DEPOSIT_PERCENT = BUSINESS["deposit_percent"]


def quote(service: str, size: str = "medium") -> dict:
    s = SERVICES.get(service)
    if not s:
        return {"service": service, "name": "Custom project", "total": None, "days": None, "currency": CURRENCY,
                "note": "Quotation pending: needs a short discovery conversation before pricing."}
    extra = SIZES.get(size, SIZES["medium"])
    total = s["base"] + extra * s["per"]
    return {"service": service, "name": s["name"], "size": size, "base": s["base"], "extras": extra, "unit": s["unit"],
            "per": s["per"], "total": total, "currency": CURRENCY, "days": s["days"] + extra * s.get("days_per_unit", 2),
            "deposit": round(total * DEPOSIT_PERCENT / 100)}


def describe(service: str) -> str:
    s = SERVICES.get(service)
    if not s:
        return "Not in the standard catalog: a discovery conversation is needed before pricing."
    return f"{s['name']}: from {CURRENCY} {s['base']:,} (+{s['per']:,} per {s['unit']}), about {s['days']} days for the base package."
