"""Is there a newer Kitewake? The rules are a port of app/Sources/FreefallCore/UpdateCheck.swift.

Nothing here runs on its own. The app asks only after the user clicked "Check for updates…" or turned the
daily check on, and the daily check asks at most once a day. One GET to the public GitHub releases API with
two headers of our own: no key, no cookie, no body, nothing about this PC or its user.

Kitewake only tells. A newer release opens its page in the browser, and the user runs the MSI: this preview
is unsigned, so nothing is downloaded or installed here (desktop/PARITY.md, "Download, install and roll back
an update").
"""

import re
from dataclasses import dataclass

import httpx

REPO = "Aafimalek/kitewake"
RELEASES = f"https://api.github.com/repos/{REPO}/releases?per_page=20"
USER_AGENT = "Kitewake-update-check"
TIMEOUT = 10.0
DAY = 24 * 3600

# The desktop app's own releases (.github/workflows/desktop.yml). A v* tag is the brain's release
# (.github/workflows/release.yml) and never names a Kitewake build.
PART = r"(0|[1-9]\d{0,5})"
SEMVER = re.compile(rf"{PART}\.{PART}\.{PART}")
TAG = re.compile(r"desktop-v" + SEMVER.pattern)

UNREACHABLE = "Could not reach GitHub. Check your connection and try again."


class Refused(Exception):
    """Why the check stopped, in plain words for the user."""


@dataclass(frozen=True)
class Newer:
    """A published release of Kitewake newer than the one running."""

    version: str
    tag: str

    @property
    def page(self):
        # Built from the tag we matched, never from a URL in GitHub's answer.
        return f"https://github.com/{REPO}/releases/tag/{self.tag}"


@dataclass(frozen=True)
class Answer:
    """What one check found: a newer release, or the words to show instead."""

    newer: Newer | None = None
    problem: str = ""


def version(text):
    """(major, minor, patch) for MAJOR.MINOR.PATCH, or None. No "v", no suffix, no leading zeros."""
    found = SEMVER.fullmatch((text or "").strip())
    return tuple(int(part) for part in found.groups()) if found else None


def tag_version(tag):
    """(major, minor, patch) for a desktop-vX.Y.Z tag, or None for every other tag."""
    found = TAG.fullmatch(tag or "")
    return tuple(int(part) for part in found.groups()) if found else None


def newer(candidate, current):
    """True only for a strictly newer, well-formed version: never a downgrade or the same one."""
    one, two = version(candidate), version(current)
    return bool(one and two and one > two)


def pick(payload, current):
    """The newest published release strictly newer than `current`, or None.

    Drafts and prereleases are skipped. GitHub answers an error with an object, not a list ("API rate limit
    exceeded"); reading that as an empty list would say "up to date" to someone who was never told.
    """
    if not isinstance(payload, list):
        message = payload.get("message") if isinstance(payload, dict) else None
        raise Refused(f"GitHub answered “{message}”." if message else "GitHub's answer was not a list of releases.")
    best, highest = None, current
    for release in payload:
        if not isinstance(release, dict) or release.get("draft") is not False or release.get("prerelease") is not False:
            continue
        found = tag_version(release.get("tag_name") if isinstance(release.get("tag_name"), str) else "")
        if found is None or found <= highest:
            continue
        best, highest = release, found
    return best


def releases(timeout=TIMEOUT):
    """The releases GitHub lists for this repository. One GET, no redirects, no credentials."""
    try:
        with httpx.Client(timeout=timeout, follow_redirects=False) as client:
            answer = client.get(RELEASES, headers={"Accept": "application/vnd.github+json", "User-Agent": USER_AGENT})
    except Exception:
        raise Refused(UNREACHABLE) from None
    if answer.status_code in (403, 429):
        raise Refused("GitHub is limiting requests right now. Try again in an hour.")
    if answer.status_code != 200:
        raise Refused(f"GitHub answered {answer.status_code}. Try again later.")
    try:
        return answer.json()
    except ValueError:
        raise Refused("GitHub's answer was not readable. Try again later.") from None


def check(current):
    """The newer release for `current`, or None when this build is the newest. Raises Refused."""
    running = version(current)
    if running is None:
        raise Refused(f"{current} is not a version like 1.2.3.")
    release = pick(releases(), running)
    if release is None:
        return None
    tag = release["tag_name"]
    return Newer(tag.removeprefix("desktop-v"), tag)


def look(current):
    """One check, off the GUI thread. Never raises: widgets.Background would lose the failure."""
    try:
        return Answer(check(current))
    except Refused as exc:
        return Answer(problem=str(exc))
    except Exception:
        return Answer(problem=UNREACHABLE)


def due(opt_in, last, now):
    """Whether the daily check may ask now. Off (the default): never. On: at most once a day.

    A clock moved backwards counts as a day, so a check is never locked out until the clock catches up.
    """
    if not opt_in:
        return False
    return not last or now - last >= DAY or now < last
