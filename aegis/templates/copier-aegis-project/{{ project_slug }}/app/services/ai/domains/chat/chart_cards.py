"""The charts and the table the assistant draws: what each takes.

Rows come out of a script, so a shape is checked where it is drawn
(``cards.draw_card``), and what the server can settle it settles rather
than refuses: a refusal is another whole turn of the model.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, computed_field, model_validator

# Money is integer cents.
Unit = Literal["money", "count", "percent"]

# Ten rows is a top-10, which is what a ranking in a conversation is for;
# the long tail belongs in the prose, or on the page that already lists it.
ROW_CAP = 10
# A table is read through, not ranked (every component and its status runs
# past ten); fifty still stops short of a dump.
TABLE_ROWS = 50


# A figure as the assistant writes one: "$1,800.00", "-25%", "(12.5)", "3k".
FIGURE = re.compile(r"^[(+-]?[$€£¥]?[(+-]?\d[\d,]*(\.\d+)?[%kKmM]?\)?$")
BLANK = {"", "-", "—", "n/a"}


class TableRow(BaseModel):
    label: str
    values: list[str | int | float]


class TablePayload(BaseModel):
    """``columns`` names EVERY column, the label one first (named only the
    values, the label column is left unnamed)."""

    title: str
    columns: list[str]
    rows: list[TableRow]

    @model_validator(mode="after")
    def _columns_match_rows(self) -> TablePayload:
        if self.rows and all(len(r.values) == len(self.columns) for r in self.rows):
            self.columns = ["", *self.columns]
        if len(self.columns) < 2:
            raise ValueError("columns: the label column, then one per value")
        wanted = len(self.columns) - 1
        for row in self.rows:
            if len(row.values) != wanted:
                raise ValueError(
                    f"row {row.label!r} has {len(row.values)} values but "
                    f"{len(self.columns)} columns were named (the first names "
                    f"the label column, so {wanted} values)"
                )
        return self

    @computed_field  # type: ignore[prop-decorator]
    @property
    def figures(self) -> list[bool]:
        """Per value column: all figures (sits right, to compare) or words
        (reads left and wraps). Blanks do not decide."""
        columns = zip(*(row.values for row in self.rows), strict=True)
        return [
            any(_said(v) for v in column)
            and all(_figure(v) or not _said(v) for v in column)
            for column in columns
        ] or [False] * (len(self.columns) - 1)


def _said(value: str | int | float) -> bool:
    return str(value).strip().casefold() not in BLANK


def _figure(value: str | int | float) -> bool:
    return not isinstance(value, str) or bool(FIGURE.match(value.strip()))


def _something(values: list[float]) -> None:
    """A chart of nothing is said in words, not drawn: an idle worker's
    task counts, all 0."""
    if values and all(value == 0 for value in values):
        raise ValueError("every value is 0, nothing to chart. Say it in words instead")


class BarRow(BaseModel):
    label: str
    value: float


class BarPayload(BaseModel):
    """A ranking, drawn in the order given. ``measure`` is drawn, not implied."""

    title: str
    measure: str
    unit: Unit = "money"
    rows: list[BarRow]

    @model_validator(mode="after")
    def _drawn(self) -> BarPayload:
        _something([row.value for row in self.rows])
        return self


class PiePayload(BaseModel):
    """Parts of a whole: each row a slice, drawn like the Overview's
    spending doughnut. Past ``SLICE_CAP`` the smallest are folded into one."""

    title: str
    measure: str
    unit: Unit = "money"
    rows: list[BarRow]

    @model_validator(mode="after")
    def _drawn(self) -> PiePayload:
        _something([row.value for row in self.rows])
        if len(self.rows) > SLICE_CAP:
            ranked = sorted(self.rows, key=lambda row: row.value, reverse=True)
            kept, rest = ranked[: SLICE_CAP - 1], ranked[SLICE_CAP - 1 :]
            left = sum(row.value for row in rest)
            self.rows = [*kept, BarRow(label=EVERYTHING_ELSE, value=left)]
        return self


# The chart palette has eight colours; a ninth slice would repeat one.
SLICE_CAP = 8
EVERYTHING_ELSE = "Everything else"


class ComparePayload(BaseModel):
    """A before and an after. No change field: the card works it out, so
    the assistant is never asked for arithmetic nobody checks."""

    title: str
    measure: str
    unit: Unit = "money"
    before_label: str
    before: float
    after_label: str
    after: float

    @model_validator(mode="after")
    def _drawn(self) -> ComparePayload:
        _something([self.before, self.after])
        return self


class TrendPoint(BaseModel):
    date: str  # YYYY-MM-DD, or a month whole: YYYY-MM
    value: float


class TrendPayload(BaseModel):
    """One measure over time, drawn as a line."""

    title: str
    measure: str
    unit: Unit = "money"
    rows: list[TrendPoint]

    @model_validator(mode="after")
    def _drawn(self) -> TrendPayload:
        _something([row.value for row in self.rows])
        return self


def in_dollars(payload: dict[str, Any], chart: BaseModel) -> bool:
    """Whether a money chart was given dollars: cents are whole numbers, and
    a figure divided by 100 is a float, whatever its value ("5334.70" the
    same). Read off what was sent, as the shape keeps every value a float. Drawn as cents, a
    $533,470 house was a $5,334.70 one (2026-12-22)."""
    if getattr(chart, "unit", None) != "money":
        return False
    sent = [row.get("value") for row in payload.get("rows") or [] if row]
    sent += [payload.get("before"), payload.get("after")]
    return any(isinstance(v, float) or "." in str(v) for v in sent)
