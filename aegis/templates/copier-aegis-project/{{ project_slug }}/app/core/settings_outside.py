"""Outside systems' settings, shared by all stacks: Supabase's (read where the
stack has a database to keep it in: ``app.services.system.supabase_twin``) and
what GitHub signs with."""

from pydantic_settings import BaseSettings


class OutsideSystemSettings(BaseSettings):
    # An outside Supabase project read into the twin, from .env or the store.
    SUPABASE_URL: str | None = None
    SUPABASE_KEY: str | None = None
    SUPABASE_NAME: str | None = None
    SUPABASE_SCHEMAS: str | None = None
    SUPABASE_REGISTRY: str | None = None
    # What GitHub signs the events it sends with (``app.core.webhooks``).
    GITHUB_WEBHOOK_SECRET: str | None = None
