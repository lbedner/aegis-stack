"""The providers this app has, by name."""

from app.services.tracker.adapters import github
from app.services.tracker.adapters.base import Provider, SourceNameError

PROVIDERS: dict[str, Provider] = {github.PROVIDER.name: github.PROVIDER}


def provider_for(name: str) -> Provider:
    if (found := PROVIDERS.get(name)) is None:
        raise SourceNameError(
            f"No provider called {name}: there is {', '.join(PROVIDERS)}"
        )
    return found
