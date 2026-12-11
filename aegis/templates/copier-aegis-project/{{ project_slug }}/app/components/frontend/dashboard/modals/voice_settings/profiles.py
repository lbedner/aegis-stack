"""The voice tab's Profiles view, as the htmx Overseer's Voice > Profiles:
every voice profile as Speaks as shows it (``/api/v1/voice/design/profiles``),
each to hear, edit, copy or put in use, and a new one made blank; Edit
opens the profile's editor (``designer``)."""

from typing import Any

import flet as ft

from app.components.frontend.controls import (
    DataTable,
    DataTableColumn,
    SecondaryText,
)
from app.components.frontend.controls.buttons import PulseButton
from app.components.frontend.theme import AegisTheme as Theme

from .controls import API, api, play
from .designer import VoiceEditor

COLUMNS = [
    DataTableColumn("Profile", width=160, style="primary"),
    DataTableColumn("Voice", width=180),
    DataTableColumn("Model", width=160, style="secondary"),
    DataTableColumn("Engine", width=160, style="secondary"),
    DataTableColumn("Delivery", width=160, style="secondary"),
    DataTableColumn("Speed", width=70, style="secondary"),
    DataTableColumn("Cost", width=120, style="secondary"),
    DataTableColumn("", sortable=False),
]


class VoiceProfiles(ft.Column):
    """Every profile at a glance, or the one being edited."""

    def __init__(self) -> None:
        super().__init__(spacing=Theme.Spacing.MD, scroll=ft.ScrollMode.AUTO)
        self._held: list[ft.Audio] = []
        self._name = ft.TextField(hint_text="New profile's name", dense=True, width=240)

    def did_mount(self) -> None:
        self.page.run_task(self._list)

    async def _list(self) -> None:
        found = await api(self.page).get(f"{API}/design/profiles")
        rows = found if isinstance(found, list) else []
        self.controls = [
            DataTable(
                columns=COLUMNS, rows=[self._cells(p) for p in rows], row_padding=6
            ),
            ft.Row(
                [
                    self._name,
                    PulseButton(on_click_callable=self._make, text="New profile"),
                    SecondaryText("starts blank, at its voice; Duplicate copies one"),
                ],
                spacing=Theme.Spacing.MD,
            ),
        ]
        if self.page:
            self.update()

    def _cells(self, p: dict[str, Any]) -> list[Any]:
        """A profile's row: its name, voice and kind, model, engine (an icon
        for where it runs), delivery, speed and cost; then whether it can
        be heard now (Use this one where it can and is not in use, else
        its state and why), Listen, Edit and Duplicate."""
        engine = ft.Row(
            [
                ft.Icon(ft.Icons.COMPUTER if p["local"] else ft.Icons.CLOUD, size=14),
                SecondaryText(p["engine"]),
            ],
            spacing=4,
        )
        actions = ft.Row(
            [
                SecondaryText(
                    " · ".join(s for s in (p["state"], p["note"]) if s),
                    color=Theme.Colors.SUCCESS if p["active"] else None,
                    visible=not p["picks"],
                ),
                ft.TextButton(
                    "Use this one",
                    visible=p["picks"],
                    on_click=lambda _: self.page.run_task(self._activate, p["id"]),
                ),
                ft.IconButton(
                    ft.Icons.VOLUME_UP,
                    icon_size=16,
                    tooltip="Listen",
                    on_click=lambda _: play(
                        self.page,
                        self._held,
                        f"{API}/design/profiles/{p['id']}/preview",
                    ),
                ),
                ft.TextButton("Edit", on_click=lambda _: self._edit(p["id"])),
                ft.TextButton(
                    "Duplicate",
                    on_click=lambda _: self.page.run_task(
                        self._open, f"{API}/design/profiles/{p['id']}/duplicate"
                    ),
                ),
            ],
            spacing=0,
        )
        return [
            p["name"],
            f"{p['voice']} ({p['kind']})",
            p["model"],
            engine,
            p["delivery"],
            p["speed"],
            p["cost"],
            actions,
        ]

    def _edit(self, profile_id: int) -> None:
        editor = VoiceEditor(profile_id, back=lambda: self.page.run_task(self._list))
        self.controls = [editor]
        self.update()
        self.page.run_task(editor.load, {})

    async def _activate(self, profile_id: int) -> None:
        await api(self.page).post(f"{API}/profiles/{profile_id}/active")
        await self._list()

    async def _make(self) -> None:
        await self._open(
            f"{API}/design/profiles", json={"name": self._name.value or ""}
        )

    async def _open(self, path: str, **sent: Any) -> None:
        """Make a profile at ``path`` and open its editor."""
        made = await api(self.page).post(path, **sent)
        if isinstance(made, dict):
            self._edit(made["id"])
