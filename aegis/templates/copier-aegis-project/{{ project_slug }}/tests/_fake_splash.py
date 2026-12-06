"""A Splash server for tests (``app.components.inference``), by path, as
1.7.7 answers, trimmed to what is read: the one model it was started with,
which is both installed and loaded, and the further name it was given
(``--served-model-name``), which is the same model (``root``) and not a
second one. No path says which Splash it is.
"""

from typing import Any

MODEL = "mlx-community/Qwen4-35B-A3B-4bit"
ALIAS = "qwen4:35b-a3b"

_FACTS: dict[str, Any] = {
    "context_length": 1048576,
    "vision": True,
    "reasoning": {"thinks": True},
}

ROUTES: dict[str, Any] = {
    "/v1/models": {
        "data": [{"id": MODEL, **_FACTS}, {"id": ALIAS, **_FACTS, "root": MODEL}]
    },
    "/status": {
        "ready": True,
        "weights": {"released": False},
        "maximum_context_tokens": 1048576,
        "memory_plan": {"model": {"memory": {"target_weights_bytes": 19766936576}}},
        "memory_actual": {"current_bytes": 25834553344},
    },
}
