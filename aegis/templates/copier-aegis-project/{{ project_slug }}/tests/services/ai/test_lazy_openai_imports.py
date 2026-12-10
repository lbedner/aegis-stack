"""The LLM domain loads openai on first use, not on import (#1208).

``openai`` is the heaviest tenant a process can pull in (500+ modules at
import), and every webserver imports the LLM domain whether or not it ever
calls a model. The domain's modules must import without loading it, so the
cost lands on the first real call - measured in a fresh interpreter, as
``test_lazy_groups`` does for the CLI's command groups.
"""

import subprocess
import sys

# Imports the modules that build models (GPT-Live's only where voice ships) in
# a fresh interpreter, and reports whether that dragged openai in
# (pydantic-ai's openai model, provider and profile all import it).
PROBE = """
import sys
import app.services.ai.domains.llm.agents  # noqa: F401
import app.services.ai.domains.llm.model_factory  # noqa: F401
import app.services.ai.domains.llm.providers  # noqa: F401
try:
    import app.services.ai.domains.voice.gpt_live  # noqa: F401
except ModuleNotFoundError as missing:
    if not (missing.name or "").startswith("app.services.ai.domains.voice"):
        raise
print("openai" in sys.modules)
"""


def test_importing_the_llm_domain_does_not_load_openai() -> None:
    """A fresh interpreter importing the domain has not loaded openai."""
    done = subprocess.run(
        [sys.executable, "-c", PROBE], capture_output=True, text=True, check=True
    )
    assert done.stdout.strip().splitlines()[-1] == "False"
