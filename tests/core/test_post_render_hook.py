"""What a spec declares beside its files: ``post_render``, the transform run
once they are on disk, and the answers its removal reverts.

The worker needs the first: its templates ship each backend's files side by
side, and the chosen one is renamed onto the canonical names. No file list
or render diff can say a rename.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from aegis.core.components import COMPONENTS
from aegis.core.manual_updater import ManualUpdater
from aegis.core.plugins.spec import PluginKind, PluginSpec
from tests._files import write_tree

WORKER = "app/components/worker"
# Each backend's files; arq's are at the canonical names already.
VARIANTS = {
    f"{WORKER}/queues/__init__.py": "",
    f"{WORKER}/queues/system.py": "arq",
    f"{WORKER}/queues/system_dramatiq.py": "dramatiq",
    f"{WORKER}/queues/system_taskiq.py": "taskiq",
    f"{WORKER}/pools.py": "arq",
    f"{WORKER}/pools_dramatiq.py": "dramatiq",
    f"{WORKER}/pools_taskiq.py": "taskiq",
}
# arq's CLI cannot start its own event loop on Python 3.14; the others start
# theirs, and an import of ``arq`` would fail in their stacks.
ARQ_ONLY = (
    "app/entrypoints/worker.py",
    "tests/components/test_worker_entrypoint.py",
    f"{WORKER}/arq_hooks.py",
)


@pytest.fixture
def project(tmp_path: Path) -> ManualUpdater:
    """A project on disk that says nothing but its name."""
    (tmp_path / ".copier-answers.yml").write_text("project_slug: demo-project\n")
    return ManualUpdater(tmp_path)


@pytest.mark.parametrize("backend", ["arq", "dramatiq", "taskiq"])
def test_the_worker_keeps_the_chosen_backends_files(
    project: ManualUpdater, backend: str
) -> None:
    root = project.project_path
    write_tree(root, VARIANTS | dict.fromkeys(ARQ_ONLY, "arq"))

    project._run_post_render_hook("worker", {"worker_backend": backend})

    left = {str(p.relative_to(root)): p.read_text() for p in root.rglob("*.py")}
    assert left == {
        f"{WORKER}/queues/__init__.py": "",
        f"{WORKER}/queues/system.py": backend,
        f"{WORKER}/pools.py": backend,
        **(dict.fromkeys(ARQ_ONLY, "arq") if backend == "arq" else {}),
    }


def test_any_spec_may_declare_a_hook(
    project: ManualUpdater, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[object] = []
    for name, hook in {
        "hooked": lambda *given: calls.append(given),
        "plain": None,
    }.items():
        spec = PluginSpec(
            name=name, kind=PluginKind.COMPONENT, description="", post_render=hook
        )
        monkeypatch.setitem(COMPONENTS, name, spec)
        project._run_post_render_hook(name, {"asked": name})
    assert calls == [(project.project_path, {"asked": "hooked"})]


@pytest.mark.parametrize(
    ("component", "reverted"),
    [("scheduler", {"scheduler_backend": "memory"}), ("redis", {})],
)
def test_a_removal_reverts_what_the_spec_declares(
    project: ManualUpdater, component: str, reverted: dict[str, str]
) -> None:
    before = {"scheduler_backend": "postgres", f"include_{component}": False}
    after = project._apply_removal_answer_resets(component, before)
    assert after == before | reverted


def test_the_updater_names_no_component_to_do_either() -> None:
    source = Path("aegis/core/manual_updater.py").read_text()
    assert "ComponentNames.WORKER" not in source
    assert "SCHEDULER_WITH_PERSISTENCE" not in source
