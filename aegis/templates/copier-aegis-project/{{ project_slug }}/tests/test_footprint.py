"""Tests for scripts/footprint.py, the per-entrypoint import-cost probe.

``make footprint`` answers "what does this process cost to start" by
importing each entrypoint in a fresh subprocess, so nothing another
entrypoint already imported is resident. These tests pin the probe
mechanism (a subprocess that reports RSS, module count, and heaviest
top-level packages), the target selection (a target the stack does not
ship is skipped, not an error), and the report shape - without importing
a heavy entrypoint inside the test process itself.
"""

from __future__ import annotations

from pathlib import Path

from scripts import footprint
from scripts.footprint import Measurement, measure, present, render, to_mb

ROOT = Path(__file__).resolve().parent.parent


def test_to_mb_rounds_to_one_decimal() -> None:
    """The allocator is not bit-stable; the report rounds to 0.1 MB."""
    assert to_mb(1024 * 1024) == 1.0
    assert to_mb(1024 * 1024 + 512 * 1024) == 1.5
    assert to_mb(1024 * 1024 + 131_072) == 1.1


def test_measure_reads_a_fresh_subprocess() -> None:
    """A stdlib target exercises the whole mechanism cheaply."""
    measured = measure("email", ROOT)
    assert measured.rss_mb > 0
    assert measured.modules > 50
    assert measured.tenants, "no top-level packages reported"
    assert all(isinstance(tenant, tuple) for tenant in measured.tenants)


def test_measure_survives_a_target_that_prints(tmp_path: Path) -> None:
    """The scheduler logs to stdout on import; the result must not ride that
    channel. The probe reports through a file, not stdout."""
    (tmp_path / "noisy.py").write_text("print('noise on stdout')\n")
    measured = measure("noisy", tmp_path)
    assert measured.rss_mb > 0
    assert measured.target == "noisy"


def test_measure_surfaces_a_broken_target() -> None:
    """A target that fails to import is an error, never a silent zero."""
    import pytest

    with pytest.raises(footprint.FootprintError):
        measure("no_such_module_xyz", ROOT)


def test_present_sees_what_the_stack_ships() -> None:
    assert present("app.entrypoints.webserver", ROOT)
    assert not present("app.entrypoints.definitely_not_shipped", ROOT)


def test_render_draws_one_row_per_measurement() -> None:
    rows = [
        Measurement(
            target="app.entrypoints.webserver",
            rss_mb=177.2,
            modules=3044,
            tenants=[("openai", 805), ("app", 374)],
        ),
    ]
    text = render(rows)
    assert "app.entrypoints.webserver" in text
    assert "177.2 MB" in text
    assert "3044" in text
    assert "openai:805" in text
