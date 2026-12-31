"""A live call's rules (``call-state.js``) are plain JS, tested on Node's
own runner (``tests/js``) with nothing to install; this runs them with the
suite, so ``make check`` and CI hold them too."""

from pathlib import Path
import shutil
import subprocess

import pytest

from app.components.web_frontend.rendering import templates
from tests.web.dom import select

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is not installed")
def test_the_call_rules_hold() -> None:
    files = sorted(str(path) for path in (ROOT / "tests" / "js").glob("*.test.js"))
    assert files
    result = subprocess.run(
        ["node", "--test", *files], cwd=ROOT, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_the_page_loads_the_rules_before_the_call() -> None:
    """``voice.js`` reads what the others define as it loads."""
    macro = '{% from "components/macros/layout.html" import chat_scripts %}'
    page = templates.env.from_string(macro + "{{ chat_scripts() }}").render()
    names = [Path(s.get("src").split("?")[0]).name for s in select(page, "script")]
    assert {"call-state.js", "mentions.js", "taps.js"} <= {
        *names[: names.index("voice.js")]
    }
