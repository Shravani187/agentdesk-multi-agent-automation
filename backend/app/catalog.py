"""Service catalog and deterministic pricing. Agents call `quote` as a tool so prices are never invented by a model."""

SERVICES = {
    "landing_page": {"name": "Landing page design & build", "base": 350, "per": 120, "unit": "extra section", "days": 7,
                     "keywords": ["landing", "one page", "launch page", "homepage", "single page"]},
    "website": {"name": "Business website (5-8 pages)", "base": 900, "per": 110, "unit": "extra page", "days": 18,
                "keywords": ["website", "site", "redesign", "pages", "wordpress", "webflow"]},
    "ecommerce": {"name": "E-commerce store", "base": 1400, "per": 25, "unit": "extra product template", "days": 25,
                  "keywords": ["shop", "store", "e-commerce", "ecommerce", "checkout", "shopify", "products"]},
    "mobile_app": {"name": "Mobile app UI design", "base": 1100, "per": 70, "unit": "extra screen", "days": 21,
                   "keywords": ["app", "ios", "android", "mobile", "screens"]},
    "ai_chatbot": {"name": "AI chatbot / RAG assistant", "base": 1200, "per": 150, "unit": "extra integration", "days": 14,
                   "keywords": ["chatbot", "ai assistant", "rag", "gpt", "llm", "faq bot", "support bot"]},
    "automation": {"name": "AI workflow automation", "base": 800, "per": 140, "unit": "extra workflow", "days": 10,
                   "keywords": ["automate", "automation", "workflow", "zapier", "n8n", "crm", "integration", "agent"]},
}
SIZES = {"small": 0, "medium": 3, "large": 7}  # extra units on top of the base package


def quote(service: str, size: str = "medium") -> dict:
    s = SERVICES.get(service)
    if not s:
        return {"service": service, "name": "Custom project", "total": None, "days": None,
                "note": "Needs a discovery call before pricing."}
    extra = SIZES.get(size, 3)
    total = s["base"] + extra * s["per"]
    return {"service": service, "name": s["name"], "size": size, "base": s["base"], "extras": extra, "unit": s["unit"],
            "per": s["per"], "total": total, "currency": "USD", "days": s["days"] + extra * 2,
            "deposit": round(total * 0.4)}


def describe(service: str) -> str:
    s = SERVICES.get(service)
    if not s:
        return "Not in the standard catalog: propose a paid discovery call."
    return f"{s['name']}: from ${s['base']} (+${s['per']} per {s['unit']}), about {s['days']} days for the base package."
