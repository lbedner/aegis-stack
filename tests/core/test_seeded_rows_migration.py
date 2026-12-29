"""Seeded text has one home, its row: what the revisions do once to put it
there, and never again.

A ``data_after`` runs again with every later revision of its group, so each
fill is guarded by what the rows already hold. The app's own modules (the
seeds' home, the seeded tables' registry) are stood in for here: the
framework's tests run with no app.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Self

import pytest
import sqlalchemy as sa
from pydantic import BaseModel, model_validator

from aegis.core.migration_generator import (
    AGENT_PROMPTS_MIGRATION,
    AGENTS_MIGRATION,
    AI_MIGRATION,
    LEGACY_SYSTEM_PROMPT,
    LEGACY_VOICE_WRITES_WORDING,
    VOICE_MIGRATION,
    VOICE_WRITES_CURRENCY_MIGRATION,
)
from tests.core._data_after import columns, rows, run_data_after, stub_module

Register = Callable[..., list[str]]


@pytest.fixture
def register(monkeypatch: pytest.MonkeyPatch) -> Register:
    """The app's seeded tables (``app.core.seed.SEEDED``), none until
    registered: ``register(*tables)`` gives each a seeder that records its
    table, in the order given, and returns the record."""
    seeded: list[str] = []
    registry: dict[str, Callable[[sa.Connection], None]] = {}
    stub_module("app.core.seed", monkeypatch, SEEDED=registry)

    def tables(*names: str) -> list[str]:
        for name in names:
            registry[name] = lambda _bind, name=name: seeded.append(name)
        return seeded

    return tables


class TestALegacyPrompt:
    def _agents(self, conn: sa.Connection) -> None:
        conn.exec_driver_sql(
            "CREATE TABLE agent (id INTEGER PRIMARY KEY, slug VARCHAR NOT NULL, "
            "system_prompt VARCHAR NOT NULL, "
            "context_modules JSON NOT NULL DEFAULT '[]')"
        )

    def test_a_row_holding_the_old_marker_takes_the_persona_once(
        self, conn: sa.Connection, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The prompt meant the persona built in code; the code stopped
        reading it that way, so the row is given it."""
        stub_module(
            "app.services.ai.domains.chat.prompts",
            monkeypatch,
            DEFAULT_SYSTEM_PROMPT="I'm Illiana.",
        )
        self._agents(conn)
        conn.execute(
            sa.text(
                "INSERT INTO agent (id, slug, system_prompt) VALUES "
                "(1, 'assistant', :legacy), (2, 'mine', 'Be terse.')"
            ),
            {"legacy": LEGACY_SYSTEM_PROMPT},
        )

        run_data_after(conn, AGENTS_MIGRATION.data_after)

        prompts = conn.exec_driver_sql("SELECT slug, system_prompt FROM agent")
        assert dict(prompts.tuples().all()) == {
            "assistant": "I'm Illiana.",
            "mine": "Be terse.",
        }

    def test_with_no_such_row_the_app_is_never_asked(self, conn: sa.Connection) -> None:
        """No row to fix, no import: the revision runs with any app."""
        self._agents(conn)
        conn.exec_driver_sql(
            "INSERT INTO agent (id, slug, system_prompt) VALUES (1, 'assistant', 'Edited.')"
        )

        run_data_after(conn, AGENTS_MIGRATION.data_after)

        assert conn.exec_driver_sql("SELECT system_prompt FROM agent").scalar() == (
            "Edited."
        )


