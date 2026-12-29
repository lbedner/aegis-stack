"""A generated project's compose files, rendered and read as Compose reads
them: YAML with Compose's ``!override`` tag (the dev overlay's ports in
place of the base file's), which a plain YAML loader refuses. And its
entrypoint, rendered and run with stand-ins for the programs it starts."""

import ast
import functools
import json
import subprocess
import tomllib
from pathlib import Path
from typing import Any

import yaml
from jinja2 import Environment

from aegis.core.component_files import get_copier_defaults, get_template_path
from aegis.core.render_diff import build_template_env


class _Loader(yaml.SafeLoader):
    pass


_Loader.add_constructor("!override", _Loader.construct_sequence)


@functools.cache
def _environment() -> Environment:
    return build_template_env(get_template_path())


defaults = functools.cache(get_copier_defaults)


def render(name: str, **overrides: Any) -> str:
    """The project file ``name`` (``docker-compose.dev.yml.jinja``) rendered
    with the copier defaults and ``overrides``."""
    context = {**defaults(), "project_slug": "demo", **overrides}
    return _environment().get_template(f"{{{{ project_slug }}}}/{name}").render(context)


def assigned(source: str, name: str) -> ast.expr | None:
    """What ``source`` sets ``name`` to, or ``None`` where it does not."""
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Assign | ast.AnnAssign):
            target = node.target if isinstance(node, ast.AnnAssign) else node.targets[0]
            if ast.unparse(target) == name:
                return node.value
    return None


def setting(name: str, key: str, **overrides: Any) -> Any:
    """The literal that the file ``name``, rendered, sets ``key`` to."""
    value = assigned(render(name, **overrides), key)
    assert value is not None, f"{name} sets no {key}"
    return ast.literal_eval(value)


def load(text: str) -> Any:
    """``text`` (a rendered compose file) as data, ``!override`` read."""
    return yaml.load(text, Loader=_Loader)  # noqa: S506 - a SafeLoader subclass


def compose(overlay: str = "", /, **overrides: Any) -> dict[str, Any]:
    """The project's compose file, or its ``dev`` or ``prod`` overlay."""
    name = f"docker-compose{overlay and '.'}{overlay}.yml.jinja"
    return load(render(name, **overrides))


def app_services(compose: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Those of ``compose`` that run the app's own image."""
    image = compose["x-app"]["image"]
    services = compose["services"].items()
    found = {name: each for name, each in services if each.get("image") == image}
    assert "webserver" in found
    return found


def pyproject(**overrides: Any) -> dict[str, Any]:
    return tomllib.loads(render("pyproject.toml.jinja", **overrides))


def generated_ci(**overrides: Any) -> dict[str, Any]:
    """The project's CI workflow."""
    return yaml.safe_load(render(".github/workflows/ci.yml.jinja", **overrides))


# The programs an entrypoint may start, each stood in for by a script that
# records its call.
STUBS = ("uv", "python", "watchfiles", "taskiq", "dramatiq")


def entrypoint_calls(
    tmp_path: Path, role: list[str], env: dict[str, str], **ctx: Any
) -> list[dict]:
    """Run the entrypoint for ``role``; return each stub call in order."""
    script = tmp_path / "entrypoint.sh"
    script.write_text(render("scripts/entrypoint.sh.jinja", **ctx))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    log = tmp_path / "calls.jsonl"
    for name in STUBS:
        stub = bin_dir / name
        stub.write_text(
            "#!/bin/bash\n"
            f'printf \'{{"cmd": "{name}", "pid": %s, "args": "%s"}}\\n\' '
            f'"$$" "$*" >> "{log}"\n'
        )
        stub.chmod(0o755)
    proc = subprocess.Popen(
        ["bash", str(script), *role],
        env={
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "DOCKER_CONTAINER": "true",
            "HOME": str(tmp_path),
            **env,
        },
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    _, err = proc.communicate(timeout=30)
    assert proc.returncode == 0, err.decode()
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    for call in calls:
        call["exec"] = call["pid"] == proc.pid
    return calls
