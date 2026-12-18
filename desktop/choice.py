"""Which planner can work on this PC, the first one to pick, and the offer when the selected one cannot work.

The Windows counterpart of app/Sources/FreefallCore/ModelChoice.swift. The pick order is the brain's
(freefall.first_model.pick). Only Settings and onboarding ask Codex which models it offers.
"""

import asyncio
from dataclasses import dataclass
from urllib.parse import urlsplit

from engine import DEMO, Config, credential

from freefall import first_model
from freefall.cli import _key_vendor
from freefall.config import _is_loopback
from freefall.server.dispatch import VENDOR_NAMES

DEMO_NOTE = "This is the Demo model. It shows a plan and where it would act, but never clicks or types."


def has_key(vendor):
    """A key for this vendor reaches the brain: saved in Credential Manager or set in the environment."""
    try:
        return bool(credential(vendor)) or Config().api_key(vendor) is not None
    except Exception:
        return False


def chatgpt_signed_in():
    """The Microsoft Store Codex package is signed in with ChatGPT. Never a CLI found on PATH."""
    from freefall.providers import chatgpt
    from freefall.providers._store import store_codex

    try:
        codex = store_codex()
        return bool(codex) and chatgpt.login_status(codex) == "chatgpt"
    except Exception:
        return False


def chatgpt_models():
    """Ask the same Store installation used by the planner. Discovery never starts a turn."""
    from freefall.providers import chatgpt

    try:
        provider = chatgpt.create("default", Config(codex_bin="windows-store"))
        return asyncio.run(provider.list_models())
    except Exception:
        return {}


def ollama_models():
    """The models Ollama on this PC has pulled, or [] when it runs elsewhere, is stopped or is slow to answer."""
    import httpx

    try:
        base = Config().base_url("ollama")
        if not _is_loopback(urlsplit(base).hostname):
            return []
        with httpx.Client(trust_env=False, timeout=1) as client:
            rows = client.get(base + "/models").json()["data"]
        return [row["id"] for row in rows if isinstance(row.get("id"), str)]
    except Exception:
        return []


def first(chatgpt, ollama):
    """The planner a fresh install starts on, given the answers of the two slow checks."""
    return first_model.pick(has_key, lambda: chatgpt, lambda: ollama)


def may_improve(spec):
    """The slow checks could still find a better first planner: anything below the ChatGPT plan."""
    vendor = spec.partition(":")[0]
    return vendor != "chatgpt" and vendor not in first_model.measured_safe_order()


@dataclass(frozen=True)
class Offer:
    """What the panel offers when the selected planner cannot work. With no spec, Settings opens on Models."""

    note: str
    title: str
    spec: str | None


def offer(spec, chatgpt):
    """None when the planner can work. Else the ChatGPT plan, then a planner whose key is saved, then Settings."""
    vendor = _key_vendor(spec)
    if spec != DEMO and (vendor is None or has_key(vendor)):
        return None
    why = DEMO_NOTE if spec == DEMO else f"{VENDOR_NAMES.get(vendor, vendor)} needs a key before it can work."
    if chatgpt:
        return Offer(
            why + " You are signed in to ChatGPT in Codex, so Kitewake can use that plan with no API key.",
            "Use my ChatGPT plan",
            first_model.CHATGPT_SPEC,
        )
    if (ready := first(False, [])) != DEMO:
        name = VENDOR_NAMES[ready.partition(":")[0]]
        return Offer(why + f" Your {name} key is already saved.", f"Use {name}", ready)
    advice = "" if spec == DEMO else " Paste it in Settings > Models, or pick another model."
    return Offer(why + advice, "Pick a real model", None)
