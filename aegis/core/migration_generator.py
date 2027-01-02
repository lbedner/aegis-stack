"""Revision generation for services that own tables.

A revision's contents come from the project's SQLModel classes, never from
a declaration here: ``generate_revisions`` runs the generated project's own
``app/cli/migrate_gen.py`` in its venv, which replays the existing revisions
onto a scratch database, autogenerates the difference against
``SQLModel.metadata``, and writes one revision per service. So a column is
declared in exactly one place - the model - and ``aegis init`` and
``aegis add`` produce the same schema as ``create_all``.

What stays here is what models cannot express: which services need a
revision at all (``get_services_needing_migrations``), the alembic tree a
project needs before it can hold one (``bootstrap_alembic``), and per
service a ``ServiceMigrationSpec`` naming the revision, its Postgres schema,
the object that proves it ran, and any mandatory data statement.

Usage:
    # During aegis init / update
    generate_revisions(project_path, get_services_needing_migrations(answers))

    # During aegis add
    if not service_has_migration(project_path, "ai"):
        generate_migration(project_path, "ai")
"""

import re
import subprocess
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from jinja2 import Environment, TemplateNotFound

from ..cli import brand
from ..constants import (
    AnswerKeys,
    AuthLevels,
)
from ..i18n import t
from .component_files import AI_PERSISTENCE, SCHEDULER_PERSISTENCE, group_on
from .template_cleanup import project_env, ruff_fix_files


@dataclass
class ServiceMigrationSpec:
    """What a service's revision is called, and what cannot be derived.

    The revision body comes from the SQLModel classes; this names the
    revision, the Postgres schema its tables live in, the object that
    proves it ran, and any data statement the models cannot express.
    """

    service_name: str
    description: str
    # Postgres schema all of this spec's tables live in. None keeps them
    # in the default schema (``public``) and renders byte-identically to
    # pre-schema migrations. Schemas are Postgres-only: SQLite ignores
    # this (it has no CREATE SCHEMA) and keeps every table in one DB.
    schema: str | None = None
    # Proof this migration already ran, for the startup hook that
    # re-adopts a persisted database by stamping instead of replaying
    # DDL. ``("table", name)``, ``("column", table, col)``,
    # ``("foreign_key", table, col)``, or ``("row", table, where)`` for a
    # data-only revision (data_sql). A migration without one opts out
    # of that recovery, so every shipped migration should carry it;
    # in-tree services declare theirs in ``migration_signatures.py``.
    stamp_signature: tuple[str, ...] | None = None
    # Raw statements run after the DDL in ``upgrade()``, for the rare data
    # a schema change makes mandatory (a row a new FK points at). Each
    # must be idempotent: ``aegis update`` can deliver a migration to a
    # database that already holds the row. Not reversed in ``downgrade``,
    # except by ``undo_sql``.
    data_sql: list[str] = field(default_factory=list)
    # What ``downgrade()`` runs in a revision of only ``data_sql``: for one
    # that takes away something an earlier revision's downgrade drops.
    undo_sql: list[str] = field(default_factory=list)
    # Same job as ``data_sql`` but written as the body of ``upgrade()``
    # instead of one statement, for data whose SHAPE depends on the
    # database it lands in. The sentinel owner row is the case: the
    # column list it must name differs by auth level, and one service's
    # migration has no business knowing another's answers, so it asks
    # the database instead. Mutually exclusive with ``data_sql``.
    data_body: str = ""
    # A raw ``upgrade()`` body that runs LAST, after the DDL, for data that
    # needs the tables this same revision creates: rows carried over from a
    # table the models moved away from. Placed only in the service's own
    # generated revision, so it shares the stamp signature that revision
    # declares about itself. Must tolerate an empty database (``migrate_gen``
    # replays every revision onto one).
    data_after: str = ""
    # Tables emptied BEFORE this service's DDL runs. Declared rather than
    # written as SQL because two places need it: the revision gets a DELETE
    # at the top of ``upgrade()``, and the generator is told the table will
    # be empty so a required column with nothing to backfill is still safe
    # to add to it. Only for derived rows something else can rewrite.
    cleared_tables: list[str] = field(default_factory=list)


# ============================================================================
# Service Migration Definitions
# ============================================================================

# ============================================================================
# Service migration specs
#
# What a revision CONTAINS comes from the models, derived per project by
# ``app/cli/migrate_gen.py``. A spec names the revision, the Postgres schema
# its tables live in, the proof object the startup hook re-adopts it by, and
# any data statement the models cannot express.
# ============================================================================


def _sentinel_owner_insert(user_ref_schema: str | None) -> str:
    """The body of ``upgrade()`` for the finance sentinel owner row.

    ``user.role`` exists only under auth RBAC and is NOT NULL with no
    server default, so an insert that never names it fails outright on an
    org-level stack (``NOT NULL constraint failed: user.role``). Which
    columns to name is therefore a property of the database this revision
    lands in, not of the answers that generated it — and an ``aegis
    update`` that raises the auth level later moves it. So the revision
    asks the table, the way ``cleared_tables`` asks whether a table is
    there, rather than being told at generation time.
    """
    user_table = f'"{user_ref_schema}"."user"' if user_ref_schema else '"user"'
    reflect = (
        f'sa.inspect(op.get_bind()).get_columns("user", schema={user_ref_schema!r})'
        if user_ref_schema
        else 'sa.inspect(op.get_bind()).get_columns("user")'
    )
    return f"""    columns = {{c["name"] for c in {reflect}}}
    role_column = ", role" if "role" in columns else ""
    role_value = ", 'user'" if "role" in columns else ""
    op.execute(
        f'INSERT INTO {user_table} '
        f"(id, email, is_active, is_verified, hashed_password, "
        f"failed_login_attempts, created_at{{role_column}}) "
        # Boolean literals, not 0: Postgres refuses an integer in a boolean
        # column and SQLite accepts FALSE (3.23+), so one serves both.
        f"SELECT 0, 'standalone@finance.local', FALSE, FALSE, '!', 0, "
        f"CURRENT_TIMESTAMP{{role_value}} "
        f'WHERE NOT EXISTS (SELECT 1 FROM {user_table} WHERE id = 0)'
    )"""


AUTH_MIGRATION = ServiceMigrationSpec(
    service_name="auth",
    description="Auth service tables",
)

AUTH_RBAC_MIGRATION = ServiceMigrationSpec(
    service_name="auth_rbac",
    description="RBAC role column for user table",
)

ORG_MIGRATION = ServiceMigrationSpec(
    service_name="auth_org",
    description="Organization and membership tables",
)

# A seeded table (``app.core.seed.seeded_on_create``: answer lengths, how
# terms are said, what each delivery choice and each line a voice model is
# told says) starts with its seeds. ``op.create_table`` fires no
# ``after_create``, so a revision seeds each registered table that is
# empty, in the order the app registered them; only an empty one, as this
# runs again with every later revision of the group. The app is asked only
# when some table is empty.
# ponytail: a table emptied by hand is seeded again by the next revision;
# a once-only marker per table if that ever matters.
_SEEDED_TABLES = """
    bind = op.get_bind()
    empty = {
        name
        for name in sa.inspect(bind).get_table_names()
        if not bind.execute(
            sa.select(sa.literal(1)).select_from(sa.table(name)).limit(1)
        ).first()
    }
    if empty:
        from app.core.seed import SEEDED

        for name, seed in SEEDED.items():
            if name in empty:
                seed(bind)"""

AI_MIGRATION = ServiceMigrationSpec(
    service_name="ai",
    description="AI service tables (LLM catalog, usage tracking, conversations)",
    data_after=_SEEDED_TABLES,
    # ``llm_deployment`` and ``llm_price`` are catalog rows, written by the
    # LLM sync and derived from it entirely. When a revision adds a required
    # column they cannot supply (``org_id``, from the vendor-to-org change),
    # the rows that predate it have no value to take, and there is nothing
    # in them worth a mapping migration: clear them and let ``llm sync``
    # write them again. ``llm_usage`` is history and is never touched.
    cleared_tables=["llm_deployment", "llm_price"],
)


def _carry_rows(
    old: str,
    new: str,
    cols: str,
    *,
    schema: str | None = None,
    select: str = "{cols}",
    joined: str = "",
) -> str:
    """The body of ``upgrade()`` moving ``old``'s rows into ``new``, the table
    the models replaced it with, ids included, then dropping ``old``.

    Revisions derived from the models only add, so a renamed table arrives
    as a new one beside the old: this is the rename's data half. ``schema``
    is where ``old`` lives on Postgres (SQLite keeps one file). The
    sequence is moved past the copied ids so the next insert does not
    collide with them. A database that never had ``old`` is left alone.

    A table reshaped on the way (a column replaced by ones read through
    another table) names what fills ``cols`` (``select``, over ``old`` as
    ``o``) and the tables it reads them through (``joined``).
    """
    where = f"{schema!r} if postgres else None" if schema else "None"
    named = f'f"{{schema}}.{old}" if schema else "{old}"' if schema else f'"{old}"'
    return f"""\
    bind = op.get_bind()
    postgres = bind.dialect.name == "postgresql"
    schema = {where}
    inspector = sa.inspect(bind)
    if inspector.has_table("{old}", schema=schema) and inspector.has_table("{new}"):
        old = {named}
        cols = "{cols}"
        op.execute(f"INSERT INTO {new} ({{cols}}) SELECT {select} FROM {{old}}{joined}")
        if postgres:
            op.execute(
                "SELECT setval(pg_get_serial_sequence('{new}', 'id'), "
                "COALESCE((SELECT MAX(id) FROM {new}), 0) + 1, false)"
            )
        op.drop_table("{old}", schema=schema)"""


