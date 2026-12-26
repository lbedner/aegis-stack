"""Seeded text has one home, its row: what the revisions do once to put it
there, and never again.

A ``data_after`` runs again with every later revision of its group, so each
fill is guarded by what the rows already hold. The app's own modules (the
seeds' home, the seeded tables' registry) are stood in for here: the
framework's tests run with no app.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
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
from tests.core._data_after import run_data_after, stub_module

Register = Callable[..., list[str]]


@pytest.fixture
def conn() -> Iterator[sa.Connection]:
    with sa.create_engine("sqlite://").begin() as connection:
        yield connection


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

    def _prompts(self, conn: sa.Connection) -> dict[str, str]:
        rows = conn.exec_driver_sql("SELECT slug, system_prompt FROM agent")
        return dict(rows.tuples().all())

    def _count(self, conn: sa.Connection, table: str) -> int:
        return conn.exec_driver_sql(f"SELECT COUNT(*) FROM {table}").scalar() or 0

    def test_it_takes_the_words_its_code_has_now_once(
        self, agents: sa.Connection, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        stub_module(
            "app.services.ai.fixtures",
            monkeypatch,
            agent_definitions=lambda: self.SEEDS,
        )
        self._agent(agents, "assistant", ("Old.", "seed"))
        self._agent(agents, "finance-assistant", ("Old.", "seed"))
        self._agent(agents, "analyst", ("Old.", "seed"), ("Mine.", "cli"))
        self._agent(agents, "theirs", ("Theirs.", "seed"))  # no seed of ours
        self._agent(agents, "notes", ("Old.", "seed"))

        for _ in range(2):
            run_data_after(agents, AGENT_PROMPTS_MIGRATION.data_body)

        assert self._prompts(agents) == {
            "assistant": "New.",
            "finance-assistant": "New too.",
            "analyst": "Mine.",
            "theirs": "Theirs.",
            "notes": "New as well.",
        }
        assert self._count(agents, "agent_prompt_change") == 9  # three moves told
        assert self._count(agents, "agent_tool") == 1  # one chart, new to it, once

    def test_a_row_changed_with_no_word_in_its_history_is_an_edit(
        self, agents: sa.Connection, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        stub_module(
            "app.services.ai.fixtures",
            monkeypatch,
            agent_definitions=lambda: self.SEEDS,
        )
        self._agent(agents, "assistant", ("Old.", "seed"))
        agents.exec_driver_sql("UPDATE agent SET system_prompt = 'By hand.'")

        run_data_after(agents, AGENT_PROMPTS_MIGRATION.data_body)

        assert self._prompts(agents) == {"assistant": "By hand."}

    def test_a_row_older_than_prompt_history_is_kept_and_said(
        self,
        agents: sa.Connection,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        stub_module(
            "app.services.ai.fixtures",
            monkeypatch,
            agent_definitions=lambda: self.SEEDS,
        )
        agents.exec_driver_sql(
            "INSERT INTO agent (slug, system_prompt) VALUES ('assistant', 'Old.')"
        )

        run_data_after(agents, AGENT_PROMPTS_MIGRATION.data_body)

        assert self._prompts(agents) == {"assistant": "Old."}
        assert "assistant: its prompt has no history" in capsys.readouterr().out

    def test_a_new_project_never_asks_the_app(
        self, conn: sa.Connection, agents: sa.Connection
    ) -> None:
        run_data_after(agents, AGENT_PROMPTS_MIGRATION.data_body)

        assert self._prompts(agents) == {}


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

    def _told(self, conn: sa.Connection) -> dict[int, str | None]:
        rows = conn.exec_driver_sql("SELECT id, voice_instructions FROM live_engine")
        return dict(rows.tuples().all())

    def test_only_gpt_lives_engine_is_told_its_manners(
        self, conn: sa.Connection, engines: Callable[[str | None], None]
    ) -> None:
        engines(None)

        run_data_after(conn, VOICE_MIGRATION.data_after)

        assert self._told(conn) == {1: self.MANNERS, 2: None}

    def test_a_later_revision_never_puts_them_back(
        self, conn: sa.Connection, engines: Callable[[str | None], None]
    ) -> None:
        """Once any engine holds manners, the rows are theirs: an edit stays."""
        engines("Mine.")

        run_data_after(conn, VOICE_MIGRATION.data_after)

        assert self._told(conn) == {1: "Mine.", 2: None}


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

        rows = conn.exec_driver_sql(
            "SELECT id, pace, accent, extra FROM voice_profile ORDER BY id"
        ).all()
        assert [tuple(row) for row in rows] == [
            (1, "slow", "british", None),
            (2, None, None, "Speak like a lighthouse."),
            (3, None, None, "Edited after."),
            (4, None, None, "Gone."),
        ]
        columns = {c["name"] for c in sa.inspect(conn).get_columns("voice_profile")}
        assert not {"tts_instructions", "tts_delivery"} & columns

    def test_a_moved_database_never_asks_the_app(
        self, conn: sa.Connection, register: Register
    ) -> None:
        """No old columns, no import: the revision runs with any app."""
        _voice_tables(conn)
        conn.exec_driver_sql(
            "INSERT INTO voice_profile (id, extra) VALUES (1, 'Mine.')"
        )

        run_data_after(conn, VOICE_MIGRATION.data_after)

        assert conn.exec_driver_sql("SELECT extra FROM voice_profile").scalar() == (
            "Mine."
        )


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

    def _steers(self, conn: sa.Connection) -> dict[int, list[str]]:
        rows = conn.exec_driver_sql("SELECT id, steers FROM live_engine")
        return {engine: json.loads(steers) for engine, steers in rows.all()}

    def test_each_realtime_engine_takes_its_vendors(
        self, conn: sa.Connection, engines: Callable[[str], None]
    ) -> None:
        engines("[]")

        run_data_after(conn, VOICE_MIGRATION.data_after)

        assert self._steers(conn) == {
            1: ["accent", "speed", "tone"],
            2: ["tone", "accent", "locale"],
            3: [],
        }

    def test_a_later_revision_leaves_the_rows_alone(
        self, conn: sa.Connection, engines: Callable[[str], None]
    ) -> None:
        """Once any engine says what it steers, an edit stays."""
        engines('["tone"]')

        run_data_after(conn, VOICE_MIGRATION.data_after)

        assert self._steers(conn) == {1: ["tone"], 2: [], 3: []}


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

    def _profiles(self, conn: sa.Connection) -> list[tuple[object, ...]]:
        rows = conn.exec_driver_sql(
            "SELECT name, is_active, tts_provider, tts_model, voice, style "
            "FROM voice_profile ORDER BY id"
        )
        return [tuple(row) for row in rows.all()]

    def test_each_profile_speaks_one_voice_and_the_rest_are_profiles(
        self, conn: sa.Connection, held: None
    ) -> None:
        run_data_after(conn, VOICE_MIGRATION.data_after)

        assert self._profiles(conn) == [
            ("Her", 1, "local_server", "kokoro", "local_server:bf_lily", "warm"),
            ("Plain", 0, "gemini", None, "Puck", None),
            ("Bare", 0, "local_server", "kokoro", "local_server:af_heart", None),
            ("Her (OpenAI)", 0, "openai", None, "marin", "warm"),
        ]
        profile = {c["name"] for c in sa.inspect(conn).get_columns("voice_profile")}
        setup = {c["name"] for c in sa.inspect(conn).get_columns("call_setup")}
        assert "voices" not in profile
        assert not {"tts_provider", "tts_model"} & setup

    def test_a_later_revision_leaves_the_profiles_alone(
        self, conn: sa.Connection, held: None
    ) -> None:
        run_data_after(conn, VOICE_MIGRATION.data_after)
        moved = self._profiles(conn)

        run_data_after(conn, VOICE_MIGRATION.data_after)

        assert self._profiles(conn) == moved

    def test_an_older_profile_keeps_its_engine_and_names_its_voice(
        self, conn: sa.Connection, register: Register
    ) -> None:
        """From before the call setup: each profile ran its own engine and
        model with one ``tts_voice`` (or none); it keeps them, the run half
        moves to the setup, and a voice it never had is its engine's."""
        _voice_tables(conn)
        for column in (
            "tts_voice VARCHAR",
            "stt_provider VARCHAR",
            "stt_model VARCHAR",
            "reply VARCHAR",
            "working_sound VARCHAR",
            "live_idle_seconds INTEGER",
            "live_engine VARCHAR",
            "updated_at DATETIME",
        ):
            conn.exec_driver_sql(f"ALTER TABLE voice_profile ADD COLUMN {column}")
        for column in (
            "stt_provider VARCHAR",
            "stt_model VARCHAR",
            "reply VARCHAR",
            "working_sound VARCHAR",
            "live_idle_seconds INTEGER",
            "live_engine VARCHAR",
            "updated_at DATETIME",
        ):
            conn.exec_driver_sql(f"ALTER TABLE call_setup ADD COLUMN {column}")
        conn.exec_driver_sql("ALTER TABLE voice_pronunciation ADD COLUMN ipa VARCHAR")
        conn.exec_driver_sql(
            "INSERT INTO voice_profile (id, name, is_active, tts_provider, "
            "tts_model, tts_voice, reply) VALUES "
            "(1, 'Her', 1, 'local_server', 'kokoro', 'local_server:bf_lily', 'ask'), "
            "(2, 'Plain', 0, 'gemini', NULL, NULL, 'ask')"
        )

        run_data_after(conn, VOICE_MIGRATION.data_after)

        assert self._profiles(conn) == [
            ("Her", 1, "local_server", "kokoro", "local_server:bf_lily", None),
            ("Plain", 0, "gemini", None, "Kore", None),
        ]
        assert conn.exec_driver_sql("SELECT reply FROM call_setup").all() == [("ask",)]
        profile = {c["name"] for c in sa.inspect(conn).get_columns("voice_profile")}
        assert not {"tts_voice", "reply"} & profile


