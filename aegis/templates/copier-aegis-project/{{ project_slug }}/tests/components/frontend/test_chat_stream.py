"""Pure logic of the chat panel's streaming layer."""

import json
from typing import Any

import pytest

from app.components.frontend.controls.chat.stream import (
    StreamAccumulator,
    balance_fences,
    footer_line,
    image_media_type,
    narration_note,
    strip_attachment_marker,
    tool_label,
    trace_failed,
    trace_label,
    trace_output,
)


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("Here:\n```python\nx = 1", "Here:\n```python\nx = 1\n```"),
        ("Done:\n```\nx\n```\nAll set.", "Done:\n```\nx\n```\nAll set."),
        ("no code here", "no code here"),
    ],
    ids=["open", "closed", "none"],
)
def test_an_open_code_fence_is_closed(text: str, shown: str) -> None:
    assert balance_fences(text) == shown


class TestStreamAccumulator:
    def test_chunks_accumulate_in_order(self) -> None:
        acc = StreamAccumulator()
        acc.add_chunk({"content": "Hello ", "conversation_id": "c1"})
        acc.add_chunk({"content": "world"})

        assert acc.text == "Hello world"
        assert acc.conversation_id == "c1"

    def test_snapshot_is_fence_balanced_with_cursor(self) -> None:
        acc = StreamAccumulator()
        acc.add_chunk({"content": "```python\nx = 1"})

        snapshot = acc.snapshot()

        assert snapshot == "```python\nx = 1▌\n```"

    def test_final_event_carries_footer_metadata(self) -> None:
        acc = StreamAccumulator()
        acc.add_chunk({"content": "answer"})
        acc.add_final(
            {
                "content": "answer",
                "conversation_id": "c2",
                "model": "qwen3.8:27b-mlx",
                "cost": 0.0,
                "gen_tps": 28.5,
            }
        )

        assert acc.final_text() == "answer"
        assert acc.conversation_id == "c2"
        # Kept raw; footer_line decides that $0.0000 is noise.
        assert acc.final_meta == {
            "model": "qwen3.8:27b-mlx",
            "cost": 0.0,
            "gen_tps": 28.5,
        }

    def test_non_delta_final_fills_empty_stream(self) -> None:
        acc = StreamAccumulator()
        acc.add_final({"content": "whole answer", "conversation_id": "c3"})

        assert acc.final_text() == "whole answer"

    def test_reset_drops_pre_tool_narration(self) -> None:
        """Commentary streamed before a tool call is not the answer."""
        acc = StreamAccumulator()
        acc.add_chunk({"content": "Let me check. ", "conversation_id": "c1"})
        acc.reset_text()
        acc.add_chunk({"content": "The answer is 4."})

        assert acc.text == "The answer is 4."
        assert acc.conversation_id == "c1"  # ids survive the reset

    def test_the_final_events_tool_trace_is_kept(self) -> None:
        acc = StreamAccumulator()
        trace = [{"tool": "run_code", "code": "x"}]
        acc.add_final({"content": "done", "tool_trace": trace})
        assert acc.tool_trace == trace


@pytest.mark.parametrize(
    ("name", "args", "label"),
    [
        (
            "ledger",
            '{"months": 3, "detail": "monthly"}',
            "ledger(months=3, detail=monthly)",
        ),
        ("accounts", "", "accounts()"),
        ("quote", "not-json", "quote(not-json)"),
        ("", "", "working..."),
        # A script's line says what it was FOR.
        ("run_code", '{"code": "subs = [1]"}', "run_code: subs = [1]"),
    ],
)
def test_a_call_is_named_with_its_arguments(name: str, args: str, label: str) -> None:
    assert tool_label(name, args) == label


@pytest.mark.parametrize(
    ("entry", "label"),
    [
        (
            {"tool": "run_code", "code": "# setup\ntx = await ledger()\nx"},
            "run_code: setup",
        ),
        ({"tool": "ledger", "args": '{"months": 3}'}, "ledger(months=3)"),
    ],
)
def test_a_stored_call_reads_as_the_live_one_did(
    entry: dict[str, Any], label: str
) -> None:
    assert trace_label(entry) == label