# Memory modules were renamed context modules: carry the modules over, and
# each agent's list of them, then retire the old names.
_CONTEXT_MODULE_CARRY_OVER = (
    _carry_rows(
        "memory_module",
        "context_module",
        "id, slug, name, description, category, prompt_content, fetch_function, "
        "context_key, supports_days_back, default_days_back, priority, "
        "token_estimate, is_active, created_at, updated_at",
    )
    + """
    inspector = sa.inspect(bind)
    if inspector.has_table("agent") and {"memory_modules", "context_modules"} <= {
        c["name"] for c in inspector.get_columns("agent")
    }:
        op.execute("UPDATE agent SET context_modules = memory_modules")
        with op.batch_alter_table("agent") as batch:
            batch.drop_column("memory_modules")"""
)

# An agent named the model it pins (``model_id``, free text); it now points
# at the catalog's row (``llm_id``), which says who serves it. A name the
# catalog does not list pins nothing: the agent follows the active model.
_AGENT_MODEL_CARRY_OVER = """
    inspector = sa.inspect(bind)
    if (
        inspector.has_table("agent")
        and inspector.has_table("large_language_model")
        and {"model_id", "llm_id"}
        <= {c["name"] for c in inspector.get_columns("agent")}
    ):
        op.execute(
            "UPDATE agent SET llm_id = (SELECT m.id FROM large_language_model m "
            "WHERE m.model_id = agent.model_id) WHERE model_id IS NOT NULL"
        )
        # By name: a project's tests read the drops as written
        # (test_models_write_what_migrations_require).
        with op.batch_alter_table("agent") as batch:
            if "ix_agent_model_id" in {i["name"] for i in inspector.get_indexes("agent")}:
                batch.drop_index("ix_agent_model_id")
            batch.drop_column("model_id")"""

# What a row seeded before the persona moved into it holds: a marker that
# meant "the persona built in code". Such a row takes that persona, once;
# from then on the row is its only home.
LEGACY_SYSTEM_PROMPT = (
    "You are Illiana, an AI assistant for Aegis Stack development. "
    "Help with codebase questions, service connections, FastAPI patterns, "
    "and component configuration. Be precise with file paths and code."
)
_LEGACY_PROMPT_FIX = f"""
    inspector = sa.inspect(bind)
    legacy = {{"legacy": {LEGACY_SYSTEM_PROMPT!r}}}
    if (
        inspector.has_table("agent")
        and "system_prompt" in {{c["name"] for c in inspector.get_columns("agent")}}
        and bind.execute(
            sa.text("SELECT 1 FROM agent WHERE system_prompt = :legacy"), legacy
        ).first()
    ):
        from app.services.ai.domains.chat.prompts import DEFAULT_SYSTEM_PROMPT

        bind.execute(
            sa.text(
                "UPDATE agent SET system_prompt = :persona "
                "WHERE system_prompt = :legacy"
            ),
            {{**legacy, "persona": DEFAULT_SYSTEM_PROMPT}},
        )"""

AGENTS_MIGRATION = ServiceMigrationSpec(
    service_name="ai_agents",
    description="AI agent registry tables (agents, tools, agent-tool links)",
    data_after=_CONTEXT_MODULE_CARRY_OVER
    + _AGENT_MODEL_CARRY_OVER
    + _LEGACY_PROMPT_FIX,
)

# The persona, the finance assistant and each voice agent took one shape
# (``prompts.persona``), which a row seeded before it never reads. A prompt
# nobody has edited (the newest of its history is its seed, and is what the
# row holds) takes the one its code has now, and the chart that prompt tells
# her to draw (the finance assistant's, new to it: a grant taken off any
# other stays off); an edited one is a person's and stays, as does one older
# than prompt history, which cannot say. A revision of its own,
# as no model changed with it: a later reword that must reach installs is
# another. Fixtures are read only when a row is to move, so a fresh project
# and a replay of old revisions never ask the app.
# ponytail: an edited prompt left behind is only logged; mark it on the
# agent's drawer if people miss it.
_CODES_PROMPTS = """    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    rows = (
        bind.execute(
            sa.text(
                "SELECT a.id, a.slug, a.system_prompt, c.source, "
                "c.system_prompt AS kept FROM agent a "
                "LEFT JOIN agent_prompt_change c ON c.agent_id = a.id "
                "WHERE NOT EXISTS (SELECT 1 FROM agent_prompt_change later "
                "WHERE later.agent_id = a.id AND later.id > c.id)"
            )
        ).all()
        if {"agent", "agent_prompt_change"} <= tables
        else []
    )
    if rows:
        from app.services.ai.fixtures import agent_definitions

        now = {d["slug"]: d for d in agent_definitions()}
        for row in rows:
            seed = now.get(row.slug)
            if seed is None or seed["system_prompt"] == row.system_prompt:
                continue
            if row.source != "seed" or row.kept != row.system_prompt:
                why = "was edited" if row.source else "has no history to go by"
                print(f"Agent {row.slug}: its prompt {why}, so it is kept.")
                continue
            moved = {"id": row.id, "prompt": seed["system_prompt"]}
            bind.execute(
                sa.text(
                    "UPDATE agent SET system_prompt = :prompt, "
                    "updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                ),
                moved,
            )
            bind.execute(
                sa.text(
                    "INSERT INTO agent_prompt_change "
                    "(agent_id, system_prompt, source, note, created_at) VALUES "
                    "(:id, :prompt, 'seed', '%(note)s', "
                    "CURRENT_TIMESTAMP)"
                ),
                moved,
            )
            if row.slug == "finance-assistant" and "draw_card" in seed["tools"]:
                bind.execute(
                    sa.text(
                        "INSERT INTO agent_tool (agent_id, tool_id) "
                        "SELECT :id, t.id FROM tool t WHERE t.name = 'draw_card' "
                        "AND NOT EXISTS (SELECT 1 FROM agent_tool held "
                        "WHERE held.agent_id = :id AND held.tool_id = t.id)"
                    ),
                    {"id": row.id},
                )"""

AGENT_PROMPTS_MIGRATION = ServiceMigrationSpec(
    service_name="ai_one_shape_prompts",
    description="Prompts nobody edited take the one shape every agent has",
    data_body=_CODES_PROMPTS.replace("%(note)s", "One shape for every agent"),
)

# The finance assistant's prompt gained its map of questions
# (``prompts.asked``), moved the same way.
AGENT_ASKS_MIGRATION = ServiceMigrationSpec(
    service_name="ai_asks_prompts",
    description="Prompts nobody edited take the map of questions they answer",
    data_body=_CODES_PROMPTS.replace("%(note)s", "The script for each question"),
)

# The map said how a question is put, and she filed a change on the words of
# one as if they had been said (2026-12-23). Moved the same way.
AGENT_UNASKED_MIGRATION = ServiceMigrationSpec(
    service_name="ai_unasked_prompts",
    description="Prompts nobody edited take the rule that a question is not filed",
    data_body=_CODES_PROMPTS.replace("%(note)s", "A question is answered, not filed"),
)

KNOWLEDGE_MIGRATION = ServiceMigrationSpec(
    service_name="ai_knowledge",
    description="Knowledge base metadata (agent-scoped RAG collections)",
)

SENTIMENT_MIGRATION = ServiceMigrationSpec(
    service_name="ai_sentiment",
    description="Conversation sentiment analysis results",
)

AUTH_TOKENS_MIGRATION = ServiceMigrationSpec(
    service_name="auth_tokens",
    description="Auth token tables (password reset, email verification, refresh)",
)

