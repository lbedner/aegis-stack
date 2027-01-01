"""The model picker's pure display and grouping helpers."""

from typing import Any

import pytest

from app.core.model_picker import (
    UNKNOWN_PRICE,
    base_model,
    display_title,
    family_display_name,
    filter_models,
    format_context_window,
    format_price,
    group_models,
    lab_for_model,
    model_label,
    model_price,
    newest_first,
    one_per_base,
)


@pytest.mark.parametrize(
    ("current", "label"),
    [
        ({"model": "qwen3.8:27b-mlx"}, "qwen3.8:27b-mlx"),
        (
            {"model": "anthropic/claude-sonnet-4-5-20250929-extended"},
            "anthropic/claude-sonn...",
        ),
        ({}, "model"),
        (None, "model"),
    ],
)
def test_the_chip_names_the_resolved_model_clipped(
    current: dict[str, Any] | None, label: str
) -> None:
    assert model_label(current) == label


class TestNewestFirst:
    def test_sorts_by_release_date_descending_undated_last(self) -> None:
        models = [
            {"model_id": "old", "released_on": "2024-01-01"},
            {"model_id": "undated", "released_on": None},
            {"model_id": "new", "released_on": "2026-06-01"},
        ]

        ordered = newest_first(models)

        assert [m["model_id"] for m in ordered] == ["new", "old", "undated"]


class TestOnePerBase:
    """A dated snapshot and the id that follows the newest are one model:
    one row, saying how many versions it holds."""

    @pytest.mark.parametrize(
        ("model_id", "base"),
        [
            ("gpt-realtime-mini-2025-12-15", "gpt-realtime-mini"),
            ("gpt-4o-mini-tts-20250320", "gpt-4o-mini-tts"),
            ("gpt-live-1", "gpt-live-1"),
        ],
    )
    def test_a_dated_snapshot_is_a_version_of_its_base(
        self, model_id: str, base: str
    ) -> None:
        assert base_model(model_id) == base

    def test_versions_fold_into_the_base_or_the_one_in_use(self) -> None:
        models = [
            {"model_id": "gpt-realtime-mini-2025-12-15"},
            {"model_id": "gemini-live"},
            {"model_id": "gpt-realtime-mini"},
        ]

        folded = one_per_base(models)
        kept = one_per_base(models, keep="gpt-realtime-mini-2025-12-15")

        assert [(m["model_id"], m["versions"]) for m in folded] == [
            ("gpt-realtime-mini", 2),
            ("gemini-live", 1),
        ]
        assert kept[0]["model_id"] == "gpt-realtime-mini-2025-12-15"

    def test_a_picker_group_holds_each_model_once(self) -> None:
        models = [
            {"model_id": "gpt-4o-2024-08-06", "vendor": "openai"},
            {"model_id": "gpt-4o", "vendor": "openai"},
        ]

        [(_, rows)] = group_models(models, keep="gpt-4o-2024-08-06")

        assert [(m["model_id"], m["versions"]) for m in rows] == [
            ("gpt-4o-2024-08-06", 2)
        ]


class TestGroupModels:
    _models = [
        {
            "model_id": "gpt-4o",
            "vendor": "OpenAI",
            "family": "gpt-4o",
            "released_on": "2024-05-13",
        },
        {
            "model_id": "claude-s4",
            "vendor": "Anthropic",
            "family": "claude-4",
            "released_on": "2025-05-22",
        },
        {
            "model_id": "gpt-4o-mini",
            "vendor": "OpenAI",
            "family": "gpt-4o",
            "released_on": "2024-07-18",
        },
        {"model_id": "mystery", "vendor": None, "family": None, "released_on": None},
    ]

    def test_groups_by_vendor_newest_first_within(self) -> None:
        grouped = group_models(self._models, by="vendor")

        assert [name for name, _rows in grouped] == [
            "Anthropic",
            "OpenAI",
            "Other",
        ]
        openai = dict(grouped)["OpenAI"]
        assert [m["model_id"] for m in openai] == ["gpt-4o-mini", "gpt-4o"]

    def test_groups_by_family_with_display_names(self) -> None:
        grouped = group_models(self._models, by="family")

        assert [name for name, _rows in grouped] == ["Claude 4", "Gpt 4o", "Other"]


