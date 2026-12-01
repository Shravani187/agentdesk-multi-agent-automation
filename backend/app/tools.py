"""Tools the research agent can use."""
import ipaddress
import re
import socket
from urllib.parse import urlparse

import httpx

from .config import settings


def safe_url(url: str) -> str | None:
    """Only public http(s) hosts: blocks SSRF into localhost, private networks and cloud metadata endpoints."""
    if not url:
        return None
    url = url if re.match(r"^https?://", url, re.I) else "https://" + url
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        return None
    try:
        addrs = {ai[4][0] for ai in socket.getaddrinfo(p.hostname, None)}
    except OSError:
        return None
    if any(not ipaddress.ip_address(a.split("%")[0]).is_global for a in addrs):
        return None
    return url


def fetch_site(url: str) -> str:
    """Return the page title, meta description and first visible text of a lead's website (max ~1200 chars)."""
    if not settings.fetch_websites:
        return "Website fetching is disabled."
    target = safe_url(url)
    if not target:
        return "No public website to check."
    try:
        r = httpx.get(target, timeout=8, follow_redirects=False, headers={"User-Agent": "AgentDesk research bot (portfolio demo)"})
        html = r.text[:200_000]
    except httpx.HTTPError as e:
        return f"Could not load the website ({type(e).__name__})."
    title = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
    desc = re.search(r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)', html, re.I)
    body = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", html, flags=re.I | re.S)
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body)).strip()
    parts = [f"Title: {title.group(1).strip()}" if title else "", f"Description: {desc.group(1).strip()}" if desc else "", f"Text: {text[:700]}"]
    return "\n".join(p for p in parts if p)[:1200]
