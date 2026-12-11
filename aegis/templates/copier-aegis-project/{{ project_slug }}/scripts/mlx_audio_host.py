"""mlx-audio's speech server, taking a reference clip inline.

mlx-audio clones a voice from a clip it reads off its own disk
(``ref_audio``, a path). The app runs elsewhere (a container), so it sends
the clip's bytes instead (``data:audio/wav;base64,...``); this keeps them
as a file, named by their content, so a clip sent with every line is
written once, and hands mlx-audio its path. Everything else passes as it
came.

It also says which models it holds on disk, and their size
(``/v1/models/cached``): mlx-audio's own ``/v1/models`` lists only those
loaded, and the app cannot see this machine's Hugging Face cache.

Run by ``inference mlx-audio`` (``make mlx-audio``) with mlx-audio's own
Python: it imports nothing of the app's.
"""

import base64
from collections.abc import Callable
import hashlib
import json
from pathlib import Path
import sys
from typing import Any

INLINE = "data:audio/wav;base64,"
CLIPS = Path.home() / ".cache" / "mlx-audio-clips"
SPEECH = "/v1/audio/speech"
CACHED = "/v1/models/cached"


def localized(body: bytes, clips: Path = CLIPS) -> bytes:
    """``body`` with an inline clip swapped for its file's path; as it
    came where it carries none."""
    try:
        sent = json.loads(body)
    except ValueError:
        return body
    clip = sent.get("ref_audio") if isinstance(sent, dict) else None
    if not isinstance(clip, str) or not clip.startswith(INLINE):
        return body
    data = base64.b64decode(clip.removeprefix(INLINE))
    path = clips / f"{hashlib.sha256(data).hexdigest()}.wav"
    if not path.exists():
        clips.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return json.dumps(sent | {"ref_audio": str(path)}).encode()


class InlineClips:
    """ASGI middleware: a speech request's body read whole and localized,
    then replayed to the server with its new length."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope["path"] != SPEECH:
            await self.app(scope, receive, send)
            return
        pieces, more = [], True
        while more:
            message = await receive()
            pieces.append(message.get("body", b""))
            more = message.get("more_body", False)
        body = localized(b"".join(pieces))
        headers = [(k, v) for k, v in scope["headers"] if k != b"content-length"]
        scope = scope | {"headers": [*headers, (b"content-length", b"%d" % len(body))]}
        replayed = False

        async def replay() -> Any:
            nonlocal replayed
            if replayed:
                return await receive()  # the disconnect, when it comes
            replayed = True
            return {"type": "http.request", "body": body, "more_body": False}

        await self.app(scope, replay, send)


def cached(scan: Callable[[], Any] | None = None) -> dict[str, Any]:
    """The models in the Hugging Face cache (``scan``: its scan), each with
    its size on disk."""
    if scan is None:
        from huggingface_hub import scan_cache_dir as scan
    return {
        "object": "list",
        "data": [
            {"id": repo.repo_id, "size": repo.size_on_disk}
            for repo in scan().repos
            if repo.repo_type == "model"
        ],
    }


def main() -> None:
    from mlx_audio import server

    server.app.add_middleware(InlineClips)
    from fastapi.routing import APIRoute

    # First, ahead of mlx-audio's own routes; ``cached`` called bare, so its
    # ``scan`` is not read as a query parameter.
    server.app.router.routes.insert(
        0, APIRoute(CACHED, lambda: cached(), methods=["GET"])
    )
    sys.argv[0] = "mlx_audio.server"
    server.main()


if __name__ == "__main__":
    main()
