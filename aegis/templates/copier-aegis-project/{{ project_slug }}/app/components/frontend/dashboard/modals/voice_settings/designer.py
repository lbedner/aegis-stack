"""A voice profile's editor in the voice tab, as the htmx Overseer's (one
profile opened from the list, ``profiles``), a step at a time over the
API (``/api/v1/voice/design``), drawn from the designer's view as it
comes: every pick and filter asks the server again. Voice: who it is
(narrowed by gender, tone and accent; a provider without its key one
line). Model: one of those that say it, each with its facts
(``fitting.fit_steps``). Delivery: a style,
the speed, and the dials and anything extra under Fine-tune, off on a
model that ignores them. Review: what gets sent, heard unsaved, saved.
Every step plays the design as chosen so far."""

from collections.abc import Callable
from typing import Any
from urllib.parse import urlencode

import flet as ft

from app.components.frontend.controls import (
    BodyText,
    H3Text,
    NativeDropdown,
    SecondaryText,
    WarningText,
)
from app.components.frontend.controls.buttons import PulseButton
from app.components.frontend.controls.provider_icon import ProviderIcon
from app.components.frontend.theme import AegisTheme as Theme

from .controls import API, api, play, preview
from .voice_search import SENT, accent_choices, accent_picked, ticked


class VoiceEditor(ft.Column):
    """One profile's editor, a step at a time; ``back`` returns to the list."""

    def __init__(self, profile_id: int, back: Callable[[], None]) -> None:
        super().__init__(spacing=Theme.Spacing.MD)
        self._profile_id, self._back = profile_id, back
        self._view: dict[str, Any] = {}
        self._step = "voice"
        # Whether Fine-tune is open: every pick redraws the editor.
        self._tuning = False
        self._held: list[ft.Audio] = []

    def _api(self) -> Any:
        return api(self.page)

    async def load(self, query: dict[str, Any]) -> None:
        query = {"profile": str(self._profile_id)} | query
        view = await self._api().get(f"{API}/design?{urlencode(query, doseq=True)}")
        if isinstance(view, dict):
            if not self._view:  # opened to edit: Fine-tune open where tuned
                self._tuning = view["tuned"]
            self._show(view)

    def _query(self, **picks: Any) -> dict[str, Any]:
        """The design and the search as the server reads them, ``picks``
        over them (a filter's values a list)."""
        view, find = self._view, self._view["find"]
        return view["form"] | find["filters"] | {SENT: "1", "q": find["q"]} | picks

    def _pick(self, **picks: Any) -> None:
        """A pick or a filter asks the server again: the voices narrowed,
        the dials a style sets, what gets sent rewritten."""
        self.page.run_task(self.load, self._query(**picks))

    def _go(self, step: str) -> None:
        self._step = step
        self._show(self._view)

    def _show(self, view: dict[str, Any]) -> None:
        self._view = view
        body = {
            "voice": self._who,
            "model": self._model,
            "delivery": self._how,
            "review": self._review,
        }
        self._step = view["lands"][self._step]
        self.controls = [self._head(), body[self._step](), self._nav()]
        if self.page:
            self.update()

    def _choose(
        self, label: str, choices: dict[str, str], value: str, on: Any, width: int = 200
    ) -> ft.Control:
        return NativeDropdown(
            label=label,
            options=[ft.dropdown.Option(k, v) for k, v in choices.items()],
            value=value,
            width=width,
            on_change=lambda e: on(e.control.value or ""),
        )

    def _head(self) -> ft.Control:
        steps = self._view["steps"]
        return ft.Column(
            [
                ft.Row(
                    [
                        ft.TextButton(
                            "Profiles",
                            icon=ft.Icons.ARROW_BACK,
                            on_click=lambda _: self._back(),
                        ),
                        H3Text(self._view["profile"]["name"]),
                        SecondaryText(
                            "In use" if self._view["profile"]["is_active"] else ""
                        ),
                    ]
                ),
                ft.Row(
                    [
                        ft.TextButton(
                            f"{i}. {label}",
                            style=ft.ButtonStyle(
                                color=Theme.Colors.SUCCESS
                                if key == self._step
                                else None
                            ),
                            on_click=lambda _, key=key: self._go(key),
                        )
                        for i, (key, label) in enumerate(steps.items(), 1)
                    ]
                    + [
                        SecondaryText(
                            f"step {list(steps).index(self._step) + 1} of {len(steps)}"
                        )
                    ]
                ),
            ],
            spacing=0,
        )

    def _who(self) -> ft.Control:
        view, find = self._view, self._view["find"]
        options = find["options"]
        listed = ([view["chosen"]] if view["chosen"] else []) + find["cards"]
        more = find["matched"] - len(find["cards"])
        return ft.Column(
            [
                ft.Row(
                    [
                        ft.TextField(
                            label="Search voices",
                            value=find["q"],
                            width=220,
                            dense=True,
                            on_submit=lambda e: self._pick(q=e.control.value or ""),
                        ),
                        *(
                            self._choose(
                                label,
                                {"": "Any"}
                                | {o["value"]: o["label"] for o in options[key]},
                                ticked(options[key]),
                                lambda v, name=name: self._pick(
                                    **{name: [v] if v else []}
                                ),
                                width=170,
                            )
                            for key, name, label in (
                                ("provider", "provider", "Provider"),
                                ("gender", "gender", "Gender"),
                                ("family", "family", "Tone"),
                            )
                        ),
                        self._choose(
                            "Accent",
                            accent_choices(options["accent"]),
                            ticked(options["accent"], named=True),
                            lambda v: self._pick(**accent_picked(v)),
                            width=220,
                        ),
                    ],
                    wrap=True,
                    spacing=Theme.Spacing.MD,
                ),
                *(
                    SecondaryText(
                        f"{lock['voices']} {lock['provider_name']} voices are "
                        f"locked: {lock['needs']}."
                    )
                    for lock in view["locked"]
                ),
                ft.RadioGroup(
                    value=view["voice"],
                    on_change=lambda e: self._pick(voice=e.control.value),
                    content=ft.Column(
                        [
                            ft.Row(
                                [
                                    ft.Radio(value=v["id"], width=32),
                                    ProviderIcon(
                                        v["provider_name"],
                                        view["logos"]
                                        .get(v["provider"], {})
                                        .get("icon"),
                                    ),
                                    BodyText(v["name"], width=170),
                                    SecondaryText(v["detail"], expand=True),
                                    ft.IconButton(
                                        ft.Icons.VOLUME_UP,
                                        icon_size=16,
                                        tooltip="Listen",
                                        on_click=lambda _, v=v: play(
                                            self.page,
                                            self._held,
                                            preview(v["id"], view["model"]),
                                        ),
                                    ),
                                ],
                                data="chosen" if v is view["chosen"] else None,
                            )
                            for v in listed
                        ],
                        spacing=0,
                    ),
                ),
                SecondaryText(
                    "No other voice matches all of those: clear a filter or the search.",
                    visible=not find["cards"],
                ),
                SecondaryText(
                    f"The first {len(find['cards'])} of {find['matched']:,}; "
                    "search or narrow to see the rest.",
                    visible=more > 0,
                ),
                SecondaryText(
                    view["spoken_on"], visible=bool(view["spoken_on"]), data="spoken_on"
                ),
                self._hear(),
            ],
            spacing=Theme.Spacing.SM,
        )

    def _ignores(self) -> ft.Control:
        """Why the model takes none of her delivery (``fitting.ignores``)."""
        said = self._view["ignores"]
        return WarningText(said, visible=bool(said), data="ignores")

    def _model(self) -> ft.Control:
        """The models that say the voice, each with its facts."""
        view = self._view
        return ft.Column(
            [
                ft.RadioGroup(
                    value=view["model"],
                    on_change=lambda e: self._pick(model=e.control.value),
                    content=ft.Column(
                        [
                            ft.Row(
                                [
                                    ft.Radio(value=m["id"], label=m["name"], width=260),
                                    SecondaryText(
                                        m["facts"], expand=True, data="facts"
                                    ),
                                ]
                            )
                            for m in view["models"]
                        ],
                        spacing=0,
                    ),
                ),
                self._hear(),
            ],
            spacing=Theme.Spacing.SM,
        )

    def _hear(self) -> ft.Control:
        """The design as chosen so far, heard unsaved: on every step."""
        return ft.IconButton(
            ft.Icons.VOLUME_UP,
            icon_size=16,
            tooltip="Listen",
            data="hear",
            on_click=lambda _: self.page.run_task(self._listen),
        )

    def _speed(self, view: dict[str, Any]) -> ft.Control:
        """The speed slider, over the speeds the model takes; nothing for a
        model with no speed (Gemini)."""
        if not view["speed_range"]:
            return ft.Row(visible=False)
        low, high = view["speed_range"]
        return ft.Row(
            [
                SecondaryText(f"Speed ({view['speed_span']})"),
                ft.Slider(
                    min=low,
                    max=high,
                    value=view["speed"],
                    divisions=int((high - low) / 0.05),
                    label="{value}",
                    width=300,
                    on_change_end=lambda e: self._pick(speed=round(e.control.value, 2)),
                ),
            ]
        )

    def _how(self) -> ft.Control:
        view, delivery, chosen = (
            self._view,
            self._view["delivery"],
            self._view["chosen"],
        )
        off = bool(view["ignores"])
        dials = [
            self._choose(
                name.title(),
                choices,
                delivery[name],
                lambda v, name=name: self._pick(**{name: v}),
                width=150,
            )
            for name, choices in view["dials"].items()
        ]
        # On any model (``delivery.wording``).
        writes = self._choose(
            "Writes",
            view["writes"],
            delivery["writes"],
            lambda v: self._pick(writes=v),
            width=150,
        )
        return ft.Column(
            [
                ft.Row(
                    [
                        SecondaryText("Voice"),
                        BodyText(chosen["name"] if chosen else view["voice"]),
                        SecondaryText(
                            f"{chosen['detail']} · on {view['model']}" if chosen else ""
                        ),
                        self._hear(),
                    ],
                    data="chosen",
                ),
                self._ignores(),
                ft.RadioGroup(
                    value=delivery["style"] or "",
                    disabled=off,
                    on_change=lambda e: self._pick(style=e.control.value),
                    content=ft.Column(
                        [
                            ft.Row(
                                [
                                    ft.Radio(
                                        value=key, label=style["label"], width=220
                                    ),
                                    SecondaryText(style["sounds"], expand=True),
                                ]
                            )
                            for key, style in view["styles"].items()
                        ],
                        spacing=0,
                    ),
                ),
                writes,
                self._speed(view),
                ft.ExpansionTile(
                    title=SecondaryText(f"Fine-tune ({view['tuning_note']})"),
                    initially_expanded=self._tuning,
                    on_change=lambda e: setattr(self, "_tuning", e.data == "true"),
                    controls=[
                        ft.Row(
                            dials, wrap=True, spacing=Theme.Spacing.MD, disabled=off
                        ),
                        SecondaryText(
                            f"On {view['model']} the accent comes with the voice: "
                            "pick a voice by accent on the Voice step.",
                            visible=not view["steers_accent"],
                        ),
                        ft.TextField(
                            visible=not off,
                            label="Anything else (pronunciation, words to avoid, how to open)",
                            value=delivery["extra"] or "",
                            multiline=True,
                            min_lines=2,
                            on_blur=lambda e: self._pick(extra=e.control.value or ""),
                        ),
                    ],
                ),
            ],
            spacing=Theme.Spacing.SM,
        )

    def _review(self) -> ft.Control:
        view, chosen = self._view, self._view["chosen"]
        style = view["styles"][view["delivery"]["style"] or ""]
        return ft.Column(
            [
                BodyText(f"Voice: {chosen['name'] if chosen else view['voice']}"),
                BodyText(f"Model: {view['model']}"),
                self._ignores(),
                BodyText(f"Style: {style['label']}"),
                BodyText(f"Speed: {view['speed']}", visible=bool(view["speed_range"])),
                SecondaryText("What gets sent"),
                ft.Container(
                    BodyText(view["instructions"], size=12, selectable=True),
                    border=ft.border.all(1, ft.Colors.OUTLINE),
                    border_radius=4,
                    padding=Theme.Spacing.SM,
                ),
                ft.Row(
                    [
                        PulseButton(
                            on_click_callable=self._listen,
                            text="Listen",
                            variant="muted",
                        ),
                        PulseButton(on_click_callable=self._save, text="Save"),
                    ],
                    spacing=Theme.Spacing.MD,
                ),
            ],
            spacing=Theme.Spacing.SM,
        )

    def _nav(self) -> ft.Control:
        labels = self._view["steps"]
        back, ahead = self._view["around"][self._step]
        return ft.Row(
            [
                ft.TextButton(
                    f"Back: {labels[back]}" if back else "",
                    visible=bool(back),
                    on_click=lambda _: self._go(back),
                ),
                ft.TextButton(
                    f"Next: {labels[ahead]}" if ahead else "",
                    visible=bool(ahead),
                    on_click=lambda _: self._go(ahead),
                ),
            ],
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
        )

    async def _listen(self) -> None:
        """The design as it stands, heard unsaved."""
        play(
            self.page,
            self._held,
            f"{API}/design/preview?{urlencode(self._view['form'])}",
        )

    async def _save(self) -> None:
        view = self._view
        body = {
            "voice": view["voice"],
            "model": view["model"],
            "delivery": view["delivery"],
            "speed": view["speed"],
        }
        saved = await self._api().post(
            f"{API}/design?profile={view['profile']['id']}", json=body
        )
        if isinstance(saved, dict):
            self._back()