# A voice profile held both how a call runs and how she sounds; the run half
# moved to ``call_setup`` (one row, made from the active profile, else the
# first). What speaks her (``tts_provider``, ``tts_model``) stays hers, and
# her voice is her one ``voice``. ``voice_pronunciation.ipa`` goes: nothing
# read it. A database without the old columns (a fresh one) is left alone.
_VOICE_SETUP_COLUMNS = (
    "stt_provider, stt_model, reply, working_sound, live_idle_seconds, live_engine"
)
_VOICE_SETUP_CARRY_OVER = f"""\
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    held = {{c["name"] for c in inspector.get_columns("voice_profile")}}
    # An older profile's voice may be none: its engine's default, named
    # once the one-voice carry-over has its defaults.
    unnamed = "tts_voice" in held
    if unnamed:
        cols = "{_VOICE_SETUP_COLUMNS}"
        op.execute(
            f"INSERT INTO call_setup ({{cols}}, updated_at) "
            f"SELECT {{cols}}, updated_at FROM voice_profile "
            "WHERE NOT EXISTS (SELECT 1 FROM call_setup) "
            "ORDER BY is_active DESC, id LIMIT 1"
        )
        op.execute(
            "UPDATE voice_profile SET voice = tts_voice WHERE tts_voice IS NOT NULL"
        )
        # By name: a project's tests read the drops as written
        # (test_models_write_what_migrations_require).
        with op.batch_alter_table("voice_profile") as batch:
            batch.drop_column("stt_provider")
            batch.drop_column("stt_model")
            batch.drop_column("reply")
            batch.drop_column("working_sound")
            batch.drop_column("live_idle_seconds")
            batch.drop_column("live_engine")
            batch.drop_column("tts_voice")
    if "ipa" in {{c["name"] for c in inspector.get_columns("voice_pronunciation")}}:
        with op.batch_alter_table("voice_pronunciation") as batch:
            batch.drop_column("ipa")"""

# GPT-Live's voice manners were code applied to every GPT-Live call; their
# home is now its engine's row (``live_engine.voice_instructions``). Filled
# from the seed while no engine holds any, as this runs again with every
# later revision of the group: once one does, the rows are theirs.
_GPT_LIVE_VOICE_BACKFILL = """
    untold = bind.execute(
        sa.text(
            "SELECT e.id, m.model_id FROM live_engine e "
            "JOIN large_language_model m ON m.id = e.llm_id "
            "WHERE NOT EXISTS "
            "(SELECT 1 FROM live_engine WHERE voice_instructions IS NOT NULL)"
        )
    ).all()
    if untold:
        from app.services.ai.domains.voice.live_engines import (
            GPT_LIVE_MANNERS,
            is_gpt_live,
        )

        told = [
            {"id": engine, "manners": GPT_LIVE_MANNERS}
            for engine, model in untold
            if is_gpt_live(model)
        ]
        if told:
            bind.execute(
                sa.text(
                    "UPDATE live_engine SET voice_instructions = :manners "
                    "WHERE id = :id"
                ),
                told,
            )"""

# A profile kept its choices as a JSON blob (``tts_delivery``) and the text
# they made (``tts_instructions``); it now holds keys into the choice rows,
# and text written by hand as ``extra``, no dial picked. Saved choices carry
# over where the text is still what they make; other text is kept as
# written. A database without the old columns (a fresh one, or one already
# moved) is left alone.
_DELIVERY_CARRY_OVER = """
    said = {c["name"] for c in sa.inspect(bind).get_columns("voice_profile")}
    if "tts_instructions" in said:
        import json

        from app.services.ai.domains.voice.delivery import Delivery, compose

        saved = "tts_delivery" if "tts_delivery" in said else "NULL"
        picked = tuple(Delivery.model_fields)  # its choices, then ``extra``
        picks = []
        for profile, written, choices in bind.execute(
            sa.text(f"SELECT id, tts_instructions, {saved} FROM voice_profile")
        ).all():
            choices = json.loads(choices) if isinstance(choices, str) else choices
            try:
                delivery = Delivery(**choices) if choices else None
            except ValueError:  # a choice no longer on offer: kept as written
                delivery = None
            kept = delivery is not None and written in (
                None,
                compose(delivery),
                compose(delivery, accent=False),
            )
            held = delivery.model_dump() if kept else {"extra": written}
            picks.append({"id": profile, **dict.fromkeys(picked), **held})
        if picks:
            setting = ", ".join(f"{name} = :{name}" for name in picked)
            bind.execute(
                sa.text(f"UPDATE voice_profile SET {setting} WHERE id = :id"), picks
            )
        # By name, as the setup carry-over drops its columns.
        with op.batch_alter_table("voice_profile") as batch:
            if "tts_delivery" in said:
                batch.drop_column("tts_delivery")
            batch.drop_column("tts_instructions")"""

# What a live engine's voice steers is its row (``live_engine.steers``),
# once guessed from its vendor in code: a realtime engine already there
# takes its vendor's seeded list, a chain none (its TTS steers). Filled
# while no engine holds any, as this runs again with every later revision
# of the group: once one does, the rows are theirs.
_LIVE_ENGINE_STEERS = """
    if bind.execute(
        sa.text(
            "SELECT 1 FROM live_engine WHERE NOT EXISTS "
            "(SELECT 1 FROM live_engine WHERE CAST(steers AS TEXT) <> '[]')"
        )
    ).first():
        from app.services.ai.domains.voice.catalog import OPENAI_STEERS
        from app.services.ai.domains.voice.live_engines import GEMINI_LIVE

        bind.execute(
            sa.text(
                "UPDATE live_engine SET steers = :steers WHERE EXISTS "
                "(SELECT 1 FROM large_language_model m "
                "JOIN llm_org o ON o.id = m.served_by_org_id "
                "WHERE m.id = live_engine.llm_id AND m.mode = 'realtime' "
                "AND o.slug = :vendor)"
            ).bindparams(sa.bindparam("steers", type_=sa.JSON)),
            [
                {"vendor": "openai", "steers": OPENAI_STEERS},
                {"vendor": "google", "steers": GEMINI_LIVE},
            ],
        )"""

# A profile held a voice per engine (``voices``) and the call setup chose the
# engine and model that spoke every profile, so a profile with none on the
# engine in use was spoken by that engine's default. What speaks her is now
# the profile's (``tts_provider``, ``tts_model``), with one ``voice``: each
# keeps the setup's engine and model where she had a voice there, else her
# first engine; every other engine she had a voice on becomes a profile of
# its own, named after the engine ("Her (OpenAI)"), with the same delivery
# and speed. A voice none was held for (here, or an older database's
# ``tts_voice``) is its engine's default, the one it spoke. Frozen here as
# of this change: engine names and defaults.
_ONE_VOICE_CARRY_OVER = """
    inspector = sa.inspect(bind)
    profile_cols = {c["name"] for c in inspector.get_columns("voice_profile")}
    setup_cols = {c["name"] for c in inspector.get_columns("call_setup")}
    engines = {"openai": "OpenAI", "gemini": "Gemini", "local_server": "Kokoro"}
    defaults = {
        "openai": "alloy",
        "gemini": "Kore",
        "local_server": "local_server:af_heart",
    }
    if "voices" in profile_cols:
        import json

        setup = (
            bind.execute(
                sa.text("SELECT tts_provider, tts_model FROM call_setup LIMIT 1")
            ).first()
            if "tts_provider" in setup_cols
            else None
        )
        own = {"id", "name", "is_active", "voices", "voice", "tts_provider", "tts_model"}
        rows = bind.execute(sa.text("SELECT * FROM voice_profile")).all()
        taken = {row.name for row in rows}
        moved, splits = [], []
        for row in rows:
            raw = row.voices
            voices = (json.loads(raw) if isinstance(raw, str) else raw) or {}
            spoke = setup.tts_provider if setup is not None else row.tts_provider
            # The engine that spoke her where she had a voice there (or
            # none anywhere), on the setup's model; else her first.
            provider = spoke if spoke in voices or not voices else next(iter(voices))
            model = setup.tts_model if setup and provider == spoke else None
            moved.append(
                {
                    "provider": provider,
                    "model": model,
                    "voice": voices.get(provider) or defaults.get(provider, ""),
                    "id": row.id,
                }
            )
            kept = {k: v for k, v in row._mapping.items() if k not in own}
            for other, voice in voices.items():
                if other == provider:
                    continue
                base, n = f"{row.name} ({engines.get(other, other)})", 2
                name = base
                while name in taken:
                    name, n = f"{base} {n}", n + 1
                taken.add(name)
                splits.append(
                    kept
                    | {
                        "name": name,
                        "is_active": False,
                        "voice": voice,
                        "tts_provider": other,
                        "tts_model": None,
                    }
                )
        if moved:
            bind.execute(
                sa.text(
                    "UPDATE voice_profile SET tts_provider = :provider, "
                    "tts_model = :model, voice = :voice WHERE id = :id"
                ),
                moved,
            )
        # Gone before the splits land, so none is written into it.
        with op.batch_alter_table("voice_profile") as batch:
            batch.drop_column("voices")
        if splits:
            bind.execute(
                sa.text(
                    f"INSERT INTO voice_profile ({', '.join(splits[0])}) "
                    f"VALUES ({', '.join(f':{k}' for k in splits[0])})"
                ),
                splits,
            )
    if "tts_provider" in setup_cols:
        with op.batch_alter_table("call_setup") as batch:
            batch.drop_column("tts_provider")
            batch.drop_column("tts_model")
    if unnamed:
        bind.execute(
            sa.text(
                "UPDATE voice_profile SET voice = :voice "
                "WHERE voice = '' AND tts_provider = :provider"
            ),
            [{"provider": p, "voice": v} for p, v in defaults.items()],
        )"""

