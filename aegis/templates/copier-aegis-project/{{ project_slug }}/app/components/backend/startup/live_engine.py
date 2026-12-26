"""Seed the live engines at startup when missing.

Engines are table data, their instructions the row's alone: a missing row
is added from the seeds, and an existing one is never rewritten. A missing
table (migrations not yet run) must not stop the app from booting. A
project that holds no calls (LangChain) is given none.
"""

from typing import Any

from app.core.log import logger


async def startup_hook() -> Any:
    from app.core.db import get_async_session
    from app.services.ai.service import live_engines

    if not live_engines.holds_calls():
        return None
    try:
        async with get_async_session() as session:
            added = await live_engines.seed_missing(session)
    except Exception:
        logger.exception("Could not seed the live engines")
        return None
    if added:
        logger.info("Live engines seeded: %d", added)
    return None
