"""Run a script in node, for the tests of the app's own JS (``static/js``).

One home for finding node, skipping where it is missing, and reading back
what the script printed; each test keeps only its harness.
"""

import json
from pathlib import Path
import shutil
import subprocess
from typing import Any

import pytest

# The listeners a harness's stubs keep, by event name: ``on`` adds one (an
# ``addEventListener`` stand-in), ``fire(name, event)`` runs them.
EVENTS = """
const handlers = {};
const on = (name, fn) => { (handlers[name] ||= []).push(fn); };
const fire = (name, event) => (handlers[name] || []).forEach((fn) => fn(event));
"""

# A tab's or the browser's storage (``sessionStorage``, ``localStorage``) over
# ``store``, which a harness can read or fill itself.
STORAGE = """
const storage = (store) => ({
  getItem: (k) => store[k] ?? null,
  setItem: (k, v) => { store[k] = v; },
  removeItem: (k) => { delete store[k]; },
});
"""


APP_JS = Path("app/components/web_frontend/static/js/app.js")

# The browser app.js expects, stubbed once: every listener it adds is kept
# in ``handlers`` (``fire(name, event)`` runs them), and a harness sets only
# what it watches (window.dispatchEvent, document.getElementById, htmx.ajax).
STUBS = (
    EVENTS
    + """
global.Event = class { constructor(name) { this.type = name; } };
global.CustomEvent = class extends global.Event {
  constructor(name, init) { super(name); this.detail = init && init.detail; } };
global.window = { location: { origin: 'http://app', pathname: '/', search: '', hash: '' },
                  addEventListener: on, dispatchEvent: () => {} };
global.document = { addEventListener: on, getElementById: () => null,
                    querySelector: () => null, querySelectorAll: () => [],
                    body: { addEventListener: on, dispatchEvent: () => {} } };
global.htmx = { ajax: () => {} };
global.requestAnimationFrame = () => 0;
global.cancelAnimationFrame = () => {};
"""
)


def run(script: str, **modules: Path) -> Any:
    """What ``script`` printed, read as JSON. Each ``NAME=path`` replaces
    ``NAME`` in the script with that module's path, for ``require``."""
    exe = shutil.which("node")
    if exe is None:
        pytest.skip("node not installed")
    for name, path in modules.items():
        script = script.replace(name, json.dumps(str(path.resolve())))
    done = subprocess.run([exe, "-e", script], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def run_app_js(script: str) -> Any:
    """``script`` over ``STUBS``, where ``require(APP_JS)`` loads app.js."""
    return run(STUBS + script, APP_JS=APP_JS)


def call(module: Path, expression: str) -> Any:
    """``expression`` evaluated with ``module`` required as ``c``."""
    return run(
        f"const c = require(MODULE); console.log(JSON.stringify({expression}));",
        MODULE=module,
    )
