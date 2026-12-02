"""Simple system maintenance tasks for the system worker."""

import asyncio
from datetime import UTC, datetime
import sys
from typing import Any

from app.core.log import logger


async def system_health_check(ctx: dict[str, Any]) -> dict[str, str]:
    """Verify worker connectivity and responsiveness.

    Returns a timestamped health status to confirm the worker process
    is alive and can execute tasks. Used by the scheduler for periodic
    liveness monitoring.
    """
    logger.debug("Running system health check task")

    # Simple health check - just return current timestamp
    return {
        "status": "healthy",
        "timestamp": datetime.now(UTC).isoformat(),
        "task": "system_health_check",
    }


async def measure_load_costs() -> None:
    """``load_cost.measure`` in a Python that exits, so this worker keeps
    nothing it imports (the project's index, the system service). Cut
    short (the worker's time limit), the child goes too: left measuring, it
    would run beside the next pass."""
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "app.services.system.load_cost"
    )
    try:
        code = await process.wait()
    finally:
        if process.returncode is None:
            process.kill()
    if code != 0:
        raise RuntimeError("Measuring load costs failed (its error is above)")


async def measure_load_cost_task(ctx: dict[str, Any]) -> None:
    """What each part costs the webserver to load (``measure_load_costs``)."""
    await measure_load_costs()


async def cleanup_temp_files(ctx: dict[str, Any]) -> dict[str, str]:
    """Remove stale temporary files from the working directory.

    Placeholder for application-specific cleanup logic. Scans for
    expired temp files, upload artifacts, and cache entries.
    """
    logger.info("Running temp file cleanup task")

    # Placeholder for actual cleanup logic
    await asyncio.sleep(0.1)  # Simulate some work

    return {
        "status": "completed",
        "timestamp": datetime.now(UTC).isoformat(),
        "task": "cleanup_temp_files",
    }
