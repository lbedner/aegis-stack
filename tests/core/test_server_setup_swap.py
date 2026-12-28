"""Server setup adds swap on small boxes (aegis-stack#1559).

A 2 GB box builds the image on the server beside the running stack; with
no swap an OOM kill has nothing to fall back on. The step runs on every
``aegis deploy-setup`` and first boot, so it has to be idempotent.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from aegis.core.component_files import get_copier_defaults, get_template_path
from aegis.core.render_diff import build_template_env

# A box whose swap is the names in ``on``, and what is done to it.
BOX = """set -euo pipefail
swapon() { case "$1" in --show*) cat on ;; *) echo "$1" | tee -a on >> done ;; esac; }
fallocate() { echo "fallocate $2" >> done; touch "$3"; }
mkswap() { echo mkswap >> done; }
sysctl() { :; }
"""


def _script() -> str:
    path = "{{ project_slug }}/scripts/server-setup.sh.jinja"
    template = build_template_env(get_template_path()).get_template(path)
    return template.render(get_copier_defaults() | {"include_ingress": True})


def test_the_script_parses() -> None:
    result = subprocess.run(
        ["bash", "-n"], input=_script(), capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    ("ram", "had", "size", "last_resort"),
    [
        (2000, "", "2000M", True),
        (3000, "", "2048M", True),
        # It has swap of its own.
        (2000, "/dev/sdb\n", None, True),
        (4096, "", None, False),
    ],
)
def test_a_small_box_gets_swap_once(
    ram: int, had: str, size: str | None, last_resort: bool, tmp_path: Path
) -> None:
    step = _script().split("\nSWAPFILE=")[1].split("# VERIFICATION")[0]
    swappiness = "/etc/sysctl.d/99-swappiness.conf"
    for path in ("/swapfile", "/proc/meminfo", "/etc/fstab", swappiness):
        step = step.replace(path, Path(path).name)
    assert "/etc/" not in step  # nothing here reaches this machine
    (tmp_path / "meminfo").write_text(f"MemTotal: {ram * 1024} kB\n")
    (tmp_path / "on").write_text(had)
    for name in ("fstab", "done"):
        (tmp_path / name).touch()

    for _ in range(2):
        script = f"{BOX}SWAPFILE={step}"
        subprocess.run(["bash", "-c", script], cwd=tmp_path, check=True)

    made = [f"fallocate {size}", "mkswap", "swapfile"] if size else []
    assert (tmp_path / "done").read_text().splitlines() == made
    mounted = "swapfile none swap sw 0 0\n" if size else ""
    assert (tmp_path / "fstab").read_text() == mounted
    kept = tmp_path / "99-swappiness.conf"
    assert kept.exists() is last_resort
    assert not last_resort or kept.read_text() == "vm.swappiness=10\n"
