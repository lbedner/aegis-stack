"""Every add and remove writes the shared files the new stack needs.

``aegis add ingress`` left ``docker-compose.prod.yml`` and two more empty for
good: each is gated whole on ingress, and the engine took the empty file init
had left for the user's own. So no file is named here: whatever a part
changes, in either direction, has to end up written.

Nothing is generated; what init leaves on disk is imitated.
``tests/cli/test_add_command.py`` does it on a real project.
"""

import pytest

from aegis.core.render_diff import FileAction, RenderDiffEngine
from tests.core.conftest import maximal_answers, minimal_answers, optional_parts

WRITES = {FileAction.CREATE, FileAction.OVERWRITE, FileAction.MERGE}


def _as_init_leaves_it(rendered: str, path: str) -> str | None:
    """A gate around a whole file still ends its line, so Copier writes that
    one byte. Only the Python ones are swept up after."""
    return rendered or (None if path.endswith(".py") else "\n")


@pytest.mark.parametrize("change", ["add", "add to a full stack", "remove"])
@pytest.mark.parametrize("part", optional_parts())
def test_nothing_it_changes_is_left_as_it_was(
    template_engine: RenderDiffEngine,
    shared_files: list[str],
    part: str,
    change: str,
) -> None:
    removed = change == "remove"
    allowed = WRITES | ({FileAction.DELETE} if removed else set())
    before, after = minimal_answers(), minimal_answers(part)
    if change == "add to a full stack":
        # Some of what it changes is there only beside another part.
        before, after = maximal_answers(part), maximal_answers()
    elif removed:
        before, after = after, before

    left = []
    for path in shared_files:
        base, ours = (template_engine._render(path, a) for a in (before, after))
        if base == ours:
            continue
        file = template_engine.project_path / path
        file.parent.mkdir(parents=True, exist_ok=True)
        if (there := _as_init_leaves_it(base, path)) is not None:
            file.write_text(there)
        policy = template_engine.policy_for(path)
        action = template_engine._classify(path, base, ours, file, policy).action
        file.unlink(missing_ok=True)
        if action not in allowed and (ours or removed):
            left.append((path, action))
    assert left == []
