"""A deploy's server, answering without one."""

import subprocess
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml

from aegis.commands import deploy
from tests._files import write_tree

# An env file a deploy agrees to ship.
SAFE_ENV = "APP_ENV=prod\nSECRET_KEY=k3y\n"


def done(
    stdout: str = "", code: int = 0, stderr: str = ""
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], code, stdout, stderr)


def deploy_config(root: Path, **config: Any) -> Path:
    """A project with this in its ``.aegis/deploy.yml``."""
    write_tree(root, {".aegis/deploy.yml": yaml.safe_dump(config)})
    return root


def bash(command: str) -> subprocess.CompletedProcess[str]:
    """The command run for real, on this machine."""
    return subprocess.run(["bash", "-c", command], capture_output=True, text=True)


def on_server(
    monkeypatch: pytest.MonkeyPatch,
    answer: Callable[[str], subprocess.CompletedProcess[str]],
    module: ModuleType = deploy,
) -> list[str]:
    """What the server is sent by ``module``, each command answered with
    ``answer``'s."""
    calls: list[str] = []

    def remote(host: str, user: str, command: str) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return answer(command)

    monkeypatch.setattr(module, "_run_remote_capture", remote)
    monkeypatch.setattr(module, "_run_remote", remote, raising=False)
    return calls


def answering(
    monkeypatch: pytest.MonkeyPatch, *fail: str, code: int = 1, err: str = ""
) -> list[str]:
    """What the server is sent. Every command works but those naming a
    ``fail`` marker."""

    def answer(command: str) -> subprocess.CompletedProcess[str]:
        failed = any(marker in command for marker in fail)
        return done(code=code, stderr=err) if failed else done()

    return on_server(monkeypatch, answer)
