"""Offline-First Online Safety Shield: Phishing URLs, Scam SMS Triage, and Password Hygiene."""

from __future__ import annotations

import ipaddress
import math
import re
from collections import Counter
from typing import Any
from urllib.parse import urlparse

_SUSPICIOUS_TLDS = {
    "tk", "ml", "ga", "cf", "gq", "zip", "mov", "top", "xyz", "click", "link", "work", "loan", "icu",
}

_BRAND_IMPERSONATION_TOKENS = (
    "paypal", "sbi", "hdfc", "icici", "axisbank", "kotak", "paytm", "phonepe", "gpay",
    "microsoft", "apple", "google", "amazon", "netflix", "aadhaar", "incometax", "epfo",
)

_COMMON_WEAK_PASSWORDS = {
    "password", "123456", "12345678", "qwerty", "abc123", "admin", "letmein",
    "welcome", "iloveyou", "pass1234", "sara123", "password123", "000000",
}

_SCAM_PHRASE_PATTERNS: list[tuple[str, int, str]] = [
    (r"\b(?:kyc\s+(?:update|suspended|blocked|expired)|pan\s+card\s+update)\b", 35, "KYC / account suspension social-engineering lure"),
    (r"\b(?:share|tell|send|forward)\s+(?:your\s+)?(?:otp|pin|cvv|mpin|upi\s*pin)\b", 45, "Requests sensitive OTP/PIN/CVV (never share)"),
    (r"\b(?:won|winner|lottery|prize|jackpot|claim\s+reward)\b", 30, "Unsolicited prize or lottery claim lure"),
    (r"\b(?:click\s+(?:here|below|link)|verify\s+immediately|urgent\s+action\s+required)\b", 20, "High-pressure urgency / click-now lure"),
    (r"\b(?:anydesk|teamviewer|quicksupport|rustdesk)\b", 35, "Remote-desktop screen-share scam trigger"),
]

_URL_RE = re.compile(r"https?://[^\s<>'\"]+", re.IGNORECASE)


def inspect_url_safety(url: str) -> dict[str, Any]:
    """Analyze a URL locally for phishing, homoglyphs, IP literals, suspicious TLDs, and credential traps."""
    raw = str(url or "").strip()
    if not raw:
        return {"ok": False, "error": "URL is empty", "risk_score": 0, "verdict": "invalid"}

    if "://" not in raw and "." in raw:
        raw = f"https://{raw}"
    parsed = urlparse(raw)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower().strip(".")
    reasons: list[str] = []
    score = 0

    if scheme not in ("http", "https"):
        score += 60
        reasons.append(f"Unsafe URI scheme '{scheme or 'missing'}'")
    elif scheme == "http" and host not in ("127.0.0.1", "localhost"):
        score += 18
        reasons.append("Unencrypted HTTP connection on non-local host")

    if not host:
        score += 50
        reasons.append("Missing hostname")
    else:
        try:
            ip = ipaddress.ip_address(host)
            if not (ip.is_private or ip.is_loopback):
                score += 45
                reasons.append(f"Raw public IP URL ({host}) frequently used in phishing/payload drops")
        except ValueError:
            pass

        if "xn--" in host:
            score += 40
            reasons.append("Internationalized punycode ('xn--') homoglyph risk")
        if parsed.username or parsed.password:
            score += 35
            reasons.append("Embedded credentials '@' trick in URL authority")

        labels = [p for p in host.split(".") if p]
        tld = labels[-1] if labels else ""
        if tld in _SUSPICIOUS_TLDS:
            score += 22
            reasons.append(f"High-abuse TLD '.{tld}'")
        if len(labels) >= 4:
            score += 12
            reasons.append(f"Deeply nested subdomains ({len(labels)} levels)")
        if host.count("-") >= 3:
            score += 15
            reasons.append("Excessive hyphens in domain name")

        domain_base = ".".join(labels[-2:]) if len(labels) >= 2 else host
        for brand in _BRAND_IMPERSONATION_TOKENS:
            if brand in host and not (domain_base.startswith(f"{brand}.") or domain_base == f"{brand}.com" or domain_base == f"{brand}.in" or domain_base == f"{brand}.co.in"):
                score += 32
                reasons.append(f"Possible '{brand}' brand lookalike outside official apex domain")
                break

    path_q = f"{parsed.path}?{parsed.query}".lower()
    if any(tok in path_q for tok in ("login", "verify", "update-kyc", "signin", "wallet", "reset-pin")):
        if score > 0:
            score += 14
            reasons.append("Credential or KYC verification path combined with other risk flags")

    capped = min(100, score)
    verdict = "high_risk" if capped >= 50 else ("caution" if capped >= 20 else "safe")
    tips = [
        "Verify the exact apex domain before entering passwords or OTPs.",
        "Never install remote-support apps or approve collect UPI requests from links.",
    ] if capped >= 20 else ["Domain syntax and structure look normal; still verify HTTPS padlock on login."]

    return {
        "ok": True,
        "url": raw,
        "host": host,
        "risk_score": capped,
        "verdict": verdict,
        "reasons": reasons or ["No phishing/lookalike indicators found"],
        "recommendations": tips,
    }