# A Qwen3-TTS Base clone's clip lived only in its voice id
# (``mlx_audio:cloned:<source>@<key>``); each clip is now a row
# (``voice_clip``) and a clone is spoken from one (``mlx_audio:clip:<id>``).
# Every profile on a saved clone moves to a clip of the same audio, one clip
# per stored audio, named after its source voice and saying the passage
# every clip so far was made of (``cloning.PASSAGE`` as of this change).
_CLONES_TO_CLIPS = """
    passage = (
        "Good morning. I've had a look through everything that came in "
        "overnight, and honestly, it's a fairly quiet day. Nothing that needs "
        "you before lunch."
    )
    cloned, clip = "mlx_audio:cloned:", "mlx_audio:clip:"
    for profile, voice in bind.execute(
        sa.text("SELECT id, voice FROM voice_profile WHERE voice LIKE :cloned"),
        {"cloned": f"{cloned}%@%"},
    ).all():
        source, _, key = voice.removeprefix(cloned).partition("@")
        held = sa.text("SELECT id FROM voice_clip WHERE key = :key")
        made = bind.execute(held, {"key": key}).scalar()
        if made is None:
            bind.execute(
                sa.text(
                    "INSERT INTO voice_clip (name, key, words, source, created_at) "
                    "VALUES (:name, :key, :words, :source, CURRENT_TIMESTAMP)"
                ),
                {
                    "name": source.split(":", 1)[-1],
                    "key": key,
                    "words": passage,
                    "source": source,
                },
            )
            made = bind.execute(held, {"key": key}).scalar_one()
        bind.execute(
            sa.text("UPDATE voice_profile SET voice = :voice WHERE id = :id"),
            {"voice": f"{clip}{made}", "id": profile},
        )"""

VOICE_MIGRATION = ServiceMigrationSpec(
    service_name="ai_voice",
    description="AI voice tables (voice profiles, the call setup and live-call engines)",
    data_after=_VOICE_SETUP_CARRY_OVER
    + _GPT_LIVE_VOICE_BACKFILL
    + _SEEDED_TABLES
    + _DELIVERY_CARRY_OVER
    + _LIVE_ENGINE_STEERS
    + _ONE_VOICE_CARRY_OVER
    + _CLONES_TO_CLIPS,
)

# ``voice_writes`` rows seeded with the vague "Money stays in its own currency."
# rule caused British voices on local models to read dollar amounts in pounds
# (#2467). Rows still holding the exact old seeded text take the new wording
# once; any row somebody edited is kept untouched.
LEGACY_VOICE_WRITES_WORDING = (
    "## HOW YOU WORD THINGS\n\nUse {0} English: {0} vocabulary, idiom and "
    "spelling, the way a person there says it. Money stays in its own currency."
)
_VOICE_WRITES_CURRENCY = f"""    bind = op.get_bind()
    if sa.inspect(bind).has_table("voice_writes"):
        legacy = {{
            "american": {LEGACY_VOICE_WRITES_WORDING.format("American")!r},
            "british": {LEGACY_VOICE_WRITES_WORDING.format("British")!r},
        }}
        rows = bind.execute(
            sa.text(
                "SELECT key, text FROM voice_writes "
                "WHERE key IN ('american', 'british')"
            )
        ).all()
        stale = [key for key, text in rows if text == legacy.get(key)]
        if stale:
            from app.services.ai.domains.voice.delivery import SEEDED_DIALS

            updates = [
                {{
                    "key": key,
                    "old": legacy[key],
                    "new": SEEDED_DIALS["writes"][key],
                }}
                for key in stale
                if key in SEEDED_DIALS["writes"]
            ]
            if updates:
                bind.execute(
                    sa.text(
                        "UPDATE voice_writes SET text = :new "
                        "WHERE key = :key AND text = :old"
                    ),
                    updates,
                )"""

VOICE_WRITES_CURRENCY_MIGRATION = ServiceMigrationSpec(
    service_name="ai_voice_writes_currency",
    description="Voice writes rows nobody edited clarify that dollars stay dollars",
    data_body=_VOICE_WRITES_CURRENCY,
)

EVALS_MIGRATION = ServiceMigrationSpec(
    service_name="ai_evals",
    description="AI eval tables (datasets, runs, their cases, and each case's scores)",
)

INSIGHTS_MIGRATION = ServiceMigrationSpec(
    service_name="insights",
    description="Insights service tables (sources, metrics, records, events)",
)

PAYMENT_MIGRATION = ServiceMigrationSpec(
    service_name="payment",
    description="Payment service tables (providers, customers, transactions, subscriptions, disputes)",
)

PAYMENT_AUTH_LINK_MIGRATION = ServiceMigrationSpec(
    service_name="payment_auth_link",
    description="Link payment_customer.user_id to user.id (auth + payment)",
)

# A customer had one active plan at most, so a second one Stripe charges for
# was not kept, and could not be canceled here.
PAYMENT_EVERY_PLAN_MIGRATION = ServiceMigrationSpec(
    service_name="payment_every_plan",
    description="A customer can have more than one active plan",
    data_sql=["DROP INDEX IF EXISTS uq_payment_subscription_active_per_customer"],
    # Not unique: there may be second plans by then.
    undo_sql=[
        "CREATE INDEX IF NOT EXISTS uq_payment_subscription_active_per_customer "
        "ON payment_subscription (customer_id)"
    ],
)

DOCUMENTS_MIGRATION = ServiceMigrationSpec(
    service_name="documents",
    description="Document store: the paper, addressed by its own content",
)

RESEARCH_MIGRATION = ServiceMigrationSpec(
    service_name="research",
    description="Research: saved searches, the outside items they found",
)

# Meetings search's indexes on Postgres: the English full-text vector of
# each transcript line and each note item, the expressions the search
# matches on. No model can declare them on both engines (SQLite has no
# to_tsvector, and every revision replays onto a scratch SQLite), so the
# revision adds them where it lands on Postgres; SQLite's FTS5 tables come
# with ``create_all`` (``domains/search/fts.py``).
_MEETINGS_SEARCH_INDEX = """\
    if op.get_bind().dialect.name == "postgresql":
        op.execute(
            "CREATE INDEX IF NOT EXISTS ix_meeting_transcript_line_search "
            "ON meeting_transcript_line "
            "USING gin (to_tsvector('english'::regconfig, text))"
        )
        op.execute(
            "CREATE INDEX IF NOT EXISTS ix_meeting_note_item_search "
            "ON meeting_note_item "
            "USING gin (to_tsvector('english'::regconfig, text))"
        )"""

MEETINGS_MIGRATION = ServiceMigrationSpec(
    service_name="meetings",
    description="Meetings: calls the bot joins, who spoke, what they said",
    data_after=_MEETINGS_SEARCH_INDEX,
)

TRACKER_MIGRATION = ServiceMigrationSpec(
    service_name="tracker",
    description="Tracker: where work is tracked, its milestones, its items",
)

FINANCE_MIGRATION = ServiceMigrationSpec(
    service_name="finance",
    description="Finance service tables (currencies, fx rates)",
)

FINANCE_AUTH_LINK_MIGRATION = ServiceMigrationSpec(
    service_name="finance_auth_link",
    description="Link finance owner_user_id columns to user.id (auth + finance)",
    data_body=_sentinel_owner_insert(None),
)

BLOG_MIGRATION = ServiceMigrationSpec(
    service_name="blog",
    description="Blog service tables (posts, tags, post/tag links)",
)

SCHEDULER_MIGRATION = ServiceMigrationSpec(
    service_name="scheduler",
    description="Scheduler job execution history",
    schema="scheduler",
)

# The propose/approve queue. Shared by every service that proposes, so it is
# named for itself, not a service; its revision follows finance's because the
# table used to be finance's, and the rows it held carry over (``data_after``).
# The queue was finance's until it was shared: its rows carry over, ids
# included (chat transcripts point at them).
_FINANCE_QUEUE_CARRY_OVER = _carry_rows(
    "finance_pending_change",
    "pending_change",
    "id, owner_user_id, change_type, payload, proposed_by_agent, "
    "conversation_id, batch_id, status, result, created_at, updated_at, "
    "resolved_at",
    schema="finance",
)

CHANGE_QUEUE_MIGRATION = ServiceMigrationSpec(
    service_name="change_queue",
    description="Pending changes: the propose/approve queue any service can use",
    data_after=_FINANCE_QUEUE_CARRY_OVER,
)

