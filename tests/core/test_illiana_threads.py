"""Illiana's review threads (``scripts/illiana_threads.py``)."""

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from scripts import illiana_threads as threads

STORE = "templates/{{ project_slug }}/app/services/notes/store.py.jinja"


def _spot(line: int | None, key: str, blocking: bool = True) -> Any:
    return threads.Spot(
        path=STORE,
        line=line,
        check="service.takes-session",
        title="Takes its session",
        why="A second session waits.",
        action="Open none.",
        blocking=blocking,
        key=key,
    )


def test_the_places_are_read_as_the_check_wrote_them(tmp_path: Path) -> None:
    found = tmp_path / "found.json"
    place = _spot(2, "k")._asdict() | {"subject": "service:notes"}
    found.write_text(json.dumps({"found": [place]}))

    assert threads.spots(found) == [_spot(2, "k")]


def test_no_file_is_nothing_to_do_never_everything_fixed(tmp_path: Path) -> None:
    """The check crashed: no thread may be resolved as if fixed."""
    assert threads.spots(tmp_path / "found.json") is None


def test_only_lines_the_change_shows_take_a_comment() -> None:
    """GitHub takes a review comment on a line of the diff's new side: an
    added line or one shown around it, never a removed one."""
    patch = "@@ -1,3 +1,3 @@\n a\n-b\n+c\n d\n@@ -10,0 +10,1 @@\n+e"

    assert threads.commentable(patch) == {1, 2, 3, 10}


def test_a_line_moved_by_the_base_is_found_on_the_head_by_its_text() -> None:
    """CI checks out the merge commit; the comment goes on the head's line."""
    head = ["x = 1", "y = 2", "open()"]

    assert threads.nearest(head, "open()", 2) == 3
    assert threads.nearest(head, "gone()", 2) is None


def test_each_push_posts_the_new_resolves_the_fixed_and_keeps_the_rest() -> None:
    keep, new, off = _spot(1, "keep"), _spot(2, "new"), _spot(3, "off")
    again, unplaced = _spot(4, "again"), _spot(None, "unplaced")
    judged = _spot(5, "judged", blocking=False)
    shown = {STORE: {1, 2, 4, 5}}  # line 3 is off the diff
    had = [
        threads.Thread("T1", "keep", False),
        threads.Thread("T2", "gone", False),
        threads.Thread("T3", "again", True),
        threads.Thread("T4", "judged", True),
        threads.Thread("T5", "unplaced", False),
    ]

    plan = threads.plan([keep, new, new, off, again, judged, unplaced], shown, had)

    assert plan.post == [new]  # once, though found twice; off the diff, never
    # A place that stands but has no line keeps its thread open.
    assert [t.key for t in plan.resolve] == ["gone"]
    # A blocking place resolved while it stands comes back; an advisory one
    # a person resolved was judged, and stays resolved.
    assert [t.key for t in plan.reopen] == ["again"]


def test_advice_on_a_test_opens_no_thread() -> None:
    """main takes no merge with a thread open, and a weak test holds none.
    Once its rule holds a change, it gets a thread like any other."""
    advice = _spot(1, "weak", blocking=False)._replace(check="test.one-table")
    held = _spot(2, "held")._replace(check="test.one-call")

    assert threads.plan([advice, held], {STORE: {1, 2}}, []).post == [held]


def test_reply_resolve_and_reopen_are_separate_requests() -> None:
    gone = threads.Thread("T2", "gone", False)
    again = threads.Thread("T3", "again", True)

    reply_q, reply_vars = threads._reply_batch(
        [gone], "fixed", "Fixed in `abc1234`.", "r"
    )
    resolve_q, resolve_vars = threads._resolve_batch([gone], True)
    reopen_q, reopen_vars = threads._resolve_batch([again], False)
    still_q, still_vars = threads._reply_batch(
        [again], "still", "Still here at `abc1234`.", "q"
    )

    assert "r0: addPullRequestReviewThreadReply" in reply_q
    assert "resolveReviewThread" not in reply_q
    assert reply_vars == {"fixed": "Fixed in `abc1234`.", "t0": "T2"}

    assert "s0: resolveReviewThread" in resolve_q
    assert "addPullRequestReviewThreadReply" not in resolve_q
    assert resolve_vars == {"t0": "T2"}

    assert "u0: unresolveReviewThread" in reopen_q
    assert "addPullRequestReviewThreadReply" not in reopen_q
    assert reopen_vars == {"t0": "T3"}

    assert "q0: addPullRequestReviewThreadReply" in still_q
    assert "unresolveReviewThread" not in still_q
    assert still_vars == {"still": "Still here at `abc1234`.", "t0": "T3"}


