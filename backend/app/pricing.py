"""Deterministic business assessment of a lead: budget vs catalog price, currency conversion, deadline feasibility,
deposit eligibility and the type of reply to send. Every number a proposal may contain comes from here."""
from .catalog import BUSINESS, CURRENCY, DEPOSIT_PERCENT, SERVICES, quote
from .extract import MAX_REASONABLE_USD, business_size, parse_budget, parse_deadline
from .fx import convert


def money(amount, currency) -> str:
    if amount is None:
        return "Quotation pending"
    if amount < 0:
        return "-" + money(-amount, currency)
    sym = {"USD": "$", "INR": "₹", "EUR": "€", "GBP": "£"}.get(currency)
    if currency == "INR":  # Indian digit grouping: 1,50,000
        s = f"{int(round(amount)):d}"
        head, tail = s[:-3], s[-3:]
        grouped = (",".join([head[max(0, i - 2):i] for i in range(len(head), 0, -2)][::-1]) + "," if head else "") + tail
        return f"₹{grouped}"
    v = f"{amount:,.0f}" if float(amount).is_integer() or amount >= 100 else f"{amount:,.2f}"
    return f"{sym}{v}" if sym else f"{currency} {v}"


def assess(text: str, service: str, scope: str) -> dict:
    budget = parse_budget(text)
    deadline = parse_deadline(text)
    q = quote(service, scope)
    small = quote(service, "small")
    known_service = service in SERVICES
    flags, questions = [], []

    # Budget and currency
    fx = None
    budget_catalog = None
    if budget["status"] == "ok":
        if budget["currency"] not in BUSINESS["supported_currencies"]:
            flags.append("unsupported_currency")
            questions.append(f"Could you confirm your budget in one of these currencies: {', '.join(BUSINESS['supported_currencies'])}?")
        else:
            fx = convert(budget["amount"], budget["currency"], CURRENCY)
            budget_catalog = fx["value"]
            if not fx["verified"]:
                flags.append("conversion_unverified")
            elif budget_catalog > MAX_REASONABLE_USD:
                flags.append("budget_implausible")
                questions.append("Could you double-check the budget figure? It looks unusually large for this kind of project.")
                budget_catalog = None
    elif budget["status"] == "ambiguous_currency":
        flags.append("currency_ambiguous")
        questions.append("Which currency is your budget in?")
    elif budget["status"] == "invalid":
        flags.append("budget_invalid")
        questions.append("What budget range are you working with for this project?")
    else:
        flags.append("budget_missing")
        questions.append("What budget range do you have in mind?")

    # Service and scope
    if not known_service:
        flags.append("service_unclear")
        questions.insert(0, "Could you tell me a bit more about what you need (for example a website, online store, app, chatbot or automation)?")

    budget_status = "unknown"
    if known_service and budget_catalog is not None:
        if budget_catalog >= q["total"]:
            budget_status = "within_budget"
        elif budget_catalog >= small["total"]:
            budget_status = "reduced_scope_fits"
            flags.append("needs_negotiation")
        else:
            budget_status = "below_minimum"
            flags.append("needs_negotiation")

    # Deadline feasibility
    deadline_status = "not_stated"
    if known_service and deadline["days"] is not None:
        if deadline["days"] < small["days"]:
            deadline_status = "infeasible"
            flags.append("deadline_conflict")
        elif deadline["days"] < q["days"]:
            deadline_status = "tight"
            flags.append("deadline_tight")
        else:
            deadline_status = "feasible"
    elif known_service:
        questions.append("When would you ideally like this to go live?")

    # Reply type: a firm quotation only when service, budget and timeline all check out
    if not known_service or budget["status"] != "ok" or "conversion_unverified" in flags or "budget_implausible" in flags or "unsupported_currency" in flags:
        proposal_type = "clarification"
    elif budget_status != "within_budget" or deadline_status in ("infeasible", "tight"):
        proposal_type = "negotiation"
    else:
        proposal_type = "quotation"
    if proposal_type == "clarification" and not questions:
        questions.append("Could you share a few more details about the scope?")

    deposit_allowed = proposal_type == "quotation"
    allowed = {q.get("total"), small.get("total"), q.get("deposit") if deposit_allowed else None, budget.get("amount"), budget_catalog}
    quote_in_budget_cur = None
    if known_service and budget["status"] == "ok" and fx and fx["verified"] and budget["currency"] != CURRENCY:
        back = convert(q["total"], CURRENCY, budget["currency"])
        quote_in_budget_cur = back["value"]
        small_back = convert(small["total"], CURRENCY, budget["currency"])["value"]
        allowed |= {quote_in_budget_cur, small_back}
        if deposit_allowed:
            allowed.add(convert(q["deposit"], CURRENCY, budget["currency"])["value"])

    return {
        "service": service, "service_name": q["name"], "scope": scope, "known_service": known_service,
        "catalog_currency": CURRENCY,
        "quote_total": q.get("total"), "quote_days": q.get("days"),
        "reduced_scope_total": small.get("total"), "reduced_scope_days": small.get("days"),
        "budget": {"status": budget["status"], "amount": budget.get("amount"), "currency": budget.get("currency"), "raw": budget.get("raw"),
                   "in_catalog_currency": budget_catalog},
        "fx": fx, "quote_in_budget_currency": quote_in_budget_cur,
        "difference": round(budget_catalog - q["total"], 2) if budget_catalog is not None and q.get("total") else None,
        "budget_status": budget_status,
        "deadline": {"days": deadline["days"], "raw": deadline["raw"], "status": deadline_status},
        "business_size": business_size(text),
        "deposit": {"allowed": deposit_allowed, "percent": DEPOSIT_PERCENT, "amount": q.get("deposit") if deposit_allowed else None,
                    "policy": BUSINESS["deposit_policy"]},
        "proposal_type": proposal_type, "flags": flags, "questions": questions[:4],
        "allowed_amounts": sorted(a for a in allowed if a),
    }