# The secrets component's one table: write-only credentials, encrypted. Its
# own Postgres schema like the scheduler's; SQLite keeps it in the one file.
SECRETS_MIGRATION = ServiceMigrationSpec(
    service_name="secrets",
    description="Encrypted, write-only credentials",
    schema="secrets",
    stamp_signature=("table", "secrets.secret"),
)


# The deploy component's history: one row per build that went live. Its own
# Postgres schema like the scheduler's and secrets'; SQLite keeps it in the
# one file. Ships only where the stack has a database.
DEPLOY_MIGRATION = ServiceMigrationSpec(
    service_name="deploy",
    description="Deploy history: one row per build that went live",
    schema="deploy",
    stamp_signature=("table", "deploy.deployment"),
)


# The database component's own table: the statements Overseer's Query keeps
# (``app/components/database``). A revision only where the stack already
# migrates, and last, so an existing project's revisions keep their numbers;
# a database-only stack (no alembic) has it from the startup hook's
# ``create_all`` (``database_init``, SQLite or PostgreSQL),
# and the revision a later service brings adopts it (``if_not_exists``).
DATABASE_MIGRATION = ServiceMigrationSpec(
    service_name="database",
    description="Saved queries and the storage catalog",
    stamp_signature=("table", "saved_query"),
)

# The audit log (``app/components/database/models/audit.py``): who did what,
# from every ``AuditEmitter.emit``. Its own revision, right after the
# database's, so a project that already has that one gets it on update;
# its own Postgres schema like the secrets' and deploy history's.
DATABASE_AUDIT_MIGRATION = ServiceMigrationSpec(
    service_name="database_audit",
    description="The audit log: one row per audited action",
    schema="audit",
    stamp_signature=("table", "audit.audit_event"),
)

# The outside systems read into the twin
# (``app/components/database/models/outside.py``), each kept as its last
# read. Its own revision, after the audit log's, for the same reason.
DATABASE_OUTSIDE_MIGRATION = ServiceMigrationSpec(
    service_name="database_outside",
    description="Outside systems read into the twin, each as its last read",
    stamp_signature=("table", "outside_system"),
)

# The database component's own revisions, in order: every run that migrates
# anything (a plugin's included) carries them first or last.
DATABASE_MIGRATIONS = [
    DATABASE_MIGRATION,
    DATABASE_AUDIT_MIGRATION,
    DATABASE_OUTSIDE_MIGRATION,
]
DATABASE_OWN = [spec.service_name for spec in DATABASE_MIGRATIONS]


# The runner component's queue and tokens were meetings' until any service
# could ask a run: both tables' rows carry over, ids included. A run was
# its moment's; it becomes its owner's (its meeting's), about that moment.
_MEETINGS_RUNS_CARRY_OVER = "\n".join(
    (
        _carry_rows(
            "meeting_runner_token",
            "runner_token",
            "id, owner_user_id, name, digest, hint, created_at, last_used_at, "
            "revoked_at",
        ),
        _carry_rows(
            "meeting_action_run",
            "runner_run",
            "id, owner_user_id, subject_kind, subject_id, action, prompt, status, "
            "result, runner, asked_at, claimed_at, finished_at",
            select=(
                "o.id, m.owner_user_id, 'moment', CAST(o.moment_id AS TEXT), "
                "o.action, o.prompt, o.status, o.result, o.runner, o.asked_at, "
                "o.claimed_at, o.finished_at"
            ),
            joined=(
                " o JOIN meeting_moment mo ON mo.id = o.moment_id "
                "JOIN meeting m ON m.id = mo.meeting_id"
            ),
        ),
    )
)

# A run says what was asked and where (``title``, ``source``); the runs
# meetings asked before runs did are named as meetings names one it asks
# now (``meetings.domains.actions.runs.ask``): its card's topic, else the
# question, and its meeting by its calendar's name (cut to 232, so the
# day fits in what a run keeps) and its day, else by its number.
# A run that has a name keeps it, so this is safe on every runner revision.
_ITS_MOMENT = "meeting_moment mo WHERE CAST(mo.id AS TEXT) = runner_run.subject_id"
_MEETINGS_RUNS_NAMED = f"""\
    if sa.inspect(op.get_bind()).has_table("meeting_moment"):
        op.execute(
            "UPDATE runner_run SET "
            "title = (SELECT SUBSTR(COALESCE(NULLIF(mo.topic, ''), mo.text), 1, 255) "
            "FROM {_ITS_MOMENT}), "
            "source = (SELECT SUBSTR(CASE WHEN COALESCE(m.title, '') = '' "
            "THEN 'Meeting ' || CAST(m.id AS TEXT) ELSE 'Meeting · ' || SUBSTR(m.title, 1, 232) "
            "|| ' · ' || SUBSTR(CAST(COALESCE(m.joined_at, m.created_at) AS TEXT), 1, 10) "
            "END, 1, 255) FROM meeting m, {_ITS_MOMENT} AND m.id = mo.meeting_id) "
            "WHERE subject_kind = 'moment' AND title IS NULL"
        )"""

# A run says which agent ran it (``agent``: its runner's command's
# program). Nothing recorded that of the runs a runner took before, and
# the app never sees a runner's command; the one a runner is given unless
# told otherwise (``scripts/entrypoint.sh``) runs ``claude``, so they are
# taken to be its. A runner took a run that carries a runner token's name:
# a run its asker took in the app carries the asker's own.
_RUNS_BEFORE_AGENTS = """\
    op.execute(
        "UPDATE runner_run SET agent = 'claude' "
        "WHERE agent IS NULL AND runner IN (SELECT name FROM runner_token)"
    )"""

# What was spent is read from ``runner_spend`` (each run's cost written down
# as it comes back, so it outlives the run). The runs kept from before it
# said theirs only on themselves: write it down once, as of when each was
# back. A ledger with anything in it was written since, so this never
# counts a run twice, on any later runner revision.
_SPEND_BEFORE_LEDGER = """\
    op.execute(
        "INSERT INTO runner_spend (action, at, cost) "
        "SELECT action, finished_at, cost FROM runner_run "
        "WHERE cost IS NOT NULL AND finished_at IS NOT NULL "
        "AND NOT EXISTS (SELECT 1 FROM runner_spend)"
    )"""

RUNNER_MIGRATION = ServiceMigrationSpec(
    service_name="runner",
    description="Runner: work asked of a coding agent, and the tokens that claim it",
    data_after="\n".join(
        (
            _MEETINGS_RUNS_CARRY_OVER,
            _MEETINGS_RUNS_NAMED,
            _RUNS_BEFORE_AGENTS,
            _SPEND_BEFORE_LEDGER,
        )
    ),
    stamp_signature=("table", "runner_run"),
)


MCP_MIGRATION = ServiceMigrationSpec(
    service_name="mcp",
    description="MCP activity: one row per call an outside assistant made",
    schema="mcp",
    stamp_signature=("table", "mcp.mcp_tool_call"),
)


# Default registry-facing variant is the shared-mode shape. Per-user mode
# rebuilds the spec at generation time via _build_insights_migration(True).


# Finance service tables. Built up incrementally across the finance schema
# tickets; all live in the default (public) schema so SQLite stacks get the
# migration too (a Postgres-only ``schema=`` would forfeit that). Money and
# scaled-integer columns use BigInteger — net worth / brokerage balances and
# ``*_e8`` quantities/rates overflow int32.


# Postgres schema finance tables live in (dropped on SQLite, which has none).
# Kept as a module-level alias for readability at the table-builder call sites.

# Every finance table with an ``owner_user_id`` column. The auth-link migration
# adds an FK from each to ``user.id`` when the auth service is present. Grows as
# owner-scoped tables land across the schema tickets.


# The sentinel row is written unqualified: ``user`` lives in the default
# schema on Postgres too, so one statement serves both engines.


# ============================================================================
# Component Migration Definitions
# ============================================================================

# The scheduler is a COMPONENT (not a service) and this is the first
# component-owned table. It lives in a dedicated ``scheduler`` Postgres
# schema so component tables stay namespaced apart from service tables.
# On SQLite (no schema support) the table lands unqualified in the single
# database file — see the model's engine-gated ``__table_args__``.

# Registry of all service migrations.
#
# R4-A: derived lazily from each ``PluginSpec.migrations`` list (see
# ``aegis/core/services.py`` for the in-tree declarations and
# ``aegis/core/migration_spec.py`` for the plugin-author-facing facade).
# Pre-R4 this was a literal ``dict[str, ServiceMigrationSpec]`` here;
# moving it onto the specs lets third-party plugins ship their own
# migrations without forking core, while preserving the same
# ``MIGRATION_SPECS["auth"]`` lookup shape for existing callers
# (``copier_manager.py``, ``add_service.py``, the test suite).
#
# Lazy because ``services.py`` imports the named ``*_MIGRATION``
# constants from this module — eager construction here would create a
# circular import at module load time. ``__getattr__`` defers the
# ``services`` import until first access of ``MIGRATION_SPECS``, by
# which point the services registry is fully built.

