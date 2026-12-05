from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest
from prompt_toolkit.formatted_text import fragment_list_to_text
from tfr.plugin_api import PluginRegistrationError, ScreenClearContext, terminal_cell_width

from tfr_plugins_public.melting import render_melting
from tfr_plugins_public.neon_melt import plugin as neon_plugin
from tfr_plugins_public.wax_melt import plugin as wax_plugin


@dataclass
class RegisteredEffect:
    handler: Any
    duration_seconds: float
    frames_per_second: float


class RecordingRegistrar:
    def __init__(self) -> None:
        self.effects: list[RegisteredEffect] = []

    def register_screen_clear_effect(
        self,
        handler: Any,
        *,
        duration_seconds: float,
        frames_per_second: float,
    ) -> None:
        self.effects.append(RegisteredEffect(handler, duration_seconds, frames_per_second))


def context(progress: float, *, seed: int = 7) -> ScreenClearContext:
    return ScreenClearContext(
        lines=("MELTING TERMINAL", "SECOND LINE"),
        width=20,
        progress=progress,
        seed=seed,
    )


@pytest.mark.parametrize("style", ["neon", "wax"])
def test_melting_starts_with_source_and_finishes_empty(style: str) -> None:
    initial = fragment_list_to_text(render_melting(context(0), style))
    finished = fragment_list_to_text(render_melting(context(1), style))

    assert initial == "MELTING TERMINAL\nSECOND LINE"
    assert finished == ""


def test_neon_and_wax_have_distinct_seeded_liquefaction() -> None:
    neon = render_melting(context(0.42, seed=17), "neon")
    wax = render_melting(context(0.42, seed=17), "wax")

    assert neon != wax
    assert any("#5fffff" in style or "#ff5fff" in style for style, text in neon if text.strip())
    assert any("#ffd75f" in style or "#ff8700" in style for style, text in wax if text.strip())
    assert any(glyph in fragment_list_to_text(neon) for glyph in "╎•·~")
    assert any(glyph in fragment_list_to_text(wax) for glyph in "│•●_")


@pytest.mark.parametrize("style", ["neon", "wax"])
@pytest.mark.parametrize("progress", [0, 0.2, 0.5, 0.8, 1])
def test_melting_respects_terminal_width(style: str, progress: float) -> None:
    source = ScreenClearContext(
        lines=("界Ae\u0301", "wide"),
        width=5,
        progress=progress,
        seed=11,
    )

    lines = fragment_list_to_text(render_melting(source, style)).split("\n")

    assert all(terminal_cell_width(line) <= 5 for line in lines)


def test_plugins_register_distinct_default_timings() -> None:
    neon = RecordingRegistrar()
    wax = RecordingRegistrar()

    neon_plugin.register(neon, {})
    wax_plugin.register(wax, {})

    assert neon.effects[0].duration_seconds == 3.0
    assert wax.effects[0].duration_seconds == 3.8
    assert neon.effects[0].frames_per_second == wax.effects[0].frames_per_second == 24
    assert neon.effects[0].handler(context(0.4)) != wax.effects[0].handler(context(0.4))


@pytest.mark.parametrize(
    "plugin",
    [neon_plugin, wax_plugin],
)
@pytest.mark.parametrize(
    "config",
    [
        {"duration_seconds": 0},
        {"duration_seconds": True},
        {"duration_seconds": 61},
        {"frames_per_second": 0.5},
        {"frames_per_second": "24"},
        {"frames_per_second": 31},
        {"unknown": True},
    ],
)
def test_invalid_configuration_is_rejected(plugin: object, config: dict[str, object]) -> None:
    registrar = RecordingRegistrar()

    with pytest.raises(PluginRegistrationError):
        plugin.register(registrar, config)  # type: ignore[attr-defined]

    assert registrar.effects == []
