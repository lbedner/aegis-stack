"""Tests for ``scripts/vendor_file_icons.py``."""

import json
from pathlib import Path

import pytest

from scripts import vendor_file_icons


def test_vendor_includes_light_variants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``vendor()`` copies ``light`` maps and their SVGs into ``target``."""
    fake_theme = {
        "file": "_file",
        "fileNames": {"dockerfile": "_docker", "sconstruct": "_scons"},
        "fileExtensions": {"py": "_python", "jinja": "_jinja"},
        "light": {
            "fileNames": {"sconstruct": "_scons_light"},
            "fileExtensions": {"jinja": "_jinja_light"},
        },
        "iconDefinitions": {
            "_file": {"iconPath": "./../icons/file.svg"},
            "_docker": {"iconPath": "./../icons/docker.svg"},
            "_scons": {"iconPath": "./../icons/scons.svg"},
            "_python": {"iconPath": "./../icons/python.svg"},
            "_jinja": {"iconPath": "./../icons/jinja.svg"},
            "_scons_light": {"iconPath": "./../icons/scons_light.svg"},
            "_jinja_light": {"iconPath": "./../icons/jinja_light.svg"},
        },
    }
    fake_files = {
        "dist/material-icons.json": json.dumps(fake_theme).encode(),
        "LICENSE": b"MIT",
        "icons/file.svg": b"<svg>file</svg>",
        "icons/docker.svg": b"<svg>docker</svg>",
        "icons/scons.svg": b"<svg>scons</svg>",
        "icons/python.svg": b"<svg>python</svg>",
        "icons/jinja.svg": b"<svg>jinja</svg>",
        "icons/scons_light.svg": b"<svg>scons_light</svg>",
        "icons/jinja_light.svg": b"<svg>jinja_light</svg>",
    }
    monkeypatch.setattr(vendor_file_icons, "_package", lambda _version: fake_files)

    count = vendor_file_icons.vendor(version="0.0.0", target=tmp_path)
    assert count == 7

    manifest = json.loads((tmp_path / "icons.json").read_text())
    assert manifest["light"] == {
        "fileNames": {"sconstruct": "scons_light"},
        "fileExtensions": {"jinja": "jinja_light"},
    }
    for stem in ("scons_light", "jinja_light"):
        assert (tmp_path / f"{stem}.svg").is_file()


def test_vendored_manifest_has_light_variants_and_svgs() -> None:
    """The checked-in vendored ``icons.json`` includes ``light`` and all SVGs."""
    target = vendor_file_icons.TARGET
    manifest = json.loads((target / "icons.json").read_text())
    light = manifest["light"]
    assert light["fileExtensions"]["jinja"] == "jinja_light"
    assert light["fileNames"]["sconstruct"] == "scons_light"

    light_stems = {
        *light.get("fileNames", {}).values(),
        *light.get("fileExtensions", {}).values(),
    }
    for stem in light_stems:
        assert (target / f"{stem}.svg").is_file(), f"Missing {stem}.svg"