_MIGRATION_SPECS_CACHE: dict[str, ServiceMigrationSpec] | None = None


def _get_migration_specs() -> dict[str, ServiceMigrationSpec]:
    """Return the (lazily built) migration registry.

    Plugins discovered via entry points (Phase B of the plugin system)
    will need to invalidate ``_MIGRATION_SPECS_CACHE`` after registering
    new specs; for R4-A the in-tree registry is static, so the dict is
    built once and reused.
    """
    global _MIGRATION_SPECS_CACHE
    if _MIGRATION_SPECS_CACHE is None:
        from .components import COMPONENTS
        from .migration_spec import collect_migrations
        from .services import SERVICES

        # Components are collected alongside services so component-owned
        # tables (e.g. the scheduler's job_execution) get the same
        # spec-driven migration rail. Both subclass PluginSpec, so
        # collect_migrations reads ``.migrations`` off either uniformly.
        _MIGRATION_SPECS_CACHE = collect_migrations(
            [*SERVICES.values(), *COMPONENTS.values()]
        )
    return _MIGRATION_SPECS_CACHE


def __getattr__(name: str) -> Any:
    """Module-level lazy access for ``MIGRATION_SPECS``.

    Used when callers do ``from migration_generator import MIGRATION_SPECS``;
    code inside this module references the cache via ``_get_migration_specs()``
    instead, since module-level ``__getattr__`` does not fire for internal
    name lookups.
    """
    if name == "MIGRATION_SPECS":
        return _get_migration_specs()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# ============================================================================
# Migration File Template
# ============================================================================


# ============================================================================
# Core Functions
# ============================================================================


def get_versions_dir(project_path: Path) -> Path:
    """Get the alembic versions directory for a project."""
    return project_path / "alembic" / "versions"


def has_alembic_revisions(project_path: Path) -> bool:
    """Return True if ``alembic/versions/`` holds any Python revision file."""
    versions_dir = get_versions_dir(project_path)
    if not versions_dir.is_dir():
        return False
    return any(
        f.is_file() and not f.name.startswith("__") for f in versions_dir.glob("*.py")
    )


def get_existing_migrations(project_path: Path) -> list[str]:
    """
    Get list of existing migration revision IDs in a project.

    Returns revision IDs sorted by filename (which determines order).
    """
    versions_dir = get_versions_dir(project_path)
    if not versions_dir.exists():
        return []

    migrations = []
    for f in sorted(versions_dir.glob("*.py")):
        if f.name.startswith("__"):
            continue
        # Extract revision from filename (e.g., "001_auth.py" -> "001")
        parts = f.stem.split("_")
        if parts and parts[0].isdigit():
            migrations.append(parts[0])

    return migrations


def get_next_revision_id(project_path: Path) -> str:
    """
    Get the next revision ID for a new migration.

    Uses simple numeric IDs: 001, 002, 003, etc.
    """
    existing = get_existing_migrations(project_path)
    if not existing:
        return "001"

    # Find highest existing revision number
    max_rev = max(int(rev) for rev in existing)
    return f"{max_rev + 1:03d}"


def get_previous_revision(project_path: Path) -> str | None:
    """Get the most recent revision ID, or None if no migrations exist."""
    existing = get_existing_migrations(project_path)
    if not existing:
        return None
    return existing[-1]


def service_has_migration(project_path: Path, service_name: str) -> bool:
    """
    Check if a service already has a migration in the project.

    Looks for migration files containing the service name.
    """
    versions_dir = get_versions_dir(project_path)
    if not versions_dir.exists():
        return False

    # Look for files with service name in filename
    for _f in versions_dir.glob(f"*_{service_name}.py"):
        return True

    return False


class MigrationGenerationError(RuntimeError):
    """The project's revision generator failed; carries its stderr."""


GENERATE_REVISIONS_TIMEOUT = 300


_REVISION_FRAME = re.compile(r'File "[^"]*[/\\]versions[/\\]([^"/\\]+\.py)"')


def _replay_hint(stderr: str) -> str:
    """Name the revision a scratch replay died in, when one is in the traceback.

    ``migrate_gen`` replays the project's whole chain onto an empty scratch
    database, so a revision that needs rows raises there with only its own
    message — true, and useless. The traceback names the file; say what it
    means, last, where a tail read will find it.
    """
    frames = _REVISION_FRAME.findall(stderr)
    if not frames:
        return ""
    return (
        f"\n\n{frames[-1]} failed replaying the migration chain onto an empty "
        "scratch database. That database has no rows by construction: make "
        "the revision tolerate an empty database."
    )


def _cleared_tables_for(service: str) -> list[str]:
    spec = _get_migration_specs().get(service)
    return list(spec.cleared_tables) if spec else []


def _run_in_project(
    project_path: Path,
    module: str,
    args: list[str],
    *,
    python_version: str | None = None,
    extra_env: dict[str, str] | None = None,
) -> list[Path]:
    """Run ``python -m <module> <args>`` in the project's venv.

    The models live in the project and import its dependencies, so the
    generators run there via ``uv run --project``; aegis itself never renders
    a table. Returns the revision files the run wrote, in name order.
    """
    versions_dir = get_versions_dir(project_path)
    versions_dir.mkdir(parents=True, exist_ok=True)
    before = set(versions_dir.glob("*.py"))
    env = project_env()
    env.update(extra_env or {})
    cmd = ["uv", "run", "--project", str(project_path)]
    if python_version:
        cmd.extend(["--python", python_version])
    cmd.extend(["python", "-m", module, *args])
    result = subprocess.run(
        cmd,
        cwd=project_path,
        capture_output=True,
        text=True,
        timeout=GENERATE_REVISIONS_TIMEOUT,
        env=env,
    )
    if result.returncode != 0:
        raise MigrationGenerationError(
            f"{module.rsplit('.', 1)[-1]} failed for {', '.join(args)}:\n"
            f"{result.stderr[-2000:]}{_replay_hint(result.stderr)}"
        )
    return sorted(set(versions_dir.glob("*.py")) - before)


def _formatted(project_path: Path, written: list[Path]) -> list[Path]:
    """``written``, run through the project's ruff as init leaves every
    file: a revision lands after any format pass of the command that asked
    for it. A failed format leaves a working revision, so it only warns."""
    if not ruff_fix_files(project_path, [str(p) for p in written]):
        brand.warn(t("migrations.unformatted"))
    return written


def generate_revisions(
    project_path: Path,
    services: list[str],
    python_version: str | None = None,
    *,
    restore_data: bool = False,
    specs: dict[str, ServiceMigrationSpec] | None = None,
) -> list[Path]:
    """Derive revisions from the project's models, one per service.

    A service whose tables are already covered by an earlier revision
    produces no file, which is what makes re-running this idempotent.
    ``restore_data`` asks each new revision to load back the latest export
    of the tables it creates: a re-added plugin gets its rows back.
    ``specs`` are the ones the registry does not hold (a plugin's), for
    their data statements.

    Returns the revision files this call wrote, in name order.
    """
    if not services:
        return []
    extra_env: dict[str, str] = {}
    # By environment, not by flag: ``--to-version <older tag>`` hands the
    # project a migrate_gen that predates these knobs, and an unknown
    # argument is fatal to argparse while an unread variable costs nothing.
    cleared = sorted({t for name in services for t in _cleared_tables_for(name)})
    if cleared:
        extra_env["AEGIS_CLEARED_TABLES"] = ",".join(cleared)
    # A required column a service's ``data_after`` fills goes in nullable,
    # then is made required after the fill (#2329, ``_required_after``).
    every = {**_get_migration_specs(), **(specs or {})}
    if filled := sorted(s for s in services if s in every and every[s].data_after):
        extra_env["AEGIS_FILLED_SERVICES"] = ",".join(filled)
    if restore_data:
        extra_env["AEGIS_RESTORE_DATA"] = "1"
    written = _run_in_project(
        project_path,
        "app.cli.migrate_gen",
        services,
        python_version=python_version,
        extra_env=extra_env,
    )
    written.extend(_place_data_statements(project_path, services, written, specs))
    return _formatted(project_path, sorted(written))


def generate_drop_revision(project_path: Path, message: str) -> list[Path]:
    """The revision retiring tables no model describes any more.

    ``aegis remove <plugin>`` deletes the plugin's models; the project's
    ``migrate_drop`` then writes one revision that exports each orphaned
    table and drops it (none when nothing is orphaned).
    """
    return _formatted(
        project_path, _run_in_project(project_path, "app.cli.migrate_drop", [message])
    )


_DATA_REVISION = '''"""{description}

Revision ID: {revision}
Revises: {down_revision}
Create Date: {create_date}

"""
import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = {revision!r}
down_revision = {down_revision!r}
branch_labels = None
depends_on = None


def upgrade() -> None:
{body}


def downgrade() -> None:
{undo}
'''


def _data_lines(statements: list[str]) -> str:
    return "\n".join(f'    op.execute("""{stmt}""")' for stmt in statements)


