"""Check a pasted API key with its provider before it is saved. A port of app/Sources/FreefallCore/KeyCheck.swift.

One free GET that lists models or describes the key: no screenshot, no prompt, nothing billed. It goes where
the brain will send the key, the provider's own API or the base URL set for it (FREEFALL_<VENDOR>_BASE_URL).
A base URL the brain refuses never gets the key. Nothing here logs the key or shows an exception's text.
"""

from enum import Enum

import httpx
from engine import Config

from freefall.config import DEFAULT_BASE_URLS, _is_loopback


class Verdict(Enum):
    VALID = "Key checked and saved in Windows Credential Manager."
    LIMITED = "Key accepted and saved, but the company says it is over its limit or out of credit."
    REFUSED = "The company refused this key. Check it and paste it again."
    UNREACHABLE = "Could not check the key (no connection?). Save it anyway, or try again."
    NOT_VERIFIED = "Saved in Windows Credential Manager, not verified."

    @property
    def message(self):
        return self.value

    @property
    def saves(self):
        """Save without asking again."""
        return self in (Verdict.VALID, Verdict.LIMITED, Verdict.NOT_VERIFIED)


def bearer(key):
    return {"Authorization": f"Bearer {key}"}


# The path under the vendor's base URL, and the headers that carry the key.
ROUTES = {
    "openai": ("/models", bearer),
    "anthropic": ("/models", lambda key: {"x-api-key": key, "anthropic-version": "2023-06-01"}),
    "gemini": ("/models", lambda key: {"x-goog-api-key": key}),
    "openrouter": ("/key", bearer),
    "deepseek": ("/models", bearer),
}


def plan(vendor, key):
    """(url, headers, custom) for the check, or None when the key must not be sent anywhere."""
    if vendor not in ROUTES:
        return None
    try:
        base = Config().base_url(vendor)
    except ValueError:  # check_base_url: the brain would refuse this base URL too
        return None
    path, headers = ROUTES[vendor]
    return base + path, headers(key), base != DEFAULT_BASE_URLS[vendor]


def verdict(status, custom):
    """The HTTP status of the check, None for no answer. A custom base URL with no usable answer is not verified."""
    if status is None:
        return Verdict.NOT_VERIFIED if custom else Verdict.UNREACHABLE
    if 200 <= status < 300:
        return Verdict.VALID
    if status in (401, 403):
        return Verdict.REFUSED
    if status in (402, 429):
        return Verdict.LIMITED
    if status == 400 and not custom:  # Gemini answers 400 API_KEY_INVALID
        return Verdict.REFUSED
    return Verdict.NOT_VERIFIED if custom else Verdict.UNREACHABLE


def status_of(url, headers):
    """One GET with no redirects, 10 s at most. None on any failure."""
    try:
        with httpx.Client(timeout=10, follow_redirects=False, trust_env=not _is_loopback(httpx.URL(url).host)) as c:
            return c.get(url, headers=headers).status_code
    except Exception:
        return None


def check(vendor, key):
    """The verdict for this key. Vendors with no check, and base URLs the brain refuses, save as not verified."""
    if (request := plan(vendor, key)) is None:
        return Verdict.NOT_VERIFIED
    url, headers, custom = request
    return verdict(status_of(url, headers), custom)
