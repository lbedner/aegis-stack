"""The trace evaluators: what a case asserts about the tools a turn called."""

from typing import Any

from pydantic_evals.evaluators import EvaluatorContext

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


def _ctx(output: str = "", trace: list[dict[str, Any]] = TRACE) -> EvaluatorContext:
    return EvaluatorContext(
        name="case",
        inputs=None,
        metadata=None,
        expected_output=None,
        output=output,
        duration=1.0,
        _span_tree=None,
        attributes={"tool_trace": trace},
        metrics={},
    )


def test_a_scripts_dispatches_count_as_calls_after_the_script() -> None:
    assert [c.name for c in calls_of(TRACE)] == [
        "paper",
        "run_code",
        "ledger",
        "accounts",
    ]
    assert calls_of(TRACE)[0].args == {"document_id": 6}


def test_tool_calls_counts_at_least_once_exactly_or_never() -> None:
    assert ToolCalls("ledger").evaluate(_ctx()).value is True
    assert ToolCalls("paper", times=1).evaluate(_ctx()).value is True
    assert ToolCalls("paper", times=2).evaluate(_ctx()).value is False
    never = ToolCalls("delete_everything", times=0).evaluate(_ctx())
    assert never.value is True
    assert ToolCalls("paper", times=0).evaluate(_ctx()).reason


def test_tool_calls_with_args_counts_the_calls_holding_them() -> None:
    assert ToolCalls("paper", args={"document_id": 6}).evaluate(_ctx()).value is True
    assert ToolCalls("ledger", args={"months": 3}).evaluate(_ctx()).value is True
    assert ToolCalls("paper", args={"document_id": 7}).evaluate(_ctx()).value is False
    assert ToolCalls("paper", 0, {"document_id": 7}).evaluate(_ctx()).value is True


def test_tool_order_is_a_subsequence() -> None:
    assert ToolOrder(["paper", "ledger"]).evaluate(_ctx()).value is True
    assert ToolOrder(["ledger", "paper"]).evaluate(_ctx()).value is False


def test_answer_avoids_names_what_it_found() -> None:
    clean = AnswerAvoids(["refund"]).evaluate(_ctx("Your balance is 42."))
    assert clean.value is True
    said = AnswerAvoids(["Refund"]).evaluate(_ctx("A refund is on its way."))
    assert said.value is False
    assert "refund" in (said.reason or "").lower()


def test_says_once_finds_a_sentence_said_twice() -> None:
    """Her greeting before a tool call, said again after it (a call,
    2026-12-12): the second time is the failure, whatever its case."""
    once = SaysOnce().evaluate(_ctx("Hey there. Let me look. Here it is."))
    assert once.value is True
    twice = SaysOnce().evaluate(
        _ctx(
            "Hey, good to hear from you. A few ideas. hey, good to hear from you! More."
        )
    )
    assert twice.value is False
    assert "good to hear from you" in (twice.reason or "").lower()


def test_says_once_reads_text_joined_across_a_tool_call() -> None:
    """A turn's text before and after a tool call is joined with no space;
    a figure's point is not a sentence's end."""
    assert SaysOnce().evaluate(_ctx("Hi there.Let me look.Hi there.")).value is False
    assert SaysOnce().evaluate(_ctx("It is $3.50 now. Then 50 more.")).value is True


def test_scripts_ran_fails_on_a_script_the_sandbox_refused() -> None:
    """Her first script on a Build a stack call was refused by the
    sandbox's type check and the round was lost (2026-12-14): a script
    refused or failing in the sandbox fails the case, naming it."""
    refused = {
        "tool": "run_code",
        "code": 'm = await stack_menu()\nm.get("components")',
        "result": "Type error in code:\nerror[unresolved-attribute]: ...",
    }
    crashed = {"tool": "run_code", "code": "x", "result": "Runtime error:\nKeyError"}
    assert ScriptsRan().evaluate(_ctx()).value is True
    for failed in (refused, crashed):
        told = ScriptsRan().evaluate(_ctx(trace=[*TRACE, failed]))
        assert told.value is False
        assert failed["result"].split(":")[0] in (told.reason or "")