class TestClonesToClips:
    """A saved clone's clip lived in its voice id; each is now a row, and a
    profile on one speaks the clip of the same audio."""

    @pytest.fixture
    def held(self, conn: sa.Connection, register: Register) -> None:
        _voice_tables(conn)
        conn.exec_driver_sql(
            "INSERT INTO voice_profile (id, name, tts_provider, voice) VALUES "
            "(1, 'Her', 'mlx_audio', 'mlx_audio:cloned:local_server:bf_lily@k1'), "
            "(2, 'Twin', 'mlx_audio', 'mlx_audio:cloned:local_server:bf_lily@k1'), "
            "(3, 'Plain', 'openai', 'marin')"
        )

    def _state(self, conn: sa.Connection) -> tuple[list[tuple[object, ...]], ...]:
        profiles = conn.exec_driver_sql("SELECT voice FROM voice_profile ORDER BY id")
        clips = conn.exec_driver_sql("SELECT id, name, key, source FROM voice_clip")
        return [tuple(r) for r in profiles.all()], [tuple(r) for r in clips.all()]

    def test_profiles_on_one_audio_share_one_clip(
        self, conn: sa.Connection, held: None
    ) -> None:
        run_data_after(conn, VOICE_MIGRATION.data_after)

        profiles, clips = self._state(conn)
        assert clips == [(1, "bf_lily", "k1", "local_server:bf_lily")]
        assert profiles == [("mlx_audio:clip:1",), ("mlx_audio:clip:1",), ("marin",)]

    def test_a_later_revision_leaves_the_clips_alone(
        self, conn: sa.Connection, held: None
    ) -> None:
        run_data_after(conn, VOICE_MIGRATION.data_after)
        moved = self._state(conn)

        run_data_after(conn, VOICE_MIGRATION.data_after)

        assert self._state(conn) == moved


