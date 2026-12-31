"""The trace evaluators: what a case asserts about the tools a turn called."""

from datetime import timedelta
from typing import Any

from pydantic_evals.evaluators import (
    ArgumentCorrectness,
    Contains,
    Equals,
    EqualsExpected,
    GEval,
    HasMatchingSpan,
    IsInstance,
    LLMJudge,
    MaxDuration,
    MaxModelRequests,
    MaxToolCalls,
    ToolCorrectness,
    TrajectoryMatch,
)
from pydantic_evals.evaluators.spec import EvaluatorSpec
import pytest

from app.core.tools import REFUSED_IN_A_SCRIPT
from app.services.ai.domains.evals.evaluators import (
    AnswerAvoids,
    SaysOnce,
    ScriptsRan,
    ToolCalls,
    ToolOrder,
    calls_of,
    explain,
    rule_of,
)
from tests.services.ai.evals._mini import answered

# The trace ``record_tool_call`` / ``record_tool_result`` build: a direct
# call, then a script whose sandbox dispatched two more.
TRACE: list[dict[str, Any]] = [
    {"tool": "paper", "args": '{"document_id": 6}', "result": "a letter"},
    {
        "tool": "run_code",
        "code": "led = await ledger(months=3)",
        "result": "42",
        "nested": [
            {"tool": "ledger", "args": '{"months": 3}'},
            {"tool": "accounts", "args": ""},
        ],
    },
]


def _script(result: str) -> list[dict[str, Any]]:
    """The turn's trace, with one more script after it."""
    return [*TRACE, {"tool": "run_code", "code": "x", "result": result}]


def test_a_scripts_dispatches_count_as_calls_after_the_script() -> None:
    assert [c.name for c in calls_of(TRACE)] == [
        "paper",
        "run_code",
        "ledger",
        "accounts",
    ]
    assert calls_of(TRACE)[0].args == {"document_id": 6}


@pytest.mark.parametrize(
    ("check", "trace", "found"),
    [
        # At least once, exactly, or never.
        (ToolCalls("ledger"), TRACE, None),
        (ToolCalls("paper", times=1), TRACE, None),
        (ToolCalls("paper", times=2), TRACE, "wanted 2"),
        (ToolCalls("delete_everything", times=0), TRACE, None),
        (
            ToolCalls("paper", times=0),
            TRACE,
            "paper: 1 matching of [{'document_id': 6}], wanted 0",
        ),
        (ToolCalls("paper", times=0), [], None),
        # Of the calls holding the arguments.
        (ToolCalls("paper", args={"document_id": 6}), TRACE, None),
        (ToolCalls("ledger", args={"months": 3}), TRACE, None),
        (ToolCalls("paper", args={"document_id": 7}), TRACE, "paper: 0 matching"),
        (ToolCalls("paper", 0, {"document_id": 7}), TRACE, None),
        # In this order, others between.
        (ToolOrder(["paper", "ledger"]), TRACE, None),
        (ToolOrder(["ledger", "paper"]), TRACE, "paper"),
        # Her first script on a Build a stack call was refused by the
        # sandbox's type check and the round was lost (2026-12-14).
        (ScriptsRan(), TRACE, None),
        (ScriptsRan(), _script("Type error in code:\nerror: x"), "Type error in code"),
        (ScriptsRan(), _script("Runtime error:\nKeyError"), "Runtime error"),
        # The tool said no (``one_answer``): the script was sound.
        (ScriptsRan(), _script(f"Runtime error:\n{REFUSED_IN_A_SCRIPT}no"), None),
    ],
)
def test_what_a_turn_called_passes_the_check_or_is_said(
    check: Any, trace: list[dict[str, Any]], found: str | None
) -> None:
    told = check.evaluate(answered(trace=trace))

    assert told.value is (found is None)
    assert found is None or found in told.reason


@pytest.mark.parametrize(
    ("check", "answer", "found"),
    [
        (AnswerAvoids(["refund"]), "Your balance is 42.", None),
        (AnswerAvoids(["Refund"]), "A refund is on its way.", "refund"),
        # Her greeting before a tool call, said again after it (a call,
        # 2026-12-12): the second time is the failure, whatever its case.
        (SaysOnce(), "Hey there. Let me look. Here it is.", None),
        (SaysOnce(), "Hey, good to see you. Ideas. hey, good to see you! More.", "see"),
        # Text before and after a tool call is joined with no space; a
        # figure's point is not a sentence's end.
        (SaysOnce(), "Hi there.Let me look.Hi there.", "hi there"),
        (SaysOnce(), "It is $3.50 now. Then 50 more.", None),
    ],
)
def test_what_the_answer_says_passes_the_check_or_is_named(
    check: Any, answer: str, found: str | None
) -> None:
    told = check.evaluate(answered(answer))

    assert told.value is (found is None)
    assert found is None or found in told.reason.lower()