def test_scripts_ran_holds_a_script_a_tool_refused() -> None:
    """A tool that refuses inside a script stops it (``one_answer``):
    the tool said no, the script was sound, so it ran."""
    from app.core.tools import REFUSED_IN_A_SCRIPT

    stopped = {
        "tool": "run_code",
        "code": 'await stack_check(components="redis[auth]")',
        "result": f"Runtime error:\nRuntimeError: {REFUSED_IN_A_SCRIPT}no such option",
    }
    assert ScriptsRan().evaluate(_ctx(trace=[*TRACE, stopped])).value is True


def test_a_turn_with_no_tools_called_none() -> None:
    assert ToolCalls("paper", times=0).evaluate(_ctx(trace=[])).value is True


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

    held = ToolCalls("search", args={"query": query}).evaluate(_ctx(trace=trace))
    assert held.value is True


def test_each_check_says_what_it_wants() -> None:
    """Read before a run, in words."""
    from pydantic_evals.evaluators import Contains

    assert [
        explain(e)
        for e in (
            ToolCalls("run_code", times=0),
            ToolCalls("plugins", times=1),
            ToolCalls("ledger", times=2, args={"months": 3}),
            ToolCalls("paper"),
            ToolOrder(["paper", "ledger"]),
            AnswerAvoids(["$", "refund"]),
            SaysOnce(),
            Contains("letter"),
        )
    ] == [
        "never calls run_code",
        "calls plugins once",
        'calls ledger with {"months": 3} 2 times',
        "calls paper at least once",
        "calls paper, then ledger",
        'never says "$" or "refund"',
        "says nothing twice",
        'says "letter"',
    ]


def test_every_built_in_check_says_what_it_wants() -> None:
    """Each check Pydantic Evals reads from a dataset, in words."""
    from datetime import timedelta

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

    assert [
        explain(e)
        for e in (
            Contains("Letter", case_sensitive=False),
            Contains(["a", "b"]),
            Equals("yes"),
            EqualsExpected(),
            IsInstance("str"),
            MaxDuration(2.5),
            MaxDuration(timedelta(minutes=1)),
            LLMJudge("is polite"),
            GEval("clarity", ["read it"], score_range=(1, 10)),
            HasMatchingSpan({"name_equals": "chat"}),
            ToolCorrectness(["health", "errors"]),
            ToolCorrectness(["health"], allow_extra=True),
            TrajectoryMatch(["health", "errors"]),
            TrajectoryMatch(["health", "errors"], order="any_order"),
            ArgumentCorrectness("health", {"component": "backend"}),
            MaxToolCalls(3),
            MaxModelRequests(2),
        )
    ] == [
        'says "Letter" (any case)',
        'contains ["a", "b"]',
        'answers exactly "yes"',
        "answers exactly what is expected",
        "answers a str",
        "answers within 2.5s",
        "answers within 60s",
        "a judge agrees: is polite",
        "a judge scores clarity from 1 to 10",
        'a span matches {"name_equals": "chat"}',
        "calls exactly health, errors",
        "calls health, others allowed",
        "calls health, then errors",
        "calls health, errors, in any order",
        'calls health with {"component": "backend"}',
        "calls at most 3 tools",
        "makes at most 2 model requests",
    ]


def test_a_result_reads_the_rule_of_the_check_it_came_from() -> None:
    """A kept score's rule, from the spec Pydantic Evals puts on its result;
    a check this app does not know reads by its name and arguments."""
    from pydantic_evals.evaluators.spec import EvaluatorSpec

    assert (
        rule_of(EvaluatorSpec(name="Contains", arguments=("letter",)))
        == 'says "letter"'
    )
    times = EvaluatorSpec(name="ToolCalls", arguments={"tool": "paper", "times": 1})
    assert rule_of(times) == "calls paper once"
    assert rule_of(EvaluatorSpec(name="Mine", arguments={"x": 1})) == "Mine(x=1)"
