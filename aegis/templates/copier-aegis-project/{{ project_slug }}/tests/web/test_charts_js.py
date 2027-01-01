"""How charts.js formats axis ticks and tooltips, run in node.

A chart's numbers are plain unless its data says ``"format": "money"``:
a generic macro must not read jobs per hour as dollars.
"""

import json
from pathlib import Path
from typing import Any

from tests.test_formatting import CHART_FORMATS
from tests.web.node import STORAGE, call, run

CHARTS_JS = Path("app/components/web_frontend/static/js/charts.js")


def _js(expression: str) -> Any:
    return call(CHARTS_JS, expression)


def test_a_value_reads_the_same_in_the_browser() -> None:
    """Chart.js formats its own ticks, so the browser keeps a twin of
    ``format_value``; both are held to one table (``CHART_FORMATS``)."""
    asked = json.dumps([[value, fmt] for value, fmt, _ in CHART_FORMATS])
    said = _js(f"{asked}.map(([value, fmt]) => c.formatValue(value, fmt))")
    assert dict(zip(map(str, CHART_FORMATS), said, strict=True)) == {
        str(row): row[2] for row in CHART_FORMATS
    }


REFRESH = """
const c = require(CHARTS_JS);
const canvas = {};
let mode = null;
const chart = { data: { labels: [1], datasets: [{ label: 'a', data: [1] }] },
                update: (m) => { mode = m; } };
global.document = { querySelector: (sel) =>
  (sel === 'canvas[data-chart-data="chart-x-data"]' ? canvas : null) };
const Chart = { getChart: (el) => (el === canvas ? chart : undefined) };
const script = { id: 'chart-x-data',
  textContent: JSON.stringify({ labels: [1, 2], series: [{ label: 'a', values: [3, 4] }] }) };
const refreshed = c.refresh(Chart, script);
console.log(JSON.stringify({ refreshed, labels: chart.data.labels,
  values: chart.data.datasets[0].data, mode }));
"""


def test_a_chart_whose_data_arrives_again_updates_in_place() -> None:
    """A live chart (``chart_panel(live=...)``): its data script swaps in
    over the page's stream and the drawn chart takes it without a redraw."""
    assert run(REFRESH, CHARTS_JS=CHARTS_JS) == {
        "refreshed": True,
        "labels": [1, 2],
        "values": [3, 4],
        "mode": "none",
    }


# A live time chart holding ``DATASETS``, its data arriving again as ``DATA``.
TIME_REFRESH = """
const c = require(CHARTS_JS);
const empty = { hidden: false };
const canvas = { dataset: { chart: 'line' }, parentElement: { querySelector: () => (
  { classList: { toggle: (c, on) => { empty.hidden = on; } } }) } };
let mode = 'unset';
const datasets = DATASETS;
const points = datasets[0].data, newest = points[points.length - 1];
const chart = { data: { datasets }, options: { scales: { x: {} } },
                update: (m) => { mode = m ?? null; } };
global.getComputedStyle = () => ({ getPropertyValue: () => '0 0 0' });
global.document = { querySelector: () => canvas };
const Chart = { getChart: () => chart };
c.refresh(Chart, { id: 'chart-x-data', textContent: JSON.stringify(DATA) });
const now = chart.data.datasets;
console.log(JSON.stringify({ label: now[0].label, data: now[0].data,
  same_array: now[0].data === points, kept: now[0].data.includes(newest),
  guide: now[1]?.data ?? null, mode, empty_hidden: empty.hidden,
  window: [chart.options.scales.x.min, chart.options.scales.x.max] }));
"""
LEVEL = {"value": 9, "tone": "warn"}


def _points(*pairs: tuple[int, float]) -> list[dict[str, float]]:
    return [{"x": x, "y": y} for x, y in pairs]


def _refreshed(
    held: list[dict[str, float]],
    guide: list[dict[str, float]] | None = None,
    label: str = "a",
    **data: Any,
) -> dict[str, Any]:
    """The chart after its data came again: two ticks, over ``data``."""
    drawn: list[dict[str, Any]] = [{"label": "a", "data": held}]
    if guide:
        drawn.append({"guide": True, "data": guide})
    sent = {
        "labels": [2000, 3000],
        "series": [{"label": label, "values": [2.5, 5]}],
        "x": "time",
        "window": [1500, 3500],
        "points": 2,
    }
    script = TIME_REFRESH.replace("DATASETS", json.dumps(drawn)).replace(
        "DATA)", json.dumps(sent | data) + ")"
    )
    return run(script, CHARTS_JS=CHARTS_JS)