@pytest.mark.parametrize(
    ("result", "shown"),
    [
        (
            json.dumps({"return_value": {"output": "23 visits\n$263"}}),
            "23 visits\n$263",
        ),
        # No ``return_value`` around it: still the text, not the envelope.
        (json.dumps({"output": "dict_keys(['total'])"}), "dict_keys(['total'])"),
        ("plain text", "plain text"),
        (None, ""),
    ],
)
def test_a_result_is_shown_as_what_it_printed(result: str | None, shown: str) -> None:
    assert trace_output({"result": result}) == shown


def test_a_printed_list_of_dicts_is_wrapped_to_read() -> None:
    """The expanded run reads like data, not a log dump."""
    printed = (
        "4876\n"
        "[{'date': '2026-08-20', 'payee': \"McDonald's\","
        " 'amount_cents': -615,"
        " 'category': 'Food & Dining:Eating Out / Delivery',"
        " 'account': 'TOTAL CHECKING (CHASE)', 'pending': False}]"
    )

    shown = trace_output({"result": json.dumps({"return_value": {"output": printed}})})

    first, *rest = shown.splitlines()
    assert first == "4876"
    assert len(rest) == 6  # a line a field
    assert rest[0] == "[{'date': '2026-08-20',"
    assert rest[-1].strip() == "'pending': False}]"


@pytest.mark.parametrize(
    ("entry", "failed"),
    [
        ({"result": "Type error in code:\nerror[x]"}, True),
        ({"result": "...\nFix the errors and try again."}, True),
        ({"result": '{"return_value": 4}'}, False),
        ({}, False),
    ],
)
def test_a_sandbox_failure_is_told_from_a_result(
    entry: dict[str, Any], failed: bool
) -> None:
    assert trace_failed(entry) is failed


@pytest.mark.parametrize(
    ("narration", "note"),
    [
        ("Let me\ncheck the data. ", "Let me check the data."),
        ("   ", ""),
        ("x" * 150, "x" * 97 + "..."),
    ],
)
def test_narration_folds_into_one_clipped_line(narration: str, note: str) -> None:
    assert narration_note(narration) == note


@pytest.mark.parametrize(
    ("filename", "mime"),
    [
        ("Order.PNG", "image/png"),
        ("a.jpg", "image/jpeg"),
        ("b.jpeg", "image/jpeg"),
        ("c.webp", "image/webp"),
        ("d.gif", "image/gif"),
        ("statement.pdf", None),
        ("noextension", None),
        ("archive.png.zip", None),
    ],
)
def test_only_an_image_can_be_attached(filename: str, mime: str | None) -> None:
    assert image_media_type(filename) == mime


@pytest.mark.parametrize(
    ("stored", "said"),
    [
        ("split this\n\n[attached 2 images: a.png, b.jpg]", "split this"),
        ("hi\n\n[attached 1 image: x.png]", "hi"),
        ("no marker here", "no marker here"),
        ("[attached 1 image: x.png] mid-text", "[attached 1 image: x.png] mid-text"),
    ],
)
def test_a_replayed_message_drops_its_attachment_marker(stored: str, said: str) -> None:
    assert strip_attachment_marker(stored) == said


@pytest.mark.parametrize(
    ("meta", "footer"),
    [
        (
            {"model": "gpt-4", "gen_tps": 12.0, "cost": 0.0123},
            "gpt-4  ·  12.0 tps  ·  $0.0123",
        ),
        ({"model": "gpt-4", "response_time_ms": 15871.3}, "gpt-4  ·  15.9s"),
        ({"model": "gpt-4", "cost": 0.0}, "gpt-4"),
        ({}, ""),
    ],
)
def test_the_footer_is_one_line_of_what_is_known(
    meta: dict[str, Any], footer: str
) -> None:
    assert footer_line(meta) == footer