class TestAPromptNobodyEdited:
    """A row is the only home of its prompt, so code reworded never reached
    an install: it takes the new words once, in a revision, where nobody
    has made them their own."""

    PROMPTS = "SELECT slug, system_prompt FROM agent"
    SEEDS = [
        {"slug": "assistant", "system_prompt": "New.", "tools": ["draw_card"]},
        {
            "slug": "finance-assistant",
            "system_prompt": "New too.",
            "tools": ["draw_card"],
        },
        {"slug": "analyst", "system_prompt": "Newer."},
        {"slug": "notes", "system_prompt": "New as well."},  # grants nothing
    ]

    @pytest.fixture
    def agents(self, conn: sa.Connection) -> sa.Connection:
        for made in (
            "CREATE TABLE agent (id INTEGER PRIMARY KEY, slug VARCHAR, "
            "system_prompt VARCHAR, updated_at TIMESTAMP)",
            "CREATE TABLE agent_prompt_change (id INTEGER PRIMARY KEY, "
            "agent_id INTEGER, system_prompt VARCHAR, source VARCHAR, "
            "note VARCHAR, created_at TIMESTAMP)",
            "CREATE TABLE tool (id INTEGER PRIMARY KEY, name VARCHAR)",
            "CREATE TABLE agent_tool (id INTEGER PRIMARY KEY, agent_id INTEGER, "
            "tool_id INTEGER)",
            "INSERT INTO tool (id, name) VALUES (1, 'draw_card')",
        ):
            conn.exec_driver_sql(made)
        return conn

    @pytest.fixture
    def seeds(self, monkeypatch: pytest.MonkeyPatch) -> None:
        stub_module(
            "app.services.ai.fixtures",
            monkeypatch,
            agent_definitions=lambda: self.SEEDS,
        )

    def _agent(self, conn: sa.Connection, slug: str, *history: tuple[str, str]) -> None:
        """``slug`` holding the last prompt of its ``history`` (what, by whom)."""
        made = conn.execute(
            sa.text("INSERT INTO agent (slug, system_prompt) VALUES (:slug, :said)"),
            {"slug": slug, "said": history[-1][0]},
        )
        for said, source in history:
            conn.execute(
                sa.text(
                    "INSERT INTO agent_prompt_change (agent_id, system_prompt, "
                    "source) VALUES (:id, :said, :source)"
                ),
                {"id": made.lastrowid, "said": said, "source": source},
            )

    def test_it_takes_the_words_its_code_has_now_once(
        self, agents: sa.Connection, seeds: None
    ) -> None:
        self._agent(agents, "assistant", ("Old.", "seed"))
        self._agent(agents, "finance-assistant", ("Old.", "seed"))
        self._agent(agents, "analyst", ("Old.", "seed"), ("Mine.", "cli"))
        self._agent(agents, "theirs", ("Theirs.", "seed"))  # no seed of ours
        self._agent(agents, "notes", ("Old.", "seed"))

        for _ in range(2):
            run_data_after(agents, AGENT_PROMPTS_MIGRATION.data_body)

        assert dict(rows(agents, self.PROMPTS)) == {
            "assistant": "New.",
            "finance-assistant": "New too.",
            "analyst": "Mine.",
            "theirs": "Theirs.",
            "notes": "New as well.",
        }
        assert (
            len(rows(agents, "SELECT id FROM agent_prompt_change")) == 9
        )  # three moves told
        assert (
            len(rows(agents, "SELECT id FROM agent_tool")) == 1
        )  # one chart, new to it, once

    def test_a_row_changed_with_no_word_in_its_history_is_an_edit(
        self, agents: sa.Connection, seeds: None
    ) -> None:
        self._agent(agents, "assistant", ("Old.", "seed"))
        agents.exec_driver_sql("UPDATE agent SET system_prompt = 'By hand.'")

        run_data_after(agents, AGENT_PROMPTS_MIGRATION.data_body)

        assert dict(rows(agents, self.PROMPTS)) == {"assistant": "By hand."}

    def test_a_row_older_than_prompt_history_is_kept_and_said(
        self,
        agents: sa.Connection,
        seeds: None,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        agents.exec_driver_sql(
            "INSERT INTO agent (slug, system_prompt) VALUES ('assistant', 'Old.')"
        )

        run_data_after(agents, AGENT_PROMPTS_MIGRATION.data_body)

        assert dict(rows(agents, self.PROMPTS)) == {"assistant": "Old."}
        assert "assistant: its prompt has no history" in capsys.readouterr().out

    def test_a_new_project_never_asks_the_app(self, agents: sa.Connection) -> None:
        run_data_after(agents, AGENT_PROMPTS_MIGRATION.data_body)

        assert dict(rows(agents, self.PROMPTS)) == {}


def _table(conn: sa.Connection, name: str, *, rows: int = 0) -> None:
    conn.exec_driver_sql(f"CREATE TABLE {name} (key VARCHAR PRIMARY KEY)")
    for row in range(rows):
        conn.exec_driver_sql(f"INSERT INTO {name} (key) VALUES ('{row}')")


class TestSeededTables:
    """A table the app seeds (``seeded_on_create``) that a revision made
    starts with its seeds: ``op.create_table`` fires no ``after_create``."""

    def test_each_empty_one_takes_its_seeds_in_the_apps_order(
        self, conn: sa.Connection, register: Register
    ) -> None:
        """Only an empty one: a row removed stays removed through every
        later revision. A table pointing at another's rows is registered
        after it, so it is seeded after it."""
        for name in ("voice_pace", "voice_style", "answer_length"):
            _table(conn, name)
        _table(conn, "voice_line", rows=1)
        seeded = register("voice_pace", "voice_style", "voice_line", "answer_length")

        run_data_after(conn, AI_MIGRATION.data_after)

        assert seeded == ["voice_pace", "voice_style", "answer_length"]

    def test_a_table_not_made_yet_waits_for_its_revision(
        self, conn: sa.Connection, register: Register
    ) -> None:
        _table(conn, "answer_length")
        seeded = register("voice_line", "answer_length")

        run_data_after(conn, AI_MIGRATION.data_after)

        assert seeded == ["answer_length"]

    def test_with_no_empty_table_the_app_is_never_asked(
        self, conn: sa.Connection
    ) -> None:
        _table(conn, "answer_length", rows=1)

        run_data_after(conn, AI_MIGRATION.data_after)

    def test_the_voice_revision_seeds_its_tables(
        self, conn: sa.Connection, register: Register
    ) -> None:
        _voice_tables(conn)
        _table(conn, "voice_line")
        seeded = register("voice_line")

        run_data_after(conn, VOICE_MIGRATION.data_after)

        assert seeded == ["voice_line"]


def _voice_tables(conn: sa.Connection) -> None:
    """The tables the voice revision's data reads, as a fresh database has
    them."""
    conn.exec_driver_sql(
        "CREATE TABLE voice_profile (id INTEGER PRIMARY KEY, "
        "name VARCHAR NOT NULL DEFAULT 'Her', is_active BOOLEAN NOT NULL DEFAULT 0, "
        "tts_provider VARCHAR NOT NULL DEFAULT 'openai', tts_model VARCHAR, "
        "voice VARCHAR NOT NULL DEFAULT '', style VARCHAR, "
        "pace VARCHAR, energy VARCHAR, emotion VARCHAR, accent VARCHAR, "
        "writes VARCHAR, extra VARCHAR)"
    )
    conn.exec_driver_sql(
        "CREATE TABLE voice_clip (id INTEGER PRIMARY KEY, name VARCHAR NOT NULL, "
        "key VARCHAR NOT NULL, words VARCHAR NOT NULL, source VARCHAR NOT NULL, "
        "created_at DATETIME NOT NULL)"
    )
    conn.exec_driver_sql("CREATE TABLE voice_pronunciation (id INTEGER PRIMARY KEY)")
    conn.exec_driver_sql("CREATE TABLE call_setup (id INTEGER PRIMARY KEY)")
    conn.exec_driver_sql("CREATE TABLE llm_org (id INTEGER PRIMARY KEY, slug VARCHAR)")
    conn.exec_driver_sql(
        "CREATE TABLE large_language_model (id INTEGER PRIMARY KEY, "
        "model_id VARCHAR NOT NULL, mode VARCHAR NOT NULL DEFAULT 'chat', "
        "served_by_org_id INTEGER)"
    )
    conn.exec_driver_sql(
        "CREATE TABLE live_engine (id INTEGER PRIMARY KEY, llm_id INTEGER, "
        "voice_instructions VARCHAR, steers JSON NOT NULL DEFAULT '[]')"
    )


def _engines(monkeypatch: pytest.MonkeyPatch, **attrs: object) -> None:
    """The live engines' module and the voice catalog, as the steers
    backfill and the GPT-Live manners read them."""
    stub_module(
        "app.services.ai.domains.voice.live_engines",
        monkeypatch,
        GEMINI_LIVE=["tone", "accent", "locale"],
        **attrs,
    )
    stub_module(
        "app.services.ai.domains.voice.catalog",
        monkeypatch,
        OPENAI_STEERS=["accent", "speed", "tone"],
    )


class TestGptLiveVoice:
    MANNERS = "Hand off what you cannot answer."

    @pytest.fixture
    def engines(
        self, conn: sa.Connection, monkeypatch: pytest.MonkeyPatch, register: Register
    ) -> Callable[[str | None], None]:
        _engines(
            monkeypatch,
            GPT_LIVE_MANNERS=self.MANNERS,
            is_gpt_live=lambda model: model.startswith("gpt-live"),
        )
        _voice_tables(conn)
        conn.exec_driver_sql(
            "INSERT INTO large_language_model (id, model_id) VALUES "
            "(1, 'gpt-live-1'), (2, 'gemini-3.8-live')"
        )

        def told(manners: str | None) -> None:
            conn.execute(
                sa.text(
                    "INSERT INTO live_engine (id, llm_id, voice_instructions) "
                    "VALUES (1, 1, :told), (2, 2, NULL)"
                ),
                {"told": manners},
            )

        return told

    # Once any engine holds manners, the rows are theirs: an edit stays.
    @pytest.mark.parametrize(
        ("told", "holds"),
        [(None, {1: MANNERS, 2: None}), ("Mine.", {1: "Mine.", 2: None})],
    )
    def test_only_gpt_lives_engine_is_told_its_manners_once(
        self,
        conn: sa.Connection,
        engines: Callable[[str | None], None],
        told: str | None,
        holds: dict[int, str | None],
    ) -> None:
        engines(told)

        run_data_after(conn, VOICE_MIGRATION.data_after)

        assert (
            dict(rows(conn, "SELECT id, voice_instructions FROM live_engine")) == holds
        )


class _Delivery(BaseModel):
    """The choices, as ``domains/voice/delivery.Delivery`` holds them."""

    style: str | None = None
    pace: str = "natural"
    energy: str = "medium"
    emotion: str = "neutral"
    accent: str = "none"
    writes: str = "either"
    extra: str | None = None

    @model_validator(mode="after")
    def _on_offer(self) -> Self:
        if self.style == "gone":
            raise ValueError("No style called gone")
        return self


def _compose(delivery: _Delivery, accent: bool = True) -> str:
    said = f"Pacing: {delivery.pace}."
    return f"{said} Accent: {delivery.accent}." if accent else said


class TestDeliveryCarryOver:
    """A profile's choices move from a JSON blob and the text they made to
    keys into the choice rows; text written by hand stays as ``extra``."""

    def test_choices_carry_over_and_text_by_hand_is_kept(
        self, conn: sa.Connection, monkeypatch: pytest.MonkeyPatch, register: Register
    ) -> None:
        stub_module(
            "app.services.ai.domains.voice.delivery",
            monkeypatch,
            Delivery=_Delivery,
            compose=_compose,
        )
        _voice_tables(conn)
        conn.exec_driver_sql(
            "ALTER TABLE voice_profile ADD COLUMN tts_instructions VARCHAR"
        )
        conn.exec_driver_sql("ALTER TABLE voice_profile ADD COLUMN tts_delivery JSON")
        slow = _Delivery(pace="slow", accent="british")
        conn.execute(
            sa.text(
                "INSERT INTO voice_profile (id, tts_instructions, tts_delivery) "
                "VALUES (1, :made, :slow), (2, 'Speak like a lighthouse.', NULL), "
                "(3, 'Edited after.', :slow), (4, 'Gone.', :gone)"
            ),
            {
                "made": _compose(slow),
                "slow": slow.model_dump_json(),
                "gone": '{"style": "gone"}',
            },
        )

        run_data_after(conn, VOICE_MIGRATION.data_after)

        moved = "SELECT id, pace, accent, extra FROM voice_profile ORDER BY id"
        assert rows(conn, moved) == [
            (1, "slow", "british", None),
            (2, None, None, "Speak like a lighthouse."),
            (3, None, None, "Edited after."),
            (4, None, None, "Gone."),
        ]
        held = columns(conn, "voice_profile")
        assert not {"tts_instructions", "tts_delivery"} & held

    def test_a_moved_database_never_asks_the_app(
        self, conn: sa.Connection, register: Register
    ) -> None:
        """No old columns, no import: the revision runs with any app."""
        _voice_tables(conn)
        conn.exec_driver_sql(
            "INSERT INTO voice_profile (id, extra) VALUES (1, 'Mine.')"
        )

        run_data_after(conn, VOICE_MIGRATION.data_after)

        assert rows(conn, "SELECT extra FROM voice_profile") == [("Mine.",)]


class TestLiveEngineSteers:
    """What a live engine's voice steers is its row: a realtime engine
    already there takes its vendor's list, a chain none."""

    @pytest.fixture
    def engines(
        self, conn: sa.Connection, monkeypatch: pytest.MonkeyPatch, register: Register
    ) -> Callable[[str], None]:
        _engines(monkeypatch)
        _voice_tables(conn)
        conn.exec_driver_sql(
            "INSERT INTO llm_org (id, slug) VALUES (1, 'openai'), (2, 'google'), "
            "(3, 'ollama')"
        )
        conn.exec_driver_sql(
            "INSERT INTO large_language_model (id, model_id, mode, served_by_org_id) "
            "VALUES (1, 'gpt-realtime-2.1', 'realtime', 1), "
            "(2, 'gemini-3.8-live', 'realtime', 2), (3, 'qwen3.8:27b', 'chat', 3)"
        )

        def steering(first: str) -> None:
            conn.execute(
                sa.text(
                    "INSERT INTO live_engine (id, llm_id, voice_instructions, steers) "
                    "VALUES (1, 1, 'Told.', :steers), (2, 2, NULL, '[]'), "
                    "(3, 3, NULL, '[]')"
                ),
                {"steers": first},
            )

        return steering

    # Once any engine says what it steers, an edit stays.
    @pytest.mark.parametrize(
        ("first", "steers"),
        [
            (
                "[]",
                {
                    1: ["accent", "speed", "tone"],
                    2: ["tone", "accent", "locale"],
                    3: [],
                },
            ),
            ('["tone"]', {1: ["tone"], 2: [], 3: []}),
        ],
    )
    def test_each_realtime_engine_takes_its_vendors_once(
        self,
        conn: sa.Connection,
        engines: Callable[[str], None],
        first: str,
        steers: dict[int, list[str]],
    ) -> None:
        engines(first)

        run_data_after(conn, VOICE_MIGRATION.data_after)

        held = rows(conn, "SELECT id, steers FROM live_engine")
        assert {engine: json.loads(said) for engine, said in held} == steers


class TestOneVoice:
    """A profile held a voice per engine and the call setup chose what spoke
    them all; what speaks her is now the profile's, with one voice, and her
    on another engine is another profile."""

    @pytest.fixture
    def held(self, conn: sa.Connection, register: Register) -> None:
        """A database from before: voices per engine on each profile, the
        engine and model on the call setup, and the profile's new columns
        as the generated revision adds them (its model defaults)."""
        _voice_tables(conn)
        conn.exec_driver_sql("ALTER TABLE voice_profile ADD COLUMN voices JSON")
        conn.exec_driver_sql("ALTER TABLE call_setup ADD COLUMN tts_provider VARCHAR")
        conn.exec_driver_sql("ALTER TABLE call_setup ADD COLUMN tts_model VARCHAR")
        conn.exec_driver_sql(
            "INSERT INTO call_setup (id, tts_provider, tts_model) "
            "VALUES (1, 'local_server', 'kokoro')"
        )
        conn.execute(
            sa.text(
                "INSERT INTO voice_profile (id, name, is_active, voices, style) "
                "VALUES (1, 'Her', 1, :her, 'warm'), (2, 'Plain', 0, :plain, NULL), "
                "(3, 'Bare', 0, '{}', NULL)"
            ),
            {
                "her": json.dumps(
                    {"local_server": "local_server:bf_lily", "openai": "marin"}
                ),
                "plain": json.dumps({"gemini": "Puck"}),
            },
        )

    PROFILES = (
        "SELECT name, is_active, tts_provider, tts_model, voice, style "
        "FROM voice_profile ORDER BY id"
    )

    def test_each_profile_speaks_one_voice_and_the_rest_are_profiles(
        self, conn: sa.Connection, held: None
    ) -> None:
        for _ in range(2):
            run_data_after(conn, VOICE_MIGRATION.data_after)

        assert rows(conn, self.PROFILES) == [
            ("Her", 1, "local_server", "kokoro", "local_server:bf_lily", "warm"),
            ("Plain", 0, "gemini", None, "Puck", None),
            ("Bare", 0, "local_server", "kokoro", "local_server:af_heart", None),
            ("Her (OpenAI)", 0, "openai", None, "marin", "warm"),
        ]
        assert "voices" not in columns(conn, "voice_profile")
        assert not {"tts_provider", "tts_model"} & columns(conn, "call_setup")

    def test_an_older_profile_keeps_its_engine_and_names_its_voice(
        self, conn: sa.Connection, register: Register
    ) -> None:
        """From before the call setup: each profile ran its own engine and
        model with one ``tts_voice`` (or none); it keeps them, the run half
        moves to the setup, and a voice it never had is its engine's."""
        _voice_tables(conn)
        run = (
            "stt_provider VARCHAR",
            "stt_model VARCHAR",
            "reply VARCHAR",
            "working_sound VARCHAR",
            "live_idle_seconds INTEGER",
            "live_engine VARCHAR",
            "updated_at DATETIME",
        )
        conn.exec_driver_sql("ALTER TABLE voice_profile ADD COLUMN tts_voice VARCHAR")
        for table in ("voice_profile", "call_setup"):
            for column in run:
                conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {column}")
        conn.exec_driver_sql("ALTER TABLE voice_pronunciation ADD COLUMN ipa VARCHAR")
        conn.exec_driver_sql(
            "INSERT INTO voice_profile (id, name, is_active, tts_provider, "
            "tts_model, tts_voice, reply) VALUES "
            "(1, 'Her', 1, 'local_server', 'kokoro', 'local_server:bf_lily', 'ask'), "
            "(2, 'Plain', 0, 'gemini', NULL, NULL, 'ask')"
        )

        run_data_after(conn, VOICE_MIGRATION.data_after)

        assert rows(conn, self.PROFILES) == [
            ("Her", 1, "local_server", "kokoro", "local_server:bf_lily", None),
            ("Plain", 0, "gemini", None, "Kore", None),
        ]
        assert rows(conn, "SELECT reply FROM call_setup") == [("ask",)]
        assert not {"tts_voice", "reply"} & columns(conn, "voice_profile")


def test_profiles_on_one_audio_share_one_clip(
    conn: sa.Connection, register: Register
) -> None:
    """A saved clone's clip lived in its voice id; each is now a row, and a
    profile on one speaks the clip of the same audio."""
    _voice_tables(conn)
    conn.exec_driver_sql(
        "INSERT INTO voice_profile (id, name, tts_provider, voice) VALUES "
        "(1, 'Her', 'mlx_audio', 'mlx_audio:cloned:local_server:bf_lily@k1'), "
        "(2, 'Twin', 'mlx_audio', 'mlx_audio:cloned:local_server:bf_lily@k1'), "
        "(3, 'Plain', 'openai', 'marin')"
    )

    for _ in range(2):
        run_data_after(conn, VOICE_MIGRATION.data_after)

    assert rows(conn, "SELECT id, name, key, source FROM voice_clip") == [
        (1, "bf_lily", "k1", "local_server:bf_lily")
    ]
    assert rows(conn, "SELECT voice FROM voice_profile ORDER BY id") == [
        ("mlx_audio:clip:1",),
        ("mlx_audio:clip:1",),
        ("marin",),
    ]


class TestVoiceWritesCurrency:
    """``voice_writes`` rows seeded with the old currency line take the new
    wording once; a row somebody edited is kept untouched."""

    NOW = {"either": None, "american": "New American.", "british": "New British."}
    BEFORE = {
        "either": None,
        "american": LEGACY_VOICE_WRITES_WORDING.format("American"),
        "british": LEGACY_VOICE_WRITES_WORDING.format("British"),
    }

    def _after(
        self, conn: sa.Connection, held: dict[str, str | None]
    ) -> dict[str, str | None]:
        conn.exec_driver_sql(
            "CREATE TABLE voice_writes (key VARCHAR PRIMARY KEY, text VARCHAR)"
        )
        conn.exec_driver_sql("INSERT INTO voice_writes VALUES (?, ?)", [*held.items()])
        run_data_after(conn, VOICE_WRITES_CURRENCY_MIGRATION.data_body)
        return dict(rows(conn, "SELECT key, text FROM voice_writes"))

    @pytest.mark.parametrize("mine", [{}, {"british": "Custom wording."}])
    def test_seeded_rows_take_the_new_wording_and_edited_rows_stay(
        self,
        conn: sa.Connection,
        monkeypatch: pytest.MonkeyPatch,
        mine: dict[str, str | None],
    ) -> None:
        stub_module(
            "app.services.ai.domains.voice.delivery",
            monkeypatch,
            SEEDED_DIALS={"writes": self.NOW},
        )
        assert self._after(conn, self.BEFORE | mine) == self.NOW | mine

    def test_with_no_legacy_rows_the_app_is_never_asked(
        self, conn: sa.Connection
    ) -> None:
        assert self._after(conn, self.NOW) == self.NOW

    def test_without_the_table_it_is_a_no_op(self, conn: sa.Connection) -> None:
        run_data_after(conn, VOICE_WRITES_CURRENCY_MIGRATION.data_body)
