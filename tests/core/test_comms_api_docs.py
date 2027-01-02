"""The comms API page's Send Email example must be a body the API accepts."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / "docs" / "services" / "comms" / "api.md"
MODELS = (
    ROOT
    / "aegis"
    / "templates"
    / "copier-aegis-project"
    / "{{ project_slug }}"
    / "app"
    / "services"
    / "comms"
    / "models.py"
)


def _load_models():
    # email-validator is only installed in generated apps, so validate the
    # address fields as plain strings; the shapes (lists, strings) are what matter.
    source = (
        MODELS.read_text()
        .replace("EmailStr", "str")
        .replace(
            "from pydantic import BaseModel, str, Field",
            "from pydantic import BaseModel, Field",
        )
    )
    namespace: dict = {"__name__": "comms_models_under_test"}
    exec(compile(source, str(MODELS), "exec"), namespace)  # noqa: S102
    return type("Models", (), namespace)


def _send_email_example() -> dict:
    section = PAGE.read_text().split("### Send Email", 1)[1]
    block = re.search(r"\*\*Request Body\*\*\s+```json\n(.*?)\n```", section, re.S)
    assert block, "Send Email request body example not found"
    return json.loads(block.group(1))


def test_send_email_example_is_accepted_by_request_model() -> None:
    models = _load_models()
    models.SendEmailRequest.model_validate(_send_email_example())


def test_validation_failures_are_not_documented_as_400() -> None:
    # Pydantic validation errors are answered with 422 by FastAPI.
    assert "| 400 | Invalid request" not in PAGE.read_text()
