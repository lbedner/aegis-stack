"""``patterns review``: Illiana's write-up of a change's new findings."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core import source_index
from app.services.system import pattern_review
from app.services.system.pattern_check import Spot, new_spots
from app.services.system.pattern_review import Note, Review
from tests._files import write_tree
from tests._patterns import finding

STORE = "app/services/notes/store.py"
OTHER = "app/services/tags/store.py"
CHECK = "parts.reads-in-queries"
TOUCHED = "### What this change touches\n\n- **Parts:** `service:notes`\n"


def _spots(tmp_path: Path, count: int) -> list[Spot]:
    lines = "".join(f"x{i} = await session.exec(q)\n" for i in range(count))
    write_tree(tmp_path, {STORE: lines})
    places = (f"{STORE}:{i}" for i in range(1, count + 1))
    return new_spots([finding(*places)], source_index.at(tmp_path))


@pytest.fixture
def fresh(tmp_path: Path) -> list[Spot]:
    return _spots(tmp_path, 1)


@pytest.fixture
def her(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Illiana's side of the call: what she was ``asked``, and what she
    ``says`` (the model is down where that is None)."""
    her = SimpleNamespace(asked=[], says=Review(summary="One read outside queries."))

    async def ask(facts: str) -> Review:
        her.asked.append(facts)
        if her.says is None:
            raise RuntimeError("model unavailable")
        return her.says

    monkeypatch.setattr(pattern_review, "_ask", ask)
    return her


def test_every_finding_is_listed_whatever_she_says(fresh: list[Spot]) -> None:
    said = Review(
        summary="One read sits outside queries.",
        notes=(
            Note(check=CHECK, said="This read belongs in queries.py."),
            Note(check="parts.invented", said="An invented finding."),
        ),
        opinion="The module could be split.",
    )
    text = pattern_review.markdown(fresh, said, touched=TOUCHED)
    assert f"`{STORE}:1`" in text and "Reads live in queries" in text
    assert "This read belongs in queries.py." in text
    assert "An invented finding." not in text  # not a finding's rule: not listed
    assert text.index(pattern_review.OPINION) < text.index("The module could be split.")
    assert text.startswith(pattern_review.MARKER)


def test_what_blocks_is_told_first(tmp_path: Path) -> None:
    """Advice past what she is told is only counted; a block never is."""
    many = range(1, pattern_review.MOST_LISTED + 1)
    write_tree(tmp_path, {STORE: "".join(f"a{i} = {i}\n" for i in many)})
    advice = finding(*(f"{STORE}:{i}" for i in many)).model_copy(
        update={"severity": "warn", "check": "test.one-table"}
    )
    spots = new_spots([advice, finding(f"{STORE}:7")], source_index.at(tmp_path))

    told = json.loads(pattern_review.facts(spots, ""))["new_findings"]

    assert told[0]["check"] == CHECK


async def test_nothing_new_gets_her_seal_and_asks_no_one(her: SimpleNamespace) -> None:
    text = await pattern_review.review([], touched="")

    assert "**Clear.**" in text
    assert pattern_review.SEAL in text
    assert not her.asked


async def test_she_is_asked_with_the_facts(
    fresh: list[Spot], her: SimpleNamespace
) -> None:
    text = await pattern_review.review(fresh, touched="")

    (facts,) = her.asked
    assert f"{STORE}:1" in facts and "reads-in-queries" in facts
    assert her.says.summary in text
    assert "One place, batched." in text  # her silence on it: the rule's why


async def test_every_place_is_listed_and_counted_she_reads_the_first(
    tmp_path: Path, her: SimpleNamespace
) -> None:
    """A change can bring hundreds: the verdict counts them all and the
    comment lists every one; she reads the first ``MOST_LISTED`` places and
    a count of all of them by part, so her words cover every one."""
    text = await pattern_review.review(_spots(tmp_path, 60), touched="")

    assert "60 new places break" in text
    assert all(f"`{STORE}:{i}`" in text for i in range(1, 61))
    assert " more" not in text
    told = json.loads(her.asked[0])
    assert len(told["new_findings"]) == pattern_review.MOST_LISTED
    assert told["by_part"] == {"service:notes": 60}


