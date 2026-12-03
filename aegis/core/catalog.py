"""What the selection check reads of the generator: the parts ``aegis init``
offers, the Python versions a stack can target and the blueprints.

``selection``, the resolvers and ``stack_rules`` take the registry from
here and nowhere else, so the generated app runs the same modules over
its own copy of this one, written as data
(``aegis.core.stack_menu_file``).
"""

import functools

from ..config.defaults import DEFAULT_PYTHON_VERSION, SUPPORTED_PYTHON_VERSIONS
from .components import COMPONENTS, CORE_COMPONENTS
from .parts import OLDER_AXES
from .services import SERVICES


@functools.cache
def blueprints() -> dict[str, tuple[str | None, str | None]]:
    """Each blueprint's selection, as ``--components`` and ``--services``."""
    from ..blueprints import BLUEPRINTS, blueprint_selection

    picked = {slug: blueprint_selection(b) for slug, b in sorted(BLUEPRINTS.items())}
    return {
        slug: (",".join(p.components) or None, ",".join(p.services) or None)
        for slug, p in picked.items()
    }


__all__ = [
    "COMPONENTS",
    "CORE_COMPONENTS",
    "DEFAULT_PYTHON_VERSION",
    "OLDER_AXES",
    "SERVICES",
    "SUPPORTED_PYTHON_VERSIONS",
    "blueprints",
]