def inspect_message_safety(text: str, sender: str = "") -> dict[str, Any]:
    """Scan an SMS, email, or chat message for phishing URLs and social-engineering scams."""
    body = str(text or "").strip()
    score = 0
    findings: list[str] = []

    for pat, weight, desc in _SCAM_PHRASE_PATTERNS:
        if re.search(pat, body, flags=re.IGNORECASE):
            score += weight
            findings.append(desc)

    urls = _URL_RE.findall(body)
    url_reports = [inspect_url_safety(u) for u in urls[:5]]
    for rep in url_reports:
        if int(rep.get("risk_score") or 0) >= 20:
            score += int(rep["risk_score"] * 0.65)
            findings.append(f"Link '{rep.get('host') or rep.get('url')}': {', '.join(rep.get('reasons') or [])}")

    capped = min(100, score)
    verdict = "high_risk" if capped >= 50 else ("caution" if capped >= 20 else "safe")
    return {
        "ok": True,
        "sender": sender,
        "risk_score": capped,
        "verdict": verdict,
        "urls_found": len(urls),
        "url_reports": url_reports,
        "findings": findings or ["No phishing links or scam lures detected"],
    }


def check_password_hygiene(password: str) -> dict[str, Any]:
    """Evaluate password entropy and hygiene locally without storing or logging the secret."""
    pw = str(password or "")
    length = len(pw)
    lower = pw.lower().strip()
    warnings: list[str] = []

    if length < 12:
        warnings.append("Use at least 12-16 characters (or a 4-word passphrase).")
    if lower in _COMMON_WEAK_PASSWORDS:
        warnings.append("Matched a common breached/default password.")
    if re.search(r"(.)\1\1", pw):
        warnings.append("Contains 3+ repeated characters.")
    if re.search(r"(?:1234|abcd|qwerty)", lower):
        warnings.append("Contains sequential keyboard/digit patterns.")

    pool = 0
    if any(c.islower() for c in pw):
        pool += 26
    if any(c.isupper() for c in pw):
        pool += 26
    if any(c.isdigit() for c in pw):
        pool += 10
    if any(not c.isalnum() for c in pw):
        pool += 32

    entropy_bits = round(length * math.log2(max(1, pool)), 1) if length else 0.0
    if lower in _COMMON_WEAK_PASSWORDS or length < 8:
        strength = "weak"
    elif entropy_bits >= 65 and not warnings:
        strength = "strong"
    elif entropy_bits >= 45:
        strength = "moderate"
    else:
        strength = "weak"

    unique_ratio = round(len(Counter(pw)) / max(1, length), 2)
    return {
        "ok": True,
        "length": length,
        "entropy_bits": entropy_bits,
        "unique_ratio": unique_ratio,
        "strength": strength,
        "warnings": warnings or ["Good entropy and diversity. Use a unique password per site with 2FA enabled."],
    }
