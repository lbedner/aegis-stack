"""A llama.cpp ``llama-server`` for tests (``app.components.inference``),
by path, as a real one answers (trimmed to what is read): one model, which
is both installed and loaded, as a single-model server serves it. Its
``/v1/models`` also carries the Ollama-shaped ``models`` list a real one
does, every field empty, which the engine must not read.
"""

from typing import Any
from urllib.parse import urlencode

MODEL = "qwen2.5:7b"  # what ``--alias`` names it; the GGUF's path otherwise

ROUTES: dict[str, Any] = {
    "/health": {"status": "ok"},
    "/props": {
        "modalities": {"vision": False, "audio": False},
        "chat_template_caps": {"supports_tool_calls": True, "supports_tools": True},
        "build_info": "b6700-cd959bae9",
    },
    "/v1/models": {
        "models": [
            {
                "name": MODEL,
                "model": MODEL,
                "modified_at": "",
                "size": "",
                "digest": "",
                "capabilities": ["completion"],
                "details": {"format": "gguf", "family": "", "parameter_size": ""},
            }
        ],
        "object": "list",
        "data": [
            {
                "id": MODEL,
                "aliases": [MODEL],
                "object": "model",
                "created": 1759233600,
                "owned_by": "llamacpp",
                "meta": {
                    "n_vocab": 152064,
                    "n_ctx": 32768,
                    "n_ctx_train": 131072,
                    "n_embd": 3584,
                    "n_params": 7615616512,
                    "size": 4683073952,
                    "ftype": "Q4_K - Medium",
                },
            }
        ],
    },
}

# A router (``llama-server --models-dir``), as b12110 answers: ``/props``
# says so, and ``/v1/models`` lists every model it can serve, each with its
# status and where it found it; ``/models/load`` and ``/models/unload`` move
# one. It knows a model's trained context, not its size or what it can do.
OTHER = "llama3.1:8b"
ROUTER: dict[str, Any] = {
    "/props": {
        "role": "router",
        "model_path": "none",
        "build_info": "b12110-cd959bae9",
    },
    "/v1/models": {
        "object": "list",
        "data": [
            {
                "id": name,
                "aliases": [],
                "object": "model",
                "owned_by": "llamacpp",
                "status": {"value": state, "args": []},
                "source": source,
                "can_remove": source == "cache",
                "context_length": 131072,
            }
            for name, state, source in (
                (MODEL, "loaded", "models_dir"),
                (OTHER, "unloaded", "cache"),
            )
        ],
    },
    "/models/load": {"success": True},
    "/models/unload": {"success": True},
    # A loaded model's own props, asked by name and never loading it
    # (``autoload=false``: one freed since the listing answers 400).
    f"/props?{urlencode({'model': MODEL, 'autoload': 'false'})}": ROUTES["/props"],
}

# Its ``/metrics`` (``--metrics``), whole, after one request.
METRICS = """\
# HELP llamacpp:prompt_tokens_total Number of prompt tokens processed, excluding cached tokens
# TYPE llamacpp:prompt_tokens_total counter
llamacpp:prompt_tokens_total 4
# HELP llamacpp:prompt_tokens_cached_total Number of prompt tokens reused from the cache
# TYPE llamacpp:prompt_tokens_cached_total counter
llamacpp:prompt_tokens_cached_total 0
# HELP llamacpp:prompt_seconds_total Total time spent processing prompts
# TYPE llamacpp:prompt_seconds_total counter
llamacpp:prompt_seconds_total 0.069571
# HELP llamacpp:tokens_predicted_total Number of generation tokens processed
# TYPE llamacpp:tokens_predicted_total counter
llamacpp:tokens_predicted_total 0
# HELP llamacpp:tokens_predicted_seconds_total Total time spent generating tokens
# TYPE llamacpp:tokens_predicted_seconds_total counter
llamacpp:tokens_predicted_seconds_total 0
# HELP llamacpp:n_decode_total Total number of llama_decode() calls, excluding speculative decoding and multimodal decoding
# TYPE llamacpp:n_decode_total counter
llamacpp:n_decode_total 1
# HELP llamacpp:n_tokens_max Largest observed sequence length (prompt + generation)
# TYPE llamacpp:n_tokens_max counter
llamacpp:n_tokens_max 4
# HELP llamacpp:spec_decode_num_draft_tokens_total Speculative: Total draft tokens generated
# TYPE llamacpp:spec_decode_num_draft_tokens_total counter
llamacpp:spec_decode_num_draft_tokens_total 0
# HELP llamacpp:spec_decode_num_accepted_tokens_total Speculative: Total draft tokens accepted by the target model
# TYPE llamacpp:spec_decode_num_accepted_tokens_total counter
llamacpp:spec_decode_num_accepted_tokens_total 0
# HELP llamacpp:spec_decode_num_drafts_total Speculative: Total speculative decoding verification steps
# TYPE llamacpp:spec_decode_num_drafts_total counter
llamacpp:spec_decode_num_drafts_total 0
# HELP llamacpp:prompt_tokens_seconds Average prompt throughput in tokens/s
# TYPE llamacpp:prompt_tokens_seconds gauge
llamacpp:prompt_tokens_seconds 57.4952
# HELP llamacpp:predicted_tokens_seconds Average generation throughput in tokens/s
# TYPE llamacpp:predicted_tokens_seconds gauge
llamacpp:predicted_tokens_seconds 0
# HELP llamacpp:requests_processing Number of requests processing
# TYPE llamacpp:requests_processing gauge
llamacpp:requests_processing 0
# HELP llamacpp:requests_deferred Number of requests deferred
# TYPE llamacpp:requests_deferred gauge
llamacpp:requests_deferred 0
# HELP llamacpp:n_busy_slots_per_decode Average number of busy slots per llama_decode() call
# TYPE llamacpp:n_busy_slots_per_decode gauge
llamacpp:n_busy_slots_per_decode 1
"""
ROUTES["/metrics"] = ROUTER["/metrics"] = METRICS
