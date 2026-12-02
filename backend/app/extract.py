"""Deterministic extraction of budget, currency, deadline and business size from an enquiry (no LLM guessing)."""
import re

SYMBOLS = {"₹": "INR", "$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY"}
CODES = {"inr": "INR", "rs": "INR", "rs.": "INR", "rupee": "INR", "rupees": "INR", "usd": "USD", "dollar": "USD", "dollars": "USD",
         "eur": "EUR", "euro": "EUR", "euros": "EUR", "gbp": "GBP", "pound": "GBP", "pounds": "GBP", "aud": "AUD", "cad": "CAD",
         "sgd": "SGD", "jpy": "JPY", "chf": "CHF", "nzd": "NZD", "aed": "AED"}
MULT = {"k": 1e3, "thousand": 1e3, "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5, "l": 1e5, "crore": 1e7, "crores": 1e7, "cr": 1e7,
        "m": 1e6, "mn": 1e6, "million": 1e6}
NUM = r"-?\d[\d,]*(?:\.\d+)?"
CODE_RE = r"(?:inr|rs\.?|rupees?|usd|dollars?|eur|euros?|gbp|pounds?|aud|cad|sgd|jpy|chf|nzd|aed)"
MULT_RE = r"(?:k|thousand|lakhs?|lacs?|crores?|cr|million|mn|m|l)\b"
AMOUNT = re.compile(
    rf"(?P<sym>[₹$€£¥])\s?(?P<n1>{NUM})\s*(?P<m1>{MULT_RE})?"
    rf"|\b(?P<code1>{CODE_RE})\s?(?P<n2>{NUM})\s*(?P<m2>{MULT_RE})?"
    rf"|(?P<n3>{NUM})\s*(?P<m3>{MULT_RE})?\s*(?P<code2>{CODE_RE})\b"
    rf"|(?P<n4>{NUM})\s*(?P<m4>lakhs?|lacs?|crores?)\b", re.I)
BUDGET_CUE = re.compile(r"\b(budget|spend|afford|pay|price|cost|around|upto|up to|max|maximum|within)\b", re.I)
MAX_REASONABLE_USD = 5_000_000


def _num(s: str) -> float:
    return float(s.replace(",", ""))


def amounts(text: str) -> list[dict]:
    """All money amounts in text: [{amount, currency, raw}] (currency None if no symbol/code)."""
    out = []
    for m in AMOUNT.finditer(text):
        g = m.groupdict()
        n = g["n1"] or g["n2"] or g["n3"] or g["n4"]
        mult = (g["m1"] or g["m2"] or g["m3"] or g["m4"] or "").lower()
        cur = SYMBOLS.get(g["sym"]) if g["sym"] else CODES.get((g["code1"] or g["code2"] or "").lower())
        if g["n4"]:
            cur = "INR"  # lakh/crore only make sense in rupees
        value = _num(n) * MULT.get(mult, 1)
        out.append({"amount": value, "currency": cur, "raw": m.group(0).strip()})
    return out


def parse_budget(text: str) -> dict:
    """Budget the customer stated. status: ok | missing | ambiguous_currency | invalid."""
    found = amounts(text)
    if not found:
        bare = re.search(rf"\b(?:budget|spend|afford)\b[^.\d-]{{0,20}}({NUM})", text, re.I)
        if bare:
            return {"status": "ambiguous_currency", "amount": _num(bare.group(1)), "currency": None, "raw": bare.group(0),
                    "message": "A budget number was given without a currency."}
        if re.search(r"\b(no|zero|nil)\s+budget\b", text, re.I):
            return {"status": "invalid", "amount": 0, "currency": None, "raw": "no budget", "message": "The enquiry says there is no budget."}
        return {"status": "missing", "amount": None, "currency": None, "raw": None, "message": "No budget was mentioned."}
    # prefer an amount near a budget cue
    best = next((a for a in found if BUDGET_CUE.search(text[max(0, text.find(a["raw"]) - 40): text.find(a["raw"])])), found[0])
    if best["amount"] <= 0:
        return {**best, "status": "invalid", "message": "The budget must be a positive amount."}
    return {**best, "status": "ok", "message": ""}


WORDNUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "a": 1, "an": 1}


def parse_deadline(text: str) -> dict:
    """Stated deadline in days from now. days None = not stated."""
    t = text.lower()
    if re.search(r"\b(today|tonight)\b", t):
        return {"days": 0, "raw": "today"}
    if re.search(r"\btomorrow\b", t):
        return {"days": 1, "raw": "tomorrow"}
    m = re.search(r"\b(\d+|one|two|three|four|five|six|seven|eight|nine|ten|a|an)\s*(business\s+)?(day|week|month)s?\b", t)
    if m and re.search(r"\b(within|in|by|next|deadline|need|ready|live|launch|takes?|max)\b", t[max(0, m.start() - 30): m.start() + 1] + " need"):
        n = int(m.group(1)) if m.group(1).isdigit() else WORDNUM[m.group(1)]
        days = n * {"day": 1, "week": 7, "month": 30}[m.group(3)]
        return {"days": days, "raw": m.group(0)}
    if re.search(r"\bnext week\b", t):
        return {"days": 7, "raw": "next week"}
    if re.search(r"\bnext month\b", t):
        return {"days": 30, "raw": "next month"}
    if re.search(r"\b(asap|urgent(ly)?|immediately)\b", t):
        return {"days": None, "raw": "urgent (no date given)", "urgent": True}
    if re.search(r"\b(no (rush|urgency|hurry)|not urgent|flexible)\b", t):
        return {"days": None, "raw": "no urgency stated", "flexible": True}
    return {"days": None, "raw": None}


def business_size(text: str) -> str:
    """Only what the enquiry actually says; otherwise 'Unknown'."""
    t = text.lower()
    m = re.search(r"\b(\d[\d,]*)\s*(employees|staff|people|team members)\b", t)
    if m:
        return f"{m.group(1)} {m.group(2)} (stated)"
    for phrase, label in [("enterprise", "Enterprise (stated)"), ("startup", "Startup (stated)"), ("start-up", "Startup (stated)"),
                          ("starting a small business", "New small business (stated)"), ("small business", "Small business (stated)"),
                          ("freelancer", "Freelancer (stated)"), ("solo", "Solo business (stated)"), ("our company", "Company (size not stated)")]:
        if phrase in t:
            return label
    return "Unknown"