class TestVoiceWritesCurrency:
    """``voice_writes`` rows seeded with the old currency line take the new
    wording once; a row somebody edited is kept untouched."""

    NEW_AMERICAN = (
        "## HOW YOU WORD THINGS\n\nUse American English: American vocabulary, "
        "idiom and spelling, the way a person there says it. Money stays in "
        'its own currency: dollars are said as dollars, "nineteen dollars '
        'twenty", never as pounds.'
    )
    NEW_BRITISH = (
        "## HOW YOU WORD THINGS\n\nUse British English: British vocabulary, "
        "idiom and spelling, the way a person there says it. Money stays in "
        'its own currency: dollars are said as dollars, "nineteen dollars '
        'twenty", never as pounds.'
    )

    def _writes(self, conn: sa.Connection) -> None:
        conn.exec_driver_sql(
            "CREATE TABLE voice_writes (key VARCHAR PRIMARY KEY, "
            "text VARCHAR, sort_order INTEGER NOT NULL DEFAULT 0)"
        )

    def _rows(self, conn: sa.Connection) -> dict[str, str | None]:
        rows = conn.exec_driver_sql("SELECT key, text FROM voice_writes")
        return dict(rows.tuples().all())

    def test_seeded_rows_take_the_new_wording_and_edited_rows_stay(
        self, conn: sa.Connection, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        stub_module(
            "app.services.ai.domains.voice.delivery",
            monkeypatch,
            SEEDED_DIALS={
                "writes": {
                    "either": None,
                    "american": self.NEW_AMERICAN,
                    "british": self.NEW_BRITISH,
                }
            },
        )
        self._writes(conn)
        conn.execute(
            sa.text(
                "INSERT INTO voice_writes (key, text, sort_order) VALUES "
                "('either', NULL, 0), "
                "('american', :old_us, 1), "
                "('british', 'Custom British wording.', 2)"
            ),
            {"old_us": LEGACY_VOICE_WRITES_WORDING.format("American")},
        )

        run_data_after(conn, VOICE_WRITES_CURRENCY_MIGRATION.data_body)

        assert self._rows(conn) == {
            "either": None,
            "american": self.NEW_AMERICAN,
            "british": "Custom British wording.",
        }

    def test_both_seeded_varieties_update_when_unedited(
        self, conn: sa.Connection, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        stub_module(
            "app.services.ai.domains.voice.delivery",
            monkeypatch,
            SEEDED_DIALS={
                "writes": {
                    "either": None,
                    "american": self.NEW_AMERICAN,
                    "british": self.NEW_BRITISH,
                }
            },
        )
        self._writes(conn)
        conn.execute(
            sa.text(
                "INSERT INTO voice_writes (key, text, sort_order) VALUES "
                "('american', :old_us, 1), ('british', :old_uk, 2)"
            ),
            {
                "old_us": LEGACY_VOICE_WRITES_WORDING.format("American"),
                "old_uk": LEGACY_VOICE_WRITES_WORDING.format("British"),
            },
        )

        run_data_after(conn, VOICE_WRITES_CURRENCY_MIGRATION.data_body)

        assert self._rows(conn) == {
            "american": self.NEW_AMERICAN,
            "british": self.NEW_BRITISH,
        }

    def test_with_no_legacy_rows_the_app_is_never_asked(
        self, conn: sa.Connection
    ) -> None:
        self._writes(conn)
        conn.execute(
            sa.text(
                "INSERT INTO voice_writes (key, text, sort_order) VALUES "
                "('british', :already, 2)"
            ),
            {"already": self.NEW_BRITISH},
        )

        run_data_after(conn, VOICE_WRITES_CURRENCY_MIGRATION.data_body)

        assert self._rows(conn) == {"british": self.NEW_BRITISH}

    def test_without_the_table_it_is_a_no_op(self, conn: sa.Connection) -> None:
        run_data_after(conn, VOICE_WRITES_CURRENCY_MIGRATION.data_body)