def facts_text(f: dict) -> str:
    """Human-readable facts for the writer prompt (never raw dicts)."""
    b, cur = f["budget"], f["catalog_currency"]
    lines = [f"Reply type: {f['proposal_type'].upper()}",
             f"Service: {f['service_name'] if f['known_service'] else 'Not clear yet'}"]
    if f["known_service"]:
        lines += [f"Catalog price for the requested scope: {money(f['quote_total'], cur)} (about {f['quote_days']} days)",
                  f"Smallest standard package: {money(f['reduced_scope_total'], cur)} (about {f['reduced_scope_days']} days)"]
    else:
        lines.append("Price: Quotation pending (do not state any price)")
    if b["status"] == "ok":
        conv = f["fx"]
        lines.append(f"Customer budget: {money(b['amount'], b['currency'])}" +
                     (f" = {money(b['in_catalog_currency'], cur)} at {conv['rate']} ({conv['source']}, {conv['as_of']})" if conv and conv["verified"] and b["currency"] != cur else
                      " (conversion could not be verified: do not state a converted figure)" if conv and not conv["verified"] else ""))
        if f["quote_in_budget_currency"]:
            lines.append(f"Catalog price in the customer's currency: {money(f['quote_in_budget_currency'], b['currency'])}")
    else:
        lines.append(f"Customer budget: Not provided ({b['status'].replace('_', ' ')})")
    lines.append(f"Budget assessment: {f['budget_status'].replace('_', ' ')}")
    d = f["deadline"]
    lines.append(f"Requested timeline: {d['raw'] or 'Not provided'} -> {d['status'].replace('_', ' ')}")
    lines.append(f"Business size: {f['business_size']}")
    dep = f["deposit"]
    lines.append(f"Deposit: {dep['percent']}% ({money(dep['amount'], cur)}), only after scope and price are agreed" if dep["allowed"]
                 else "Deposit: do NOT mention or request a deposit")
    if f["questions"]:
        lines.append("Questions to ask: " + " | ".join(f["questions"]))
    return "\n".join(f"- {x}" for x in lines)
