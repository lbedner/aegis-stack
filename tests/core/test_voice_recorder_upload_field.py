"""Voice recorder upload field matches the transcription route's parameter."""

import ast
import re

from tests.core._templates import PROJECT

RECORDER_AGENT = (
    PROJECT
    / "app/components/frontend/dashboard/modals/voice_settings/recorder_agent.py"
)
SPEECH_ROUTE = PROJECT / "app/components/backend/api/ai/speech.py.jinja"


def _recorder_transcribe_file_keys() -> set[str]:
    tree = ast.parse(RECORDER_AGENT.read_text(encoding="utf-8"))
    keys: set[str] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "post_multipart"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and node.args[0].value == "/api/v1/ai/transcribe"
        ):
            for kw in node.keywords:
                if kw.arg == "files" and isinstance(kw.value, ast.Dict):
                    for key in kw.value.keys:
                        if isinstance(key, ast.Constant) and isinstance(
                            key.value, str
                        ):
                            keys.add(key.value)
    return keys


def _speech_transcribe_upload_param() -> str:
    source = SPEECH_ROUTE.read_text(encoding="utf-8")
    match = re.search(
        r"async def transcribe_audio\((.*?)\)\s*->", source, re.DOTALL
    )
    assert match is not None, "transcribe_audio route not found in speech.py.jinja"
    param_match = re.search(
        r"(\w+)\s*:\s*UploadFile\s*=\s*File\(", match.group(1)
    )
    assert param_match is not None, "UploadFile parameter not found on transcribe_audio"
    return param_match.group(1)


def test_recorder_upload_field_matches_transcribe_route() -> None:
    expected_field = _speech_transcribe_upload_param()
    assert expected_field == "audio"
    assert _recorder_transcribe_file_keys() == {expected_field}