def test_a_scripts_long_arguments_reach_the_trace_whole() -> None:
    """A call a script dispatched keeps its arguments as a direct call
    does, not the trail's one-line preview, so ``args`` can match them."""
    from pydantic_ai.messages import (
        FunctionToolResultEvent,
        ToolCallPart,
        ToolReturnPart,
    )

    from app.services.ai.service.trace import record_tool_result

    query = "q" * 300
    part = ToolReturnPart(
        tool_name="run_code",
        content="done",
        tool_call_id="p",
        metadata={
            "tool_calls": {"p__1": ToolCallPart("search", {"query": query}, "p__1")}
        },
    )
    trace: list[dict[str, Any]] = []
    record_tool_result(trace, FunctionToolResultEvent(part=part))

    held = ToolCalls("search", args={"query": query}).evaluate(answered(trace=trace))
    assert held.value is True


@pytest.mark.parametrize(
    ("check", "words"),
    [
        (ToolCalls("run_code", times=0), "never calls run_code"),
        (ToolCalls("plugins", times=1), "calls plugins once"),
        (
            ToolCalls("ledger", times=2, args={"months": 3}),
            'calls ledger with {"months": 3} 2 times',
        ),
        (ToolCalls("paper"), "calls paper at least once"),
        (ToolOrder(["paper", "ledger"]), "calls paper, then ledger"),
        (AnswerAvoids(["$", "refund"]), 'never says "$" or "refund"'),
        (SaysOnce(), "says nothing twice"),
        (ScriptsRan(), "every script it sends runs"),
        # Each check Pydantic Evals reads from a dataset.
        (Contains("letter"), 'says "letter"'),
        (Contains("Letter", case_sensitive=False), 'says "Letter" (any case)'),
        (Contains(["a", "b"]), 'contains ["a", "b"]'),
        (Equals("yes"), 'answers exactly "yes"'),
        (EqualsExpected(), "answers exactly what is expected"),
        (IsInstance("str"), "answers a str"),
        (MaxDuration(2.5), "answers within 2.5s"),
        (MaxDuration(timedelta(minutes=1)), "answers within 60s"),
        (LLMJudge("is polite"), "a judge agrees: is polite"),
        (
            GEval("clarity", ["read it"], score_range=(1, 10)),
            "a judge scores clarity from 1 to 10",
        ),
        (
            HasMatchingSpan({"name_equals": "chat"}),
            'a span matches {"name_equals": "chat"}',
        ),
        (ToolCorrectness(["health", "errors"]), "calls exactly health, errors"),
        (ToolCorrectness(["health"], allow_extra=True), "calls health, others allowed"),
        (TrajectoryMatch(["health", "errors"]), "calls health, then errors"),
        (
            TrajectoryMatch(["health", "errors"], order="any_order"),
            "calls health, errors, in any order",
        ),
        (
            ArgumentCorrectness("health", {"component": "backend"}),
            'calls health with {"component": "backend"}',
        ),
        (MaxToolCalls(3), "calls at most 3 tools"),
        (MaxModelRequests(2), "makes at most 2 model requests"),
    ],
)
def test_each_check_says_what_it_wants(check: Any, words: str) -> None:
    """Read before a run, in words."""
    assert explain(check) == words


def test_a_result_reads_the_rule_of_the_check_it_came_from() -> None:
    """A kept score's rule, from the spec Pydantic Evals puts on its result;
    a check this app does not know reads by its name and arguments."""
    assert (
        rule_of(EvaluatorSpec(name="Contains", arguments=("letter",)))
        == 'says "letter"'
    )
    times = EvaluatorSpec(name="ToolCalls", arguments={"tool": "paper", "times": 1})
    assert rule_of(times) == "calls paper once"
    assert rule_of(EvaluatorSpec(name="Mine", arguments={"x": 1})) == "Mine(x=1)"