def test_a_time_chart_slides_on_to_its_new_points() -> None:
    """Real time: the oldest point leaves and the new one joins the same
    array, so every other point (and a hovered tooltip) stays put. Drawn
    without animation: a tick moves the line under a pixel, and an animated
    new point swoops in from the axis, so the line's end redraws itself.
    The newest bucket fills as the tick goes on: its point moves, not a new
    one beside it."""
    assert _refreshed(_points((1000, 1), (2000, 2))) == {
        "label": "a",
        "guide": None,
        "same_array": True,
        "kept": True,
        "data": [{"x": 2000, "y": 2.5}, {"x": 3000, "y": 5}],
        "window": [1500, 3500],
        "mode": "none",
        "empty_hidden": True,
    }


def test_time_ticks_land_on_the_clock() -> None:
    """Every three minutes over 15, five over 30, ten over an hour, on the
    minute, not wherever the window happens to start."""
    start = 1_790_996_327_000  # 11:38:47
    ticks = call(CHARTS_JS, f"c.timeTicks({start}, {start + 15 * 60_000})")
    assert ticks == [
        t for t in range(start, start + 15 * 60_000 + 1) if t % 180_000 == 0
    ]
    assert len(call(CHARTS_JS, f"c.timeTicks({start}, {start + 3_600_000})")) == 6


def test_a_threshold_spans_the_window_as_it_moves() -> None:
    """A threshold is a level across the whole window: when the window
    moves on, the guide follows, and the series still slide."""
    found = _refreshed(
        _points((1000, 1), (2000, 2)), _points((1000, 9), (3000, 9)), thresholds=[LEVEL]
    )
    assert found["guide"] == _points((1500, 9), (3500, 9))
    assert found["same_array"] is True


def test_a_frame_of_new_points_keeps_the_rest_of_the_window() -> None:
    """A tick sends only the newest points: the chart keeps what it has back
    to the window's start, and its guides go by everything it shows (the
    alert at 12 stays in reach of the 8 earlier on)."""
    found = _refreshed(
        _points((500, 1), (1000, 8), (2000, 2)),
        _points((500, 12), (2000, 12)),
        window=[900, 3000],
        points=3,
        thresholds=[LEVEL | {"value": 12}],
    )
    assert found["data"] == _points((1000, 8), (2000, 2.5), (3000, 5))
    assert found["guide"] == _points((900, 12), (3000, 12))


def test_a_chart_whose_lines_are_renamed_is_drawn_again() -> None:
    """The server sends a chart whole when its lines change (a container
    replaced by one of another name), and the page redraws it by the same
    rule: the names, not only how many."""
    assert _refreshed(_points((1000, 1), (2000, 2)), label="b")["label"] == "b"


GB = 1024**3
LEGEND = "{datasets: [{label: 'Spent', data: [3, 2]}, {label: 'Limit', guide: true}]}"
AXES = "{x: 'labels', y: 'values'}"


LAID_OUT: dict[str, object] = {
    # A byte axis steps in round units: 18.6 GB on 5 GB steps, and a
    # quiet disk (0.3 B/s) at 0 and 1 B/s, not ten that all read "0 B/s".
    f"c.byteStep({18.6 * GB})": 5 * GB,
    f"c.byteStep({300 * 1024**2})": 50 * 1024**2,
    "c.byteStep(0.3)": 1,
    # A bar's height is its value, so it measures from zero (190 and 199
    # MB drew one bar as nothing); a time chart too; a line by labels
    # keeps the range its values span.
    "c.fromZero('bar', {})": True,
    "c.fromZero('line', {x: 'time'})": True,
    "c.fromZero('line', {})": False,
    # A doughnut's legend items carry ``index``, not ``datasetIndex``:
    # reading a guide flag off no dataset threw, and the chart stayed
    # blank. A guide line is still left out.
    f"c.legendShows({{text: 'Voice', index: 0}}, {LEGEND})": True,
    f"c.legendShows({{text: 'Spent', datasetIndex: 0}}, {LEGEND})": True,
    f"c.legendShows({{text: 'Limit', datasetIndex: 1}}, {LEGEND})": False,
    # Beside it a legend squeezes a phone's doughnut to nothing.
    "c.legendPosition('doughnut', 360)": "bottom",
    "c.legendPosition('doughnut', 800)": "right",
    "c.legendPosition('bar', 360)": "top",
    # Laid flat (a service's load cost): the values along the bottom.
    f"c.oriented({{horizontal: true}}, {AXES})": {"x": "values", "y": "labels"},
    f"c.oriented({{}}, {AXES})": {"x": "labels", "y": "values"},
}


