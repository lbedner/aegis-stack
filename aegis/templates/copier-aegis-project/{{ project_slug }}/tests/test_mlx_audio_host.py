"""scripts/mlx_audio_host.py: mlx-audio's server, taking a reference clip
inline (the script says why), kept as a file named by its content."""

import base64
import json
from pathlib import Path

from scripts import mlx_audio_host


def test_an_inline_clip_becomes_a_file_the_server_reads(tmp_path: Path) -> None:
    clip = b"RIFF-lily"
    body = json.dumps(
        {
            "input": "Hello",
            "ref_audio": mlx_audio_host.INLINE + base64.b64encode(clip).decode(),
        }
    ).encode()

    once = json.loads(mlx_audio_host.localized(body, tmp_path))
    again = json.loads(mlx_audio_host.localized(body, tmp_path))

    assert Path(once["ref_audio"]).read_bytes() == clip
    assert once == again and once["input"] == "Hello"


def test_a_request_without_one_passes_as_it_came(tmp_path: Path) -> None:
    body = b'{"input": "Hello", "voice": "serena"}'

    assert mlx_audio_host.localized(body, tmp_path) == body


def test_the_models_on_disk_are_listed_with_their_size() -> None:
    from types import SimpleNamespace

    scanned = SimpleNamespace(
        repos=[
            SimpleNamespace(
                repo_id="mlx-community/qwen", repo_type="model", size_on_disk=7
            ),
            SimpleNamespace(repo_id="some/data", repo_type="dataset", size_on_disk=9),
        ]
    )

    assert mlx_audio_host.cached(lambda: scanned) == {
        "object": "list",
        "data": [{"id": "mlx-community/qwen", "size": 7}],
    }