@pytest.mark.parametrize(
    ("family", "said"),
    [("claude-3.5", "Claude 3.5"), ("llama-3.2", "Llama 3.2"), (None, "Other")],
)
def test_a_family_is_named_from_its_slug(family: str | None, said: str) -> None:
    assert family_display_name(family) == said


@pytest.mark.parametrize(
    ("tokens", "said"),
    [
        (None, ""),
        (0, ""),
        (512, "512"),
        (1_500, "1.5k"),
        (8_192, "8k"),
        (128_000, "128k"),
        (200_000, "200k"),
        # Ollama reports powers of two: 131072 is the 128k people say.
        (1_536, "1.5k"),
        (40_960, "40k"),
        (131_072, "128k"),
        (262_144, "256k"),
        (1_000_000, "1M"),
        (1_048_576, "1M"),
        (1_500_000, "1.5M"),
        (2_000_000, "2M"),
        (2_097_152, "2M"),
    ],
)
def test_a_context_window_is_the_figure_people_say(
    tokens: int | None, said: str
) -> None:
    assert format_context_window(tokens) == said


@pytest.mark.parametrize(
    ("into", "out", "local", "said"),
    [
        (1.25, 10.0, False, "$1.25 / $10"),
        (3.0, 15.0, False, "$3 / $15"),
        (0.5, None, False, "$0.50"),
        (None, 0.5, False, "$0.50"),
        # No pricing on file, or zeros where it should be, is unknown: a
        # blank or "$0 / $0" reads as free. A local model's is.
        (None, None, False, UNKNOWN_PRICE),
        (0.0, 0.0, False, UNKNOWN_PRICE),
        (0.0, 0.0, True, "Free"),
    ],
)
def test_a_price_is_in_and_out_per_million(
    into: float | None, out: float | None, local: bool, said: str
) -> None:
    assert format_price(into, out, local=local) == said


@pytest.mark.parametrize(
    ("per_second", "said"), [(0.001, "$0.06 a minute"), (0.0001, "$0.006 a minute")]
)
def test_a_model_billed_by_time_is_priced_by_the_minute(
    per_second: float, said: str
) -> None:
    """Whatever its token columns hold."""
    model = {"per_second": per_second, "input_price": 3.0, "output_price": 15.0}
    assert model_price(model) == said


class TestFilterModels:
    def test_matches_id_title_and_vendor_case_insensitive(self) -> None:
        models = [
            {"model_id": "gpt-5.6-terra", "title": "GPT-5.6 Terra", "vendor": "openai"},
            {"model_id": "claude-opus-5", "title": "Opus 5", "vendor": "anthropic"},
        ]
        assert [m["model_id"] for m in filter_models(models, "opus")] == [
            "claude-opus-5"
        ]
        assert [m["model_id"] for m in filter_models(models, "OPENAI")] == [
            "gpt-5.6-terra"
        ]
        assert filter_models(models, "") == models


@pytest.mark.parametrize(
    ("title", "vendor", "section", "said"),
    [
        ("OpenAI: GPT-5.6 Luna", "openai", "openai", "GPT-5.6 Luna"),
        # A flat view has no section to have said it.
        ("OpenAI: GPT-5.6 Luna", "openai", None, "OpenAI: GPT-5.6 Luna"),
        ("Gpt Oss:20B", "ollama", "ollama", "Gpt Oss:20B"),
    ],
)
def test_a_title_drops_the_vendor_its_section_already_names(
    title: str, vendor: str, section: str | None, said: str
) -> None:
    model = {"title": title, "vendor": vendor}
    assert display_title(model, under_vendor=section) == said


@pytest.mark.parametrize(
    ("model", "lab"),
    [
        ({"model_id": "muse-glimmer:30b-mlx", "lab": "Meta Inc."}, "Meta Inc."),
        ({"model_id": "llama-private-merge"}, None),
        ({"model_id": "llama-3", "lab": None}, None),
    ],
)
def test_a_models_lab_is_the_catalogs_never_a_guess_from_its_id(
    model: dict[str, Any], lab: str | None
) -> None:
    assert lab_for_model(model) == lab
