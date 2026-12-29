"""`make serve ENGINE=granian` has to reach the webserver container.

Compose does not join lists across a YAML merge key: a service that
declares its own ``environment`` replaces the ``x-app`` anchor's entirely.
The webserver declares one as soon as redis, storage or observability is
in the stack, so the passthrough has to be stated in both places or the
flag silently does nothing on exactly the stacks people run.

Passed by name, with no default: set only when the shell or ``.env`` sets
it, so an engine saved in the Overseer applies when nothing else does.
"""

import pytest

from tests.core._compose import compose


@pytest.mark.parametrize("part", ["", "redis", "storage", "observability"])
def test_the_webserver_sees_the_engine_setting(part: str) -> None:
    stack = compose(**{f"include_{part}": True})
    environment = stack["services"]["webserver"]["environment"]
    # `make serve LOOP=` too.
    assert {"WEBSERVER_ENGINE", "WEBSERVER_LOOP"} <= set(environment)