def test_how_a_chart_is_laid_out() -> None:
    said = _js(f"[{', '.join(LAID_OUT)}]")
    assert dict(zip(LAID_OUT, said, strict=True)) == LAID_OUT


STACKED = """
const c = require(CHARTS_JS);
global.getComputedStyle = () => ({ getPropertyValue: (name) => name });
global.document = { documentElement: {} };
const sets = c.datasets('line', { x: 'time', labels: [1], style: 'stacked', series: [
  { label: 'Server', values: [2], color: 2 },
  { label: 'Cache', values: [1], color: 5 },
  { label: 'Host in use', values: [9], dashed: true }] });
console.log(JSON.stringify(sets.map((s) => ({ label: s.label, color: s.borderColor,
  fill: s.fill, stack: s.stack ?? null, dash: s.borderDash ?? null }))));
"""


def test_a_stacked_chart_fills_each_line_on_the_one_below() -> None:
    """Resources' charts: each part in its own colour (``color``, the
    palette's), stacked so the top edge is the total; a ``dashed`` line
    stands apart, unstacked and unfilled (the host's in use)."""
    server, cache, host = run(STACKED, CHARTS_JS=CHARTS_JS)
    assert (server["color"], server["fill"]) == ("--aegis-chart-3", "origin")
    assert (cache["color"], cache["fill"]) == ("--aegis-chart-6", "-1")
    assert host["fill"] is False and host["dash"] and host["stack"] == "dashed"


HIDDEN = (
    STORAGE
    + """
const c = require(CHARTS_JS);
const store = {};
global.localStorage = storage(store);
const series = [{ label: 'Server' }, { label: 'Host in use', dashed: true }];
const sets = () => series.map((s) => ({ label: s.label }));
const off = (list) => list.map((set) => Boolean(set.hidden));
const fresh = off(c.withHidden('chart-cpu-data', sets(), series));
c.remember('chart-cpu-data', 'Host in use', false);
c.remember('chart-cpu-data', 'Server', true);
const kept = off(c.withHidden('chart-cpu-data', sets(), series));
const other = off(c.withHidden('chart-memory-data', sets(), series));
global.localStorage = { getItem: () => { throw new Error('blocked'); }, setItem: () => { throw new Error('blocked'); } };
c.remember('chart-cpu-data', 'Server', false);
const blocked = off(c.withHidden('chart-cpu-data', sets(), series));
console.log(JSON.stringify({ fresh, kept, other, blocked }));
"""
)


def test_a_legend_toggle_survives_a_redraw() -> None:
    """Picking a range redraws every chart: the lines a reader turned off
    or on in a legend stay so, per chart. The host's in use (``dashed``)
    starts off, and storage that refuses leaves the defaults."""
    assert run(HIDDEN, CHARTS_JS=CHARTS_JS) == {
        "fresh": [False, True],
        "kept": [True, False],
        "other": [False, True],
        "blocked": [False, True],
    }


GATHERED = """
const c = require(CHARTS_JS);
// What the chart gathered over its stream, and the last tick its script holds.
const chart = { data: { datasets: [
  { label: 'a', data: [{ x: 1000, y: 1 }, { x: 2000, y: 2 }, { x: 3000, y: 3 }] },
  { label: '', guide: true, data: [{ x: 1000, y: 9 }, { x: 3000, y: 9 }] }] } };
const tick = { x: 'time', labels: [3000], series: [{ label: 'a', values: [3] }],
  window: [500, 3500], points: 1 };
const renamed = { ...tick, series: [{ label: 'b', values: [3] }] };
console.log(JSON.stringify({ redrawn: c.gathered(tick, chart), fresh: c.gathered(tick, undefined),
  renamed: c.gathered(renamed, chart).labels }));
"""


def test_a_live_chart_drawn_again_keeps_what_it_gathered() -> None:
    """A redraw (the theme changed) read the data script, which after the
    first tick holds only that tick's points: the window emptied to its
    last minute. It draws what the chart holds; a chart sent whole (its
    lines renamed) or none drawn yet reads the script."""
    found = run(GATHERED, CHARTS_JS=CHARTS_JS)
    assert found["redrawn"]["labels"] == [1000, 2000, 3000]
    assert found["redrawn"]["series"] == [{"label": "a", "values": [1, 2, 3]}]
    assert found["redrawn"]["window"] == [500, 3500]
    assert found["fresh"]["labels"] == [3000]
    assert found["renamed"] == [3000]