def _upgrade_body(spec: "ServiceMigrationSpec") -> str:
    """What this spec adds to ``upgrade()``: statements, or a raw body."""
    return spec.data_body or _data_lines(spec.data_sql)


_CLEAR_TABLE = """    if sa.inspect(op.get_bind()).has_table("{table}"):
        op.execute("DELETE FROM {table}")"""


def _prepend_to_upgrade(name: str, src: str, tables: list[str]) -> str:
    """Empty ``tables`` at the top of ``upgrade()``, before any DDL.

    A row that a new NOT NULL column cannot be filled for has to be gone
    before the column lands, not after, so this cannot ride at the end the
    way ``data_sql`` does.

    Guarded on the table existing, because the same revision is what
    CREATES it on a fresh project: there the clear runs against nothing and
    must not be an error.
    """
    clears = "\n".join(_CLEAR_TABLE.format(table=t) for t in tables)
    return _prepend_body(name, src, clears)


def _prepend_body(name: str, src: str, body: str) -> str:
    """Put ``body`` first in ``upgrade()``, ahead of the generated DDL."""
    marker = "def upgrade() -> None:\n"
    if marker not in src:
        raise MigrationGenerationError(
            f"{name}: no upgrade() to anchor data statements"
        )
    head, _, tail = src.partition(marker)
    return f"{head}{marker}{body}\n{tail}"


def _append_body(name: str, src: str, body: str) -> str:
    """Put ``body`` last in ``upgrade()``, after the generated DDL."""
    marker = "\n\ndef downgrade("
    if marker not in src:
        raise MigrationGenerationError(
            f"{name}: no downgrade() to anchor data statements"
        )
    head, _, tail = src.partition(marker)
    return f"{head.rstrip()}\n{body}\n{marker}{tail}"


def _required_after(src: str) -> str:
    """The columns the generator added nullable for ``data_after`` to fill
    (its ``aegis_required_after_data``), made NOT NULL once filled."""
    import ast

    found = re.search(r"^aegis_required_after_data = (.+)$", src, re.M)
    if not found:
        return ""
    lines = []
    for table, schema, column in ast.literal_eval(found[1]):
        lines += [
            f"    with op.batch_alter_table({table!r}, schema={schema!r}) as batch_op:",
            f"        batch_op.alter_column({column!r}, nullable=False)",
        ]
    return "\n".join(lines)


def _call_at(text: str, start: int) -> str:
    """The call opening at ``text[start]`` (its name up to the matching
    close paren), or the rest of ``text`` when it never closes."""
    depth = 0
    for i in range(text.index("(", start), len(text)):
        depth += {"(": 1, ")": -1}.get(text[i], 0)
        if depth == 0:
            return text[start : i + 1]
    return text[start:]


def _adds_required_column(upgrade: str, table: str) -> bool:
    """Whether ``upgrade`` adds a NOT NULL column to ``table``, inside its
    ``batch_alter_table`` or by a bare ``op.add_column``."""
    for quote in ('"', "'"):
        named = f"{quote}{table}{quote}"
        at = upgrade.find("op.add_column(")
        while at != -1:
            call = _call_at(upgrade, at)
            first = call.partition("(")[2].lstrip()
            if first.startswith(named) and "nullable=False" in call:
                return True
            at = upgrade.find("op.add_column(", at + 1)
        at = upgrade.find(f"batch_alter_table({named}")
        while at != -1:
            line_start = upgrade.rfind("\n", 0, at) + 1
            indent = len(upgrade[line_start:at]) - len(upgrade[line_start:at].lstrip())
            body_start = upgrade.find("\n", at) + 1
            end = body_start
            for line in upgrade[body_start:].splitlines(keepends=True):
                stripped = line.strip()
                if stripped and len(line) - len(line.lstrip()) <= indent:
                    break
                end += len(line)
            block = upgrade[body_start:end]
            add = block.find("add_column(")
            while add != -1:
                if "nullable=False" in _call_at(block, add):
                    return True
                add = block.find("add_column(", add + 1)
            at = upgrade.find(f"batch_alter_table({named}", at + 1)
    return False


def _tables_changed(src: str, tables: list[str]) -> list[str]:
    """The ``tables`` this revision must empty before it runs.

    ``cleared_tables`` exists for the revision that adds a column old rows
    cannot supply. Every later revision of the service inherited the clear,
    so adding voice - new tables only - emptied the synced LLM catalog
    (#1259); and naming a table is not enough either, since a nullable
    column (a voice price) needs nothing from old rows. A table is cleared
    only when the revision adds a required column to it.
    """
    upgrade = src.partition("def upgrade() -> None:")[2].partition("def downgrade")[0]
    return [t for t in tables if _adds_required_column(upgrade, t)]


def _place_data_statements(
    project_path: Path,
    services: list[str],
    written: list[Path],
    specs: dict[str, ServiceMigrationSpec] | None = None,
) -> list[Path]:
    """Give every service's ``data_sql`` a revision to run in.

    The models decide the DDL; ``data_sql`` is the one thing they cannot
    describe (a row a new FK points at, #1110). It runs FIRST in the
    revision the run just wrote for its service - the row has to exist
    before the key that points at it, which Postgres checks on ``ADD
    CONSTRAINT`` (#1217) - or, when the models produced nothing for that
    service (``finance_auth_link`` on a fresh project, where the keys are
    inline in ``finance``), in a data-only revision written here.
    Each statement must be idempotent: ``aegis update`` can deliver a
    revision to a database that already holds the row.

    Returns the data-only revisions this call created.
    """
    specs = {**_get_migration_specs(), **(specs or {})}
    created: list[Path] = []
    for service in services:
        spec = specs.get(service)
        if spec is None or not (
            spec.data_sql or spec.data_body or spec.data_after or spec.cleared_tables
        ):
            continue
        own = [p for p in written if p.name.endswith(f"_{service}.py")]
        if own:
            src = own[0].read_text()
            if spec.data_after:
                src = _append_body(own[0].name, src, spec.data_after)
                if required := _required_after(src):
                    src = _append_body(own[0].name, src, required)
            # Prepended in reverse: clears end up first, then the data.
            if spec.data_sql or spec.data_body:
                src = _prepend_body(own[0].name, src, _upgrade_body(spec))
            touched = _tables_changed(src, spec.cleared_tables)
            if touched:
                src = _prepend_to_upgrade(own[0].name, src, touched)
            own[0].write_text(src)
        elif (spec.data_sql or spec.data_body) and not service_has_migration(
            project_path, service
        ):
            revision = get_next_revision_id(project_path)
            path = get_versions_dir(project_path) / f"{revision}_{service}.py"
            path.write_text(
                _DATA_REVISION.format(
                    description=spec.description,
                    revision=revision,
                    down_revision=get_previous_revision(project_path),
                    create_date=datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S.%f"),
                    body=_upgrade_body(spec),
                    undo=_data_lines(spec.undo_sql) or "    pass",
                )
            )
            created.append(path)
    return created


def generate_migration(
    project_path: Path,
    service_name: str,
    context: dict[str, Any] | None = None,
) -> Path | None:
    """Write the revision for one service, derived from the project's models.

    ``context`` is accepted for callers that still pass it; the models
    already carry every engine and variant decision. Returns the file
    written, or None when the service's tables are all in earlier revisions.
    """
    del context
    written = generate_revisions(project_path, [service_name])
    return written[0] if written else None


def generate_missing_migrations(
    project_path: Path, answers: dict[str, Any]
) -> list[Path]:
    """Write every migration the project's answers call for that has no
    revision yet. An auth level upgrade is the common case: the answers
    now say ``auth_level: org``, so ``auth_rbac`` and ``auth_org`` are
    needed and missing. Shared by ``add-service`` and the resolver's
    ``ManualUpdater.add_service`` so both tails agree."""
    return generate_revisions(project_path, get_services_needing_migrations(answers))


def generate_plugin_migrations(
    project_path: Path,
    plugin_spec: Any,
    context: dict[str, Any] | None = None,
) -> list[Path]:
    """Write every migration a plugin declares, once.

    Third-party plugins are not in the static registry ``generate_migration``
    resolves names against, but ``aegis add <plugin>`` holds the spec in
    hand, so its ``migrations`` list is rendered directly. Each spec gets
    the same engine gating in-tree services get, and one that already has
    a file in ``alembic/versions`` is skipped, so re-adding a plugin never
    stacks a duplicate revision.

    Its tables can point at the database component's own (a key into
    ``stored_object``), so that component's revision runs first: a project
    that predates one of them gets it before the plugin's points at it.

    Returns the paths written, in declaration order.
    """
    del context
    migrations = getattr(plugin_spec, "migrations", None) or []
    if not migrations:
        return []
    return generate_revisions(
        project_path,
        [*DATABASE_OWN, *(m.service_name for m in migrations)],
        restore_data=True,
        specs={m.service_name: m for m in migrations},
    )


