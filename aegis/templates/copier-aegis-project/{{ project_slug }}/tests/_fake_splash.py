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

# Its ``/metrics`` (Prometheus text) as 1.7.7 serves it, trimmed to the
# series the engine maps, a labelled state gauge's every state, and a
# histogram's buckets (left out of a reading).
METRICS = """\
# HELP splash_info Splash runtime metrics.
splash_info{runtime="native"} 1
splash_memory_pressure{state="normal"} 1
splash_memory_pressure{state="warning"} 0
splash_memory_pressure{state="critical"} 0
splash_thermal_state{state="nominal"} 1
splash_thermal_state{state="fair"} 0
splash_thermal_state{state="serious"} 0
splash_thermal_state{state="critical"} 0
splash_metal_healthy 1
splash_frontend_active 0
splash_requests_submitted_total 111
splash_requests_completed_total 101
splash_requests_cancelled_total 10
splash_requests_timed_out_total 0
splash_requests_failed_total 0
splash_scheduler_queued 0
splash_kv_allocated_bytes 457441280
splash_state_entries 16
splash_disk_limit_bytes 12059193344
splash_disk_used_bytes 1156775936
splash_disk_volume_available_bytes 57814564864
splash_disk_read_bytes_total 15137619968
splash_disk_written_last_hour_bytes 0
splash_disk_written_last_day_bytes 1467416576
splash_cache_hits_total 101
splash_cache_cold_misses_total 4
splash_cache_reused_tokens_total 3658560
splash_cache_prompt_tokens_total 3861807
splash_cache_reused_disk_tokens_total 1271936
splash_cache_token_hit_ratio 0.9473699747
splash_memory_current_bytes 23373545472
splash_memory_peak_bytes 23644864512
splash_memory_denied_reservations_total 373
splash_memory_limit_bytes 39127154688
splash_loop_max_tick_milliseconds 802.319666
splash_admission_oldest_wait_milliseconds 0
splash_ttft_p50_milliseconds 87.78720808
splash_ttft_p95_milliseconds 11143.83771
splash_itl_p50_milliseconds 9.456999898
splash_itl_p95_milliseconds 21.33212495
splash_decode_gap_p99_milliseconds 65.536
splash_decode_gap_max_milliseconds 61.29425
splash_prefill_tokens_per_second 1322.222934
# TYPE splash_decode_tokens_per_second gauge
splash_decode_tokens_per_second 131.3677408
splash_prefill_input_tokens_total 131389
splash_prefill_wall_milliseconds_total 99369.77846
splash_decode_output_tokens_total 1465
splash_decode_wall_milliseconds_total 11151.90069
splash_drafted_tokens_total 1974
splash_accepted_draft_tokens_total 779
splash_draft_acceptance_ratio 0.3946301925
splash_capacity_failures_total 0
splash_metal_failures_total 0
splash_http_request_seconds_bucket{le="0.001"} 1
splash_http_request_seconds_bucket{le="0.005"} 2
splash_http_request_seconds_bucket{le="0.01"} 2
"""
ROUTES["/metrics"] = METRICS
# What warming (a one-token completion) and releasing answer.
ROUTES["/v1/completions"] = {"choices": [{"text": " "}]}
ROUTES["/v1/memory/release"] = {"released": True}
