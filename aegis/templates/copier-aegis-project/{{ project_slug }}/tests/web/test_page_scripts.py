"""Every script a page loads (static/js, the templates), read as text: what
they may not do together."""

import re

from tests.web.node import APP_JS

# A declaration at a script's top level (``function mount``, ``const KEY``).
TOP_LEVEL = re.compile(
    r"^(?:async\s+)?(?:function\*?|const|let|var|class)\s+(\w+)", re.M
)


def test_the_page_scripts_declare_no_name_twice() -> None:
    """Classic scripts share one global scope: a second ``function mount``
    replaces the first, and its script's listeners call the other's."""
    seen: dict[str, str] = {}
    clashes = []
    for path in sorted(APP_JS.parent.glob("*.js")):
        if path.name == "mic-worklet.js":  # an audio worklet's own scope
            continue
        for name in TOP_LEVEL.findall(path.read_text()):
            if name in seen and seen[name] != path.name:
                clashes.append((name, seen[name], path.name))
            seen.setdefault(name, path.name)
    assert clashes == []


# A script fetched from another origin: a tag's ``src``, or a URL a page
# script loads itself (``createElement('script')``, ``import()``).
REMOTE_TAG = re.compile(r"<script\b[^>]*\bsrc=\"https?://[^>]*>")


TURNSTILE_JS = "https://challenges.cloudflare.com/turnstile/v0/api.js"


REMOTE_URL = re.compile(r"['\"`]https?://[^'\"`]+['\"`]")


def test_no_third_party_script_runs_unverified() -> None:
    """A changed CDN file would run on Overseer's origin, where requests
    carry the admin's cookie: each pins its version and the hash the
    browser checks (``integrity``), or ships with the app."""
    templates = APP_JS.parents[2] / "templates"
    unverified = [
        f"{path.name}: {tag}"
        for path in templates.rglob("*.html")
        for tag in REMOTE_TAG.findall(path.read_text())
        if "integrity=" not in tag or "crossorigin=" not in tag
    ]
    for path in APP_JS.parent.glob("*.js"):
        # Cloudflare serves Turnstile unversioned and refuses a hash; it
        # loads only on the sign-in page, never Overseer's.
        source = path.read_text().replace(f"'{TURNSTILE_JS}'", "")
        if REMOTE_URL.search(source) and ".integrity = " not in source:
            unverified.append(f"{path.name}: loads a remote script unhashed")
    assert unverified == []