def test_places_are_grouped_by_part_each_counted(tmp_path: Path) -> None:
    """One rule broken in two services: each part's places under it, with
    how many."""
    write_tree(tmp_path, {STORE: "a = 1\nb = 2\nc = 3\n", OTHER: "d = 4\n"})
    found = [
        finding(f"{STORE}:1", f"{STORE}:2", f"{STORE}:3"),
        finding(f"{OTHER}:1").model_copy(update={"subject": "service:tags"}),
    ]
    text = pattern_review.markdown(
        new_spots(found, source_index.at(tmp_path)), Review(summary="Two."), ""
    )
    assert "<summary>4 places</summary>" in text
    notes = text.index("**`service:notes`** · 3")
    tags = text.index("**`service:tags`** · 1")
    assert notes < text.index(f"`{STORE}:3`") < tags < text.index(f"`{OTHER}:1`")


def test_a_comment_past_githubs_limit_counts_the_rest_in_its_part(
    tmp_path: Path,
) -> None:
    """Too many to list within GitHub's limit: each part lists what fits
    and says how many more there, never dropped at the bottom."""
    many = _spots(tmp_path, 3000)
    text = pattern_review.markdown(many, Review(summary="Thousands."), "")
    assert len(text) <= pattern_review.MOST_CHARS
    assert "3000 new places break" in text
    more = text.index("more here; `patterns check` lists them all")
    assert more < text.index("</details>")


async def test_findings_an_earlier_review_covered_are_not_asked_again(
    fresh: list[Spot], her: SimpleNamespace
) -> None:
    """Each push of a pull request runs it: the same findings, no call and
    no rewrite of its comment."""
    first = await pattern_review.review(fresh, "", commit="aaaaaaa1")

    assert await pattern_review.review(fresh, "", previous=first, commit="b") == ""
    assert len(her.asked) == 1


async def test_each_review_keeps_the_ones_before_it(
    tmp_path: Path, her: SimpleNamespace
) -> None:
    """One comment, edited on each push, still tells the sequence: the
    latest review on top, every earlier one below it by the commit it
    reviewed, newest first, as it was written: whole, its own folded
    places included."""
    many = _spots(tmp_path, pattern_review.SHOWN + 1)
    her.says = Review(
        summary="Reads outside queries.",
        notes=(Note(check=CHECK, said="Move it into queries.py."),),
        opinion="The module could be split.",
    )
    first = await pattern_review.review(many, TOUCHED, commit="aaaaaaa1")
    second = await pattern_review.review([], "", previous=first, commit="bbbbbbb2")
    third = await pattern_review.review(many, "", previous=second, commit="ccccccc3")

    current, _, earlier = third.partition(pattern_review.EARLIER)
    assert "review of `ccccccc`" in current
    assert earlier.index("review of `bbbbbbb`") < earlier.index("review of `aaaaaaa`")
    assert pattern_review.SEAL in earlier  # the clean one, kept
    _, _, oldest = first.partition("\n\n")
    assert oldest.strip() in earlier  # as written
    assert third.count("<details>") == third.count("</details>")
    assert third.startswith(pattern_review.MARKER)


@pytest.mark.parametrize(
    ("size", "kept"),
    [(25_000, ["ddddddd", "ccccccc"]), (40_000, ["ddddddd"])],
    ids=["the oldest go", "not one fits"],
)
async def test_past_githubs_limit_the_oldest_reviews_are_dropped(
    fresh: list[Spot], her: SimpleNamespace, size: int, kept: list[str]
) -> None:
    her.says = Review(summary="x" * size)
    commits = ["aaaaaaa", "bbbbbbb", "ccccccc", "ddddddd"]
    text = ""
    for commit in commits:  # each push touches something else: a new review
        text = await pattern_review.review(fresh, commit, text, commit)

    assert len(text) <= pattern_review.MOST_CHARS
    assert [c for c in reversed(commits) if f"review of `{c}`" in text] == kept


