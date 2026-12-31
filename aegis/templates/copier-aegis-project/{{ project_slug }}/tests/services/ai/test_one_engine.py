"""The chat store and the usage ledger run on the async engine like every
other store in the app.

They were the last request-path code on the sync engine, and SQLite's
busy wait taken on the event loop froze a whole webserver (a downstream
app, 2026-09-16: Redis, the dashboard's SSE and the health check's own
HTTP call all timed out at once under a slow local-model turn). A
threadpool wrap was the emergency fix; one engine is the real one, and
this keeps it.
"""

import re

from app.core import source_index

SYNC = re.compile(
    r"\b(db_session|SessionLocal|run_in_threadpool)\b|\bSession\(engine\)"
)
# The catalog's sync has a thread and a session of its own.
ITS_OWN_THREAD = "app/services/ai/domains/llm/etl/llm_sync_service.py"


def test_the_ai_service_never_opens_a_sync_session() -> None:
    root = source_index.ROOT
    read = [p for p in source_index.walk(root, "app/services/ai") if p.endswith(".py")]

    assert "app/services/ai/domains/chat/conversation.py" in read
    assert [
        path
        for path in read
        if path != ITS_OWN_THREAD and SYNC.search((root / path).read_text())
    ] == []