def test_a_thread_says_the_rule_and_carries_its_key() -> None:
    body = threads.body(_spot(2, "service.takes-session service:notes store abc"))
    bare = threads.body(_spot(2, "k")._replace(action="Takes its session"))

    assert body.startswith("**Takes its session** · `service.takes-session` · blocks")
    assert "A second session waits. Open none." in body
    assert threads.key_of(body) == "service.takes-session service:notes store abc"
    # A rule with no fix of its own does not say its title twice.
    assert bare.split("\n\n")[1] == "A second session waits."


def test_a_push_replies_resolves_and_posts_in_separate_requests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The base moved the place down a line: CI has it on 2, the head on 1."""
    monkeypatch.setattr(
        threads, "_lines", lambda _path, sha="": ("open()",) if sha else ("", "open()")
    )
    comments = [
        {"id": "T1", "isResolved": False, "body": threads.body(_spot(1, "gone"))},
        {"id": "T2", "isResolved": False, "body": "A person's own."},
    ]
    nodes = [
        {**each, "comments": {"nodes": [{"body": each["body"]}]}} for each in comments
    ]
    held = {"repository": {"pullRequest": {"reviewThreads": {"nodes": nodes}}}}
    sent: list[tuple[str, dict[str, Any]]] = []

    def gh(path: str, *_: str, payload: dict[str, Any] | None = None) -> Any:
        if path.endswith("/files?per_page=100"):
            return [{"filename": STORE, "patch": "@@ -0,0 +1 @@\n+open()"}]
        assert payload is not None
        sent.append((path, payload))
        return {"data": held}

    monkeypatch.setattr(threads, "_gh", gh)

    spot = _spot(2, "new")
    threads.sync([spot], "owner/repo", 7, "abc1234567")

    (asked, _), (replied, reply), (resolved, resolve), (reviewed, review) = sent
    assert asked == replied == resolved == "graphql"
    assert "addPullRequestReviewThreadReply" in reply["query"]
    assert reply["variables"] == {"fixed": "Fixed in `abc1234`.", "t0": "T1"}
    assert "resolveReviewThread" in resolve["query"]
    assert resolve["variables"] == {"t0": "T1"}
    assert reviewed == "repos/owner/repo/pulls/7/reviews"
    assert (review["commit_id"], review["event"]) == ("abc1234567", "COMMENT")
    assert review["comments"] == [
        {"path": STORE, "line": 1, "side": "RIGHT", "body": threads.body(spot)}
    ]


@pytest.mark.parametrize(
    ("stdout", "stderr", "expected"),
    [
        (
            "",
            "gh: Resource not accessible by integration",
            ("Resource not accessible",),
        ),
        ('{"errors":[{"message":"forbidden"}]}', "", ("forbidden",)),
        ('{"errors":[{"message":"forbidden"}]}', "\n", ("forbidden",)),
        (
            '{"errors":[{"message":"Resource not accessible"}]}',
            "gh: HTTP 403",
            ("gh: HTTP 403", "Resource not accessible"),
        ),
    ],
)
def test_a_gh_failure_prints_what_github_answered(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    stdout: str,
    stderr: str,
    expected: tuple[str, ...],
) -> None:
    def fake_run(*_args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        result = subprocess.CompletedProcess(
            ["gh", "api", "graphql"], 1, stdout=stdout, stderr=stderr
        )
        if kwargs.get("check"):
            result.check_returncode()
        return result

    monkeypatch.setattr(subprocess, "run", fake_run)

    with pytest.raises(subprocess.CalledProcessError):
        threads._gh("graphql", payload={"query": "mutation { x }"})

    err = capsys.readouterr().err
    for part in expected:
        assert part in err


def test_new_findings_are_still_posted_when_resolving_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        threads, "_lines", lambda _path, sha="": ("open()",) if sha else ("open()",)
    )
    node = {
        "id": "T1",
        "isResolved": False,
        "comments": {"nodes": [{"body": threads.body(_spot(1, "gone"))}]},
    }
    held = {"repository": {"pullRequest": {"reviewThreads": {"nodes": [node]}}}}
    sent: list[tuple[str, dict[str, Any]]] = []

    def gh(path: str, *_: str, payload: dict[str, Any] | None = None) -> Any:
        if path.endswith("/files?per_page=100"):
            return [{"filename": STORE, "patch": "@@ -0,0 +1 @@\n+open()"}]
        assert payload is not None
        sent.append((path, payload))
        if path == "graphql" and "resolveReviewThread" in payload["query"]:
            raise subprocess.CalledProcessError(1, ["gh", "api", "graphql"])
        return {"data": held}

    monkeypatch.setattr(threads, "_gh", gh)

    spot = _spot(1, "new")
    with pytest.raises(subprocess.CalledProcessError):
        threads.sync([spot], "owner/repo", 7, "abc1234567")

    mutations = [
        p["query"] for path, p in sent if path == "graphql" and "mutation" in p["query"]
    ]
    assert any(
        "addPullRequestReviewThreadReply" in q and "resolveReviewThread" not in q
        for q in mutations
    )
    assert any(
        "resolveReviewThread" in q and "addPullRequestReviewThreadReply" not in q
        for q in mutations
    )
    reviews = [p for path, p in sent if path == "repos/owner/repo/pulls/7/reviews"]
    assert len(reviews) == 1
    assert reviews[0]["comments"] == [
        {"path": STORE, "line": 1, "side": "RIGHT", "body": threads.body(spot)}
    ]


@pytest.mark.parametrize(
    ("replies", "should_reply"),
    [
        (["Fixed in `1111111`."], False),
        (["Fixed in `1111111`.", "Thanks, will merge."], False),
        (["Fixed in `1111111`.", "Still here at `2222222`."], True),
        (["Is this fixed?"], True),
    ],
)
def test_a_thread_already_answered_fixed_is_not_answered_again(
    monkeypatch: pytest.MonkeyPatch,
    replies: list[str],
    should_reply: bool,
) -> None:
    node = {
        "id": "T1",
        "isResolved": False,
        "comments": {
            "nodes": [
                {"body": threads.body(_spot(1, "gone"))},
                *[{"body": r} for r in replies],
            ]
        },
    }
    held = {"repository": {"pullRequest": {"reviewThreads": {"nodes": [node]}}}}
    mutations: list[str] = []

    def gh(path: str, *_: str, payload: dict[str, Any] | None = None) -> Any:
        if path.endswith("/files?per_page=100"):
            return []
        assert payload is not None
        if "mutation" in payload["query"]:
            mutations.append(payload["query"])
        return {"data": held}

    monkeypatch.setattr(threads, "_gh", gh)

    threads.sync([], "owner/repo", 7, "abc1234567")

    replied = any("addPullRequestReviewThreadReply" in q for q in mutations)
    resolved = any("resolveReviewThread" in q for q in mutations)
    assert replied is should_reply
    assert resolved is True


def test_new_findings_are_still_posted_when_reopening_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        threads,
        "_lines",
        lambda _path, sha="": ("open()", "new()") if sha else ("open()", "new()"),
    )
    node = {
        "id": "T1",
        "isResolved": True,
        "comments": {"nodes": [{"body": threads.body(_spot(1, "still"))}]},
    }
    held = {"repository": {"pullRequest": {"reviewThreads": {"nodes": [node]}}}}
    sent: list[tuple[str, dict[str, Any]]] = []

    def gh(path: str, *_: str, payload: dict[str, Any] | None = None) -> Any:
        if path.endswith("/files?per_page=100"):
            return [{"filename": STORE, "patch": "@@ -0,0 +1,2 @@\n+open()\n+new()"}]
        assert payload is not None
        sent.append((path, payload))
        if path == "graphql" and "unresolveReviewThread" in payload["query"]:
            raise subprocess.CalledProcessError(1, ["gh", "api", "graphql"])
        return {"data": held}

    monkeypatch.setattr(threads, "_gh", gh)

    still, new = _spot(1, "still"), _spot(2, "new")
    with pytest.raises(subprocess.CalledProcessError):
        threads.sync([still, new], "owner/repo", 7, "abc1234567")

    mutations = [
        p["query"] for path, p in sent if path == "graphql" and "mutation" in p["query"]
    ]
    assert not any("addPullRequestReviewThreadReply" in q for q in mutations)
    reviews = [p for path, p in sent if path == "repos/owner/repo/pulls/7/reviews"]
    assert len(reviews) == 1
    assert reviews[0]["comments"] == [
        {"path": STORE, "line": 2, "side": "RIGHT", "body": threads.body(new)}
    ]
