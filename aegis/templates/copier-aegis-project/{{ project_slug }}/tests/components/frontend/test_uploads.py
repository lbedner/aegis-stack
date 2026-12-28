"""The browser upload cycle, minus the browser.

A batch can carry two files with the same local name (a scanner's
default), and the picker reports completions by that name alone. Each
name keeps a queue, so both files land and neither is mistaken for the
other. It reports one complete when the browser has sent the last byte;
the server may still be writing.
"""

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.components.frontend.controls import uploads
from app.components.frontend.controls.uploads import BrowserUploads, settled_upload


@pytest.fixture
def picked(monkeypatch: pytest.MonkeyPatch) -> tuple[BrowserUploads, list]:
    seen: list[tuple[str, bytes]] = []

    async def on_file(name: str, data: bytes) -> None:
        seen.append((name, data))

    up = BrowserUploads(on_file)
    sent: list = []
    up.picker.upload = lambda files: sent.extend(files)  # type: ignore[method-assign]
    monkeypatch.setattr(
        uploads, "signed_upload_url", lambda server_name: f"/u/{server_name}"
    )
    up._on_picked(
        SimpleNamespace(
            files=[SimpleNamespace(name="scan.pdf", size=4) for _ in range(2)]
        )
    )
    assert len(sent) == 2
    return up, seen


def test_same_named_files_each_keep_their_own_upload(picked) -> None:
    up, _ = picked
    assert up.in_flight

    first = up._take("scan.pdf")
    second = up._take("scan.pdf")

    assert first and second and first != second
    assert up._take("scan.pdf") is None
    assert not up.in_flight


def test_an_arrived_upload_is_read_handed_over_and_removed(
    picked, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    up, seen = picked
    monkeypatch.setattr(uploads, "dashboard_upload_dir", lambda: tmp_path)
    server_name, _ = up._in_flight["scan.pdf"][0]
    late = _write_in_parts(tmp_path / server_name, b"%PDF")

    async def arrive() -> None:
        await asyncio.gather(up._arrived("scan.pdf"), late)

    asyncio.run(arrive())

    assert seen == [("scan.pdf", b"%PDF")]
    assert not (tmp_path / server_name).exists()
    assert up.in_flight  # the second scan.pdf is still coming


async def _write_in_parts(path: Path, *parts: bytes) -> None:
    for part in parts:
        await asyncio.sleep(0.05)
        with path.open("ab") as file:
            file.write(part)


@pytest.mark.parametrize("parts", [(b"all",), (b"in ", b"two ", b"parts")])
async def test_a_late_upload_is_read_whole_then_removed(
    tmp_path: Path, parts: tuple[bytes, ...]
) -> None:
    target = tmp_path / "late.csv"
    writing = asyncio.create_task(_write_in_parts(target, *parts))

    whole = b"".join(parts)
    assert await settled_upload(target, len(whole), attempts=20, pause=0.01) == whole
    assert not target.exists()
    await writing


@pytest.mark.parametrize("landed", [None, b"", b"hal"])
async def test_an_upload_that_never_comes_whole_is_none(
    tmp_path: Path, landed: bytes | None
) -> None:
    target = tmp_path / "half.csv"
    if landed is not None:
        target.write_bytes(landed)

    assert await settled_upload(target, 4, attempts=3, pause=0.01) is None
    assert not target.exists()


def test_an_upload_that_reports_an_error_is_dropped(
    picked, monkeypatch: pytest.MonkeyPatch
) -> None:
    up, seen = picked
    said: list[str] = []
    monkeypatch.setattr(up, "_error", said.append)

    for _ in range(2):
        up._on_progress(
            SimpleNamespace(file_name="scan.pdf", error="too big", progress=None)
        )

    assert said == ["Upload failed: too big"] * 2
    assert seen == [] and not up.in_flight