async def test_a_review_cut_short_before_is_closed(her: SimpleNamespace) -> None:
    """A comment from before earlier reviews were kept whole holds some with
    their folds left open: each hid the ones under it."""
    cut = "<details><summary>Illiana's review of `aaaaaaa`</summary>\n\n"
    places = "<details><summary>4 places</summary>\n\n- `a.py:1`\n\n</details>"
    first = await pattern_review.review([], "", commit="bbbbbbb2")
    held = f"{first}\n{pattern_review.EARLIER}\n\n{cut}{places}\n"

    text = await pattern_review.review([], "more", previous=held, commit="ccccccc3")

    assert "`a.py:1`" in text
    assert text.count("<details>") == text.count("</details>")


async def test_touching_more_than_a_comment_holds_is_said(
    fresh: list[Spot], her: SimpleNamespace
) -> None:
    """GitHub refuses a comment past its limit, so none would be posted.
    What is touched gives way, never a finding, and is still what the
    review covered."""
    touched = "### What this change touches\n\n" + "- `service:notes`\n" * 5000

    text = await pattern_review.review(fresh, touched)

    assert len(text) <= pattern_review.MOST_CHARS
    assert f"`{STORE}:1`" in text and "patterns touches" in text
    assert await pattern_review.review(fresh, touched, previous=text) == ""


def test_a_rule_is_said_once_however_many_places_break_it(tmp_path: Path) -> None:
    """Five places breaking one rule: its title, its check and her note on
    it once, each place listed under it."""
    said = Review(
        summary="Reads moved.", notes=(Note(check=CHECK, said="Batch them."),)
    )
    text = pattern_review.markdown(_spots(tmp_path, 5), said, touched="")
    assert text.count("Reads live in queries") == 1
    assert text.count(f"`{CHECK}`") == 1
    assert text.count("Batch them.") == 1
    assert all(f"`{STORE}:{i}`" in text for i in range(1, 6))


def test_a_few_places_show_and_many_fold(tmp_path: Path) -> None:
    said = Review(summary="Reads.")
    few = pattern_review.markdown(_spots(tmp_path, pattern_review.SHOWN), said, "")
    many = pattern_review.markdown(_spots(tmp_path, pattern_review.SHOWN + 1), said, "")
    assert "<details>" not in few
    assert f"<summary>{pattern_review.SHOWN + 1} places</summary>" in many


def test_what_the_change_touches_is_folded_away(fresh: list[Spot]) -> None:
    """Her words and the findings are what is read; what the change touches
    is there to open, under its own heading, never said twice."""
    text = pattern_review.markdown(fresh, Review(summary="Fine."), touched=TOUCHED)
    assert "<summary>What this change touches</summary>" in text
    assert "### What this change touches" not in text
    assert text.count("`service:notes`") == 1


def test_her_verdict_leads_and_is_the_checks_not_hers(
    fresh: list[Spot],
) -> None:
    """Blocked or clear is decided by the rules (``Finding.blocking``), said
    first; what she writes cannot soften it."""
    said = Review(summary="Nothing to worry about.", notes=())
    text = pattern_review.markdown(fresh, said, touched="")
    lines = [ln for ln in text.splitlines() if ln and not ln.startswith("<!--")]
    assert lines[1].startswith("**Blocked.** 1 new place breaks")
    assert "· blocks" in text
    advisory = [
        s._replace(finding=s.finding.model_copy(update={"severity": "warn"}))
        for s in fresh
    ]
    clear = pattern_review.markdown(advisory, said, touched="")
    assert "**Clear.**" in clear and "· advisory" in clear


async def test_her_review_stands_when_the_model_does_not_answer(
    fresh: list[Spot], her: SimpleNamespace
) -> None:
    """The verdict and every place, in the rules' own words: a model down
    never leaves a change unreviewed."""
    her.says = None

    text = await pattern_review.review(fresh, touched="")

    assert "**Blocked.**" in text and f"`{STORE}:1`" in text
    assert "One place, batched." in text
    assert pattern_review.UNSAID in text