def get_services_needing_migrations(context: dict[str, Any]) -> list[str]:
    """
    Determine which services need migrations based on context.

    Args:
        context: Dictionary with service flags (e.g., from cookiecutter/copier)

    Returns:
        List of service names that need migrations
    """
    services = []

    def on(key: str) -> bool:
        return group_on(key, context)

    # Auth service (base user table) and its token tables (password reset,
    # email verification), always together.
    include_auth_on = on(AnswerKeys.AUTH)
    if include_auth_on:
        services.extend(["auth", "auth_tokens"])

    # Auth RBAC columns (rbac or org level), and org tables (org level only)
    auth_level = context.get(AnswerKeys.AUTH_LEVEL)
    level = auth_level.lower() if isinstance(auth_level, str) else None
    if include_auth_on and (
        on(AnswerKeys.AUTH_RBAC) or level in (AuthLevels.RBAC, AuthLevels.ORG)
    ):
        services.append("auth_rbac")
    if include_auth_on and (on(AnswerKeys.AUTH_ORG) or level == AuthLevels.ORG):
        services.append("auth_org")

    # AI tables need a persistence backend: every AI revision rides this.
    ai_persistent = on(AnswerKeys.AI) and on(AI_PERSISTENCE)
    if ai_persistent:
        # The catalog; the agent registry (agents are the service's default
        # architecture); and sentiment (its job is settings-gated off).
        services.extend(["ai", "ai_agents"])
    # KB metadata (the rag flag)
    if ai_persistent and on(AnswerKeys.AI_RAG):
        services.append("ai_knowledge")
    if ai_persistent:
        services.append("ai_sentiment")
    if ai_persistent and on(AnswerKeys.AI_VOICE):
        services.append("ai_voice")
    # Eval runs, kept
    if ai_persistent and on(AnswerKeys.AI_EVALS):
        services.append("ai_evals")
    # Rows only: after every table the AI service makes.
    if ai_persistent:
        services += ["ai_one_shape_prompts", "ai_asks_prompts", "ai_unasked_prompts"]
    if ai_persistent and on(AnswerKeys.AI_VOICE):
        services.append("ai_voice_writes_currency")

    # Insights and payment services (always need database)
    if on(AnswerKeys.INSIGHTS):
        services.append("insights")
    include_payment_on = on(AnswerKeys.PAYMENT)
    if include_payment_on:
        services.append("payment")

    # Payment + Auth: add FK from payment_customer.user_id -> user.id.
    # Only meaningful when BOTH services are included; runs after both
    # base migrations so the `user` table exists when the FK is created.
    if include_payment_on and include_auth_on:
        services.append("payment_auth_link")
    if include_payment_on:
        services.append("payment_every_plan")

    # Blog, documents, research, meetings and tracker (always need database)
    for key, name in (
        (AnswerKeys.BLOG, "blog"),
        (AnswerKeys.DOCUMENTS, "documents"),
        (AnswerKeys.RESEARCH, "research"),
        (AnswerKeys.MEETINGS, "meetings"),
        (AnswerKeys.TRACKER, "tracker"),
    ):
        if on(key):
            services.append(name)

    # Finance service (always needs database).
    include_finance_on = on(AnswerKeys.FINANCE)
    if include_finance_on:
        services.append("finance")

    # Finance + Auth: add FK from finance_connection.owner_user_id -> user.id.
    # Only when BOTH are included; runs after both base migrations so `user`
    # exists.
    if include_finance_on and include_auth_on:
        services.append("finance_auth_link")

    # The propose/approve queue, wherever something can propose: finance, the
    # tracker, or AI on a persistent backend. After auth (owner key to
    # ``user``) and after finance (it carries finance's old queue rows over).
    if include_finance_on or ai_persistent or on(AnswerKeys.TRACKER):
        services.append("change_queue")

    # Scheduler component: its job store and execution-history tables, on
    # any persistent backend. A component, not a service, but it rides the
    # same rail. Appended last: no FK to any service table.
    if on(AnswerKeys.SCHEDULER) and on(SCHEDULER_PERSISTENCE):
        services.append("scheduler")

    # Secrets component: its one table. No FK to anything, so order is free.
    if on(AnswerKeys.SECRETS):
        services.append("secrets")

    # Runner component: its queue and tokens. After auth (owner key to
    # ``user``) and after meetings (it carries meetings' old rows over).
    if on(AnswerKeys.RUNNER):
        services.append("runner")

    # A component whose tables live in its database-only files (its
    # FileManifest extras keyed on the database: deploy's history, mcp's
    # activity record) migrates only where there is a database; without one
    # it works without them. The same marker decides their cleanup.
    from .components import COMPONENTS

    include_database_on = on(AnswerKeys.DATABASE)
    if include_database_on:
        services.extend(
            name
            for name, spec in COMPONENTS.items()
            if spec.migrations
            and AnswerKeys.DATABASE in spec.files.extras
            and on(AnswerKeys.include_key(name))
        )

    # The database component's own tables (``DATABASE_MIGRATIONS``): last,
    # and only where something else migrates; otherwise ``create_all``
    # makes them.
    if services and include_database_on:
        services.extend(DATABASE_OWN)

    # Per-user vs shared insights is one folded migration — generation
    # picks the shape from the context flag (see ``generate_migration``).

    return services


# ============================================================================
# Alembic Bootstrap
# ============================================================================

# Files to create when bootstrapping alembic infrastructure
ALEMBIC_PIN = "alembic==1.16.5"

MIGRATION_TOOL_FILES = [
    "app/cli/migrate_backfill.py",
    "app/cli/migrate_defaults.py",
    "app/cli/migrate_drift.py",
    "app/cli/migrate_drop.py",
    "app/cli/migrate_fix.py",
    "app/cli/migrate_gen.py",
    "app/cli/migrate_owners.py",
    "app/cli/migrate_sqlite.py",
]

ALEMBIC_TEMPLATE_FILES = [
    "alembic/alembic.ini",
    "alembic/env.py",
    "alembic/script.py.mako",
    *MIGRATION_TOOL_FILES,
]


def bootstrap_alembic(
    project_path: Path, jinja_env: Environment, context: dict[str, Any]
) -> list[str]:
    """
    Bootstrap alembic infrastructure by rendering template files.

    This is called when adding a service that needs migrations to a project
    that doesn't yet have alembic set up.

    Args:
        project_path: Path to the project directory
        jinja_env: Jinja2 environment configured for the template directory
        context: Template context (copier answers)

    Returns:
        List of created file paths (relative to project)
    """
    created_files: list[str] = []
    project_slug_placeholder = "{{ project_slug }}"

    for file_path in ALEMBIC_TEMPLATE_FILES:
        # Try with .jinja extension first
        template_name = f"{project_slug_placeholder}/{file_path}.jinja"
        try:
            template = jinja_env.get_template(template_name)
            content = template.render(context)

            output_path = project_path / file_path
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(content)
            created_files.append(file_path)
            continue
        except TemplateNotFound:
            # Expected: try loading without .jinja extension (for files like script.py.mako)
            pass

        # Try without .jinja extension (for script.py.mako which is not templated)
        template_name_no_ext = f"{project_slug_placeholder}/{file_path}"
        try:
            template = jinja_env.get_template(template_name_no_ext)
            content = template.render(context)

            output_path = project_path / file_path
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(content)
            created_files.append(file_path)
        except TemplateNotFound:
            # Template not found with either extension - file may be optional or not templated
            pass

    # Create versions directory with .gitkeep
    versions_dir = get_versions_dir(project_path)
    versions_dir.mkdir(parents=True, exist_ok=True)
    gitkeep = versions_dir / ".gitkeep"
    if not gitkeep.exists():
        gitkeep.touch()

    _formatted(project_path, [project_path / f for f in created_files])
    _pin_alembic(project_path)
    return created_files


def _pin_alembic(project_path: Path) -> None:
    """Add alembic to the project's dependencies if it isn't there.

    A project whose answers call for no migrations ships without alembic;
    a plugin that declares migrations makes it need one. The template's
    own gate covers in-tree services (the answers change and pyproject is
    re-rendered), but a plugin is not an answer. ``uv run`` syncs the
    environment before the generator runs, so writing the pin is enough.
    """
    pyproject = project_path / "pyproject.toml"
    if not pyproject.is_file():
        return
    content = pyproject.read_text(encoding="utf-8")
    marker = "dependencies = [\n"
    if marker not in content:
        return
    head, _, tail = content.partition(marker)
    # Only the dependency list decides: every database project also names
    # alembic in its poe tasks further down the file. The list closes on a
    # line of its own; a ``]`` inside it belongs to an extra
    # (``uvicorn[standard]``), not to the list.
    if "alembic" in tail.partition("\n]")[0]:
        return
    pyproject.write_text(
        f'{head}{marker}    "{ALEMBIC_PIN}",\n{tail}', encoding="utf-8"
    )
