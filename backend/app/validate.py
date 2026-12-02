"""Deterministic proposal validation. Critical issues block sending (UI, REST and MCP all go through this)."""
import re

from .catalog import DEPOSIT_PERCENT
from .extract import amounts

RAW_DATA = re.compile(r"\{\s*['\"]\w+['\"]\s*:|['\"]\w+['\"]\s*:\s*(None|True|False|\{|\[|\d)|\bNone\s*[,}\]]|\[\s*\{|</?\w+[^>]*>")
LINKS = re.compile(r"https?://|www\.|calendly|cal\.com|zoom\.us|meet\.google|bit\.ly|\[[^\]]*\]\([^)]*\)", re.I)
PROMISES = re.compile(r"\b(guarantee[ds]?|100% (success|satisfaction)|#1 ranking|unlimited revisions|risk[- ]free|no matter what)\b", re.I)
DISCOUNT = re.compile(r"\b(discount|% off|special (price|offer)|reduced (rate|fee)|waive[ds]?)\b", re.I)
PLACEHOLDER = re.compile(r"\[(your|client|company|name|date|link|amount)[^\]]*\]|\{\{|\}\}|<insert", re.I)
PROMISE_TIME = re.compile(r"\b(deliver|complete|launch|ready|finish|done|live|build)\w*\b[^.?!]{0,60}?\b(\d+|one|two|three|seven)\s*(business\s+)?(day|week)s?\b", re.I)
WORDNUM = {"one": 1, "two": 2, "three": 3, "seven": 7}
DEPOSIT = re.compile(r"\bdeposit\b", re.I)
NO_DEPOSIT = re.compile(r"\b(no|without( a)?|not (ask|request)\w*( for)?( a| any)?)\s+deposit", re.I)


def _close(v: float, allowed: list[float]) -> bool:
    return any(abs(v - a) <= max(0.51, 0.0005 * a) for a in allowed)  # rounding to whole units only


def validate(text: str, facts: dict | None) -> list[dict]:
    issues = []
    add = lambda code, sev, msg: issues.append({"code": code, "severity": sev, "message": msg})
    if not text or not text.strip():
        add("empty", "critical", "The proposal is empty.")
        return issues
    if RAW_DATA.search(text):
        add("raw_data", "critical", "Remove internal data (dictionaries, JSON, code or HTML tags) from the customer message.")
    if LINKS.search(text):
        add("invented_link", "critical", "Remove links: no booking/calendar integration is configured, so don't invent one.")
    if PROMISES.search(text):
        add("unsupported_promise", "critical", "Remove promises that can't be guaranteed (guaranteed results, unlimited revisions).")
    if DISCOUNT.search(text):
        add("unauthorized_discount", "critical", "Remove discounts or special prices: none are configured in the pricing policy.")
    if PLACEHOLDER.search(text):
        add("placeholder", "critical", "Replace template placeholders with real content.")
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*%", text):
        if float(m.group(1)) != DEPOSIT_PERCENT:
            add("unauthorized_percentage", "critical", f"'{m.group(0)}' isn't part of the pricing policy (only a {DEPOSIT_PERCENT}% deposit is).")
            break
    if not facts:
        return issues

    ptype = facts["proposal_type"]
    allowed = facts.get("allowed_amounts", [])
    for a in amounts(text):
        if a["amount"] >= 10 and not _close(a["amount"], allowed):
            add("unverified_amount", "critical", f"'{a['raw']}' doesn't match the catalog price, the customer's budget or a verified conversion.")
            break
    if ptype == "quotation" and facts.get("quote_total"):
        if not any(_close(a["amount"], [facts["quote_total"]] + ([facts["quote_in_budget_currency"]] if facts.get("quote_in_budget_currency") else []))
                   for a in amounts(text)):
            add("missing_total", "critical", f"State the quoted total from the price list ({facts['catalog_currency']} {facts['quote_total']:,}).")
    if ptype != "quotation" and DEPOSIT.search(text) and not NO_DEPOSIT.search(text):
        add("premature_deposit", "critical", "Don't request a deposit before the scope and price are agreed.")
    if not facts["known_service"] and any(_close(a["amount"], [facts.get("quote_total") or -1]) for a in amounts(text)):
        add("price_without_scope", "critical", "Don't quote a price before the service is clear: say the quotation is pending.")
    realistic = facts.get("reduced_scope_days") if ptype != "quotation" else facts.get("quote_days")
    if realistic:
        for m in PROMISE_TIME.finditer(text):
            n = int(m.group(2)) if m.group(2).isdigit() else WORDNUM.get(m.group(2).lower(), 99)
            days = n * (7 if m.group(4).lower() == "week" else 1)
            window = text[max(0, m.start() - 40): m.end() + 40].lower()
            if days < realistic and not re.search(r"\b(not|can't|cannot|isn't|unrealistic|wouldn't|won't|too short|phase 1|first phase|minimum)\b", window):
                add("unrealistic_timeline", "critical", f"'{m.group(0)}' promises less than the realistic {realistic} days.")
                break
    if ptype == "clarification" and "?" not in text:
        add("missing_questions", "critical", "This enquiry is incomplete: ask the clarification questions before quoting.")
    if ptype == "negotiation" and not re.search(r"\b(budget|scope|phase|timeline|option)\b", text, re.I):
        add("negotiation_unclear", "warning", "Explain the budget or timeline gap and the options.")
    if len(text.split()) > 350:
        add("too_long", "warning", "Shorten to under 300 words.")
    if not re.search(r"\b(reply|call|let me know|confirm|share|get back)\b", text, re.I):
        add("no_next_step", "warning", "End with a clear next step.")
    return issues


def critical(issues: list[dict]) -> list[dict]:
    return [i for i in issues if i["severity"] == "critical"]
