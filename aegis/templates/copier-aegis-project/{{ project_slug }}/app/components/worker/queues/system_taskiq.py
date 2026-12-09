"""
System worker queue configuration for TaskIQ.

Handles system maintenance and monitoring tasks using TaskIQ patterns.
"""

from datetime import UTC, datetime

from taskiq_redis import RedisAsyncResultBackend

from app.components.worker.broker import PausableRedisStreamBroker
from app.components.worker.middleware import EventPublishMiddleware
from app.components.worker.tasks.service_jobs import service_job_tasks
from app.components.worker.tasks.simple_system_tasks import measure_load_costs
from app.core.config import settings
from app.core.constants import QueueName
from app.core.discovery import present
from app.core.log import logger
from app.core.schedule import LONG_RUNNING

# A batch to embed or a run of evals: a model call after another.
SLOW_SECONDS = 30 * 60

# Use redis_url_effective for Docker vs local auto-detection
redis_url = settings.redis_url_effective

# Create the broker with Redis backend (using streams for acknowledgement support)
# Use unique queue_name to ensure workers don't consume from each other's streams
broker = (
    # ``consumer_id="0"``: a group created at "$" starts at the tail, so
    # anything enqueued before the worker's first successful start is
    # skipped forever - the job sits queued and no worker ever sees it.
    # Starting at "0" hands a new group the backlog it was created to work.
    PausableRedisStreamBroker(
        url=redis_url,
        queue_name="taskiq:system",
        consumer_id="0",
        # One job per read: taskiq reads each time a slot frees, so a
        # bigger read claims jobs that only wait (claimed jobs are this
        # worker's alone, and only running ones keep their claim alive).
        xread_count=1,
    )
    .with_result_backend(
        RedisAsyncResultBackend(redis_url=redis_url, result_ex_time=60)
    )
    .with_middlewares(EventPublishMiddleware().set_queue_name(QueueName.SYSTEM))
)


@broker.task
async def system_health_check() -> dict[str, str]:
    """Verify worker connectivity and responsiveness.

    Returns a timestamped health status to confirm the worker process
    is alive and can execute tasks. Used by the scheduler for periodic
    liveness monitoring.
    """
    logger.debug("Running system health check task")

    return {
        "status": "healthy",
        "timestamp": datetime.now(UTC).isoformat(),
        "task": "system_health_check",
    }


@broker.task
async def cleanup_temp_files() -> dict[str, str]:
    """Remove stale temporary files from the working directory.

    Placeholder for application-specific cleanup logic. Scans for
    expired temp files, upload artifacts, and cache entries.
    """
    logger.info("Running temp file cleanup task")

    return {
        "status": "completed",
        "timestamp": datetime.now(UTC).isoformat(),
        "task": "cleanup_temp_files",
    }


async def extract_document_task(
    job_id: str, document_id: int, owner_user_id: int | None, force: bool
) -> dict:
    """Read a stored document's pages; progress lands in the shared job store.

    The documents service is imported lazily, so the worker boots
    without loading it.
    """
    from app.services.documents.service import run_extraction_job

    return await run_extraction_job(job_id, document_id, owner_user_id, force)


async def mail_import_task(
    job_id: str, storage_key: str, file_name: str, owner_user_id: int | None
) -> dict:
    """Read a mailbox export into documents; progress lands in the shared
    job store. The mail service is imported lazily, as documents is."""
    from app.services.mail.jobs import run_mail_import_job

    return await run_mail_import_job(job_id, storage_key, file_name, owner_user_id)


# Registered only where the service is: elsewhere the task reaches nothing.
if present("app.services.documents"):
    extract_document_task = broker.task(extract_document_task)
if present("app.services.mail"):
    mail_import_task = broker.task(mail_import_task)


async def read_photo_task(user_id: str, key: str, media_type: str, title: str) -> dict:
    """Keep a picture shared in chat and read what it showed, into its
    paste index. The AI service is imported lazily, as the documents one is."""
    from app.services.ai.service import read_photo_job

    return {"key": key, "read": await read_photo_job(user_id, key, media_type, title)}


# Registered only where the paste index and documents' vision are.
if present("app.services.ai.domains.chat.pastes") and present("app.services.documents"):
    read_photo_task = broker.task(read_photo_task)


async def fold_conversation_task(conversation_id: str, upto: int) -> bool:
    """Fold the turns that left a conversation's history window into its
    running summary. The AI service is imported lazily, as the documents
    one is."""
    from app.services.ai.service import fold_conversation_job

    return await fold_conversation_job(conversation_id, upto)


# Registered only where conversations keep a summary.
if present("app.services.ai.domains.chat.summary"):
    fold_conversation_task = broker.task(fold_conversation_task)


async def score_conversation_task(conversation_id: str) -> str:
    """Score one conversation's sentiment: a model call, a task each so the
    queue runs as many at once as it may. The AI service is imported
    lazily, as the documents one is."""
    from app.services.ai.service import score_conversation_job

    return await score_conversation_job(conversation_id)


# Registered only where conversations are scored.
if present("app.services.ai.domains.chat.sentiment"):
    score_conversation_task = broker.task(score_conversation_task)


@broker.task(timeout=LONG_RUNNING)
async def measure_load_cost_task() -> None:
    """What each part costs the webserver to load (``measure_load_costs``)."""
    await measure_load_costs()


async def embed_files_task(key: str, n: int, files: list[str]) -> None:
    """Read, chunk and embed a batch of files for the knowledge base; the
    vectors go back through Redis to the one process that writes the index.
    The RAG service is imported lazily, as the documents one is."""
    from app.services.rag.embedding import embed_batch

    await embed_batch(key, n, files)


# Registered only where the service is: elsewhere the task reaches nothing.
if present("app.services.rag"):
    embed_files_task = broker.task(timeout=SLOW_SECONDS)(embed_files_task)


async def run_evals_task(
    job_id: str, name: str, model: str | None, note: str | None
) -> dict:
    """Run and keep an eval dataset; each case lands in the shared job store.
    The AI service is imported lazily, as the documents one is."""
    from app.services.ai.service import run_evals_job

    return await run_evals_job(job_id, name, model, note)


async def generate_evals_task(
    job_id: str, name: str, about: str, cases: int, like: str | None
) -> dict:
    """Write an eval dataset with the model, run it once and keep what held."""
    from app.services.ai.service import generate_evals_job

    return await generate_evals_job(job_id, name, about, cases, like)


# Registered only where evals keep their runs: elsewhere it reaches nothing.
if present("app.services.ai.domains.evals.jobs"):
    run_evals_task = broker.task(timeout=SLOW_SECONDS, retry_on_error=False)(
        run_evals_task
    )
    generate_evals_task = broker.task(timeout=SLOW_SECONDS, retry_on_error=False)(
        generate_evals_task
    )


# The scheduled service jobs, bound here so the registry sees them as this
# queue's tasks. The scheduler enqueues them by these names.
globals().update(service_job_tasks(broker))
