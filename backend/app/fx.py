"""Exchange rates from a verifiable source: European Central Bank reference rates via frankfurter.dev (free, no key).
Optional owner-configured fallback (FX_FALLBACK='{"as_of": "...", "source": "...", "rates": {"INR": ...}}').
If neither is available, conversions are reported as unverified and no converted figure is used."""
import json
import threading
import time

import httpx

from .config import settings

_lock = threading.Lock()
_cache: dict = {"at": 0.0, "data": None}


def rates() -> dict | None:
    """{'base': 'USD', 'as_of': 'YYYY-MM-DD', 'source': str, 'rates': {...}} or None."""
    with _lock:
        if _cache["data"] and time.time() - _cache["at"] < settings.fx_cache_hours * 3600:
            return _cache["data"]
    data = None
    if settings.fx_source_url:
        try:
            r = httpx.get(settings.fx_source_url, timeout=8)
            j = r.json()
            if r.status_code == 200 and j.get("rates"):
                data = {"base": j.get("base", "USD"), "as_of": j.get("date"), "source": "European Central Bank reference rates (frankfurter.dev)",
                        "rates": {**j["rates"], j.get("base", "USD"): 1.0}}
        except Exception:
            data = None
    if not data and settings.fx_fallback:
        try:
            f = json.loads(settings.fx_fallback)
            data = {"base": f.get("base", "USD"), "as_of": f["as_of"], "source": f.get("source", "owner-configured rate"), "rates": {**f["rates"], f.get("base", "USD"): 1.0}}
        except Exception:
            data = None
    if data:
        with _lock:
            _cache.update(at=time.time(), data=data)
    return data


def convert(amount: float, frm: str, to: str) -> dict:
    """{'value', 'rate', 'as_of', 'source', 'verified'}; value None when it can't be verified."""
    if frm == to:
        return {"value": round(amount, 2), "rate": 1.0, "as_of": None, "source": "same currency", "verified": True}
    r = rates()
    if not r or frm not in r["rates"] or to not in r["rates"]:
        return {"value": None, "rate": None, "as_of": r and r["as_of"], "source": r and r["source"], "verified": False}
    rate = r["rates"][to] / r["rates"][frm]
    return {"value": round(amount * rate, 2), "rate": round(rate, 6), "as_of": r["as_of"], "source": r["source"], "verified": True}
