from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any, Literal

from tfr.plugin_api import (
    MAX_SCREEN_CLEAR_DURATION_SECONDS,
    PLUGIN_API_VERSION,
    PluginRegistrar,
    PluginRegistrationError,
    ScreenClearContext,
    terminal_cell_width,
)

MeltStyle = Literal["neon", "wax"]
_FIELDS = frozenset({"duration_seconds", "frames_per_second"})


def _variation(seed: int, salt: int) -> float:
    value = (seed ^ (salt * 0x9E3779B9)) & 0xFFFFFFFF
    value ^= value >> 16
    value = (value * 0x7FEB352D) & 0xFFFFFFFF
    value ^= value >> 15
    value = (value * 0x846CA68B) & 0xFFFFFFFF
    value ^= value >> 16
    return value / 0xFFFFFFFF


def _positive_number(value: object, plugin_name: str, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PluginRegistrationError(f"{plugin_name} {field} must be a number")
    result = float(value)
    if not math.isfinite(result) or result <= 0:
        raise PluginRegistrationError(f"{plugin_name} {field} must be positive")
    return result


def _source_cells(context: ScreenClearContext) -> list[tuple[int, int, int, str, str]]:
    cells: list[tuple[int, int, int, str, str]] = []
    styled_lines = context.styled_lines or tuple((("", line),) for line in context.lines)
    for row, fragments in enumerate(styled_lines):
        column = 0
        for style, text in fragments:
            for character in text:
                width = terminal_cell_width(character)
                if width <= 0:
                    if cells and cells[-1][0] == row:
                        previous = cells[-1]
                        cells[-1] = (*previous[:3], previous[3] + character, previous[4])
                    continue
                if column + width > context.width:
                    break
                cells.append((row, column, width, character, style))
                column += width
            if column >= context.width:
                break
    return cells


def _render_grid(grid: list[list[tuple[str, str] | None]]) -> list[tuple[str, str]]:
    fragments: list[tuple[str, str]] = []
    for row_number, row in enumerate(grid):
        active_style = ""
        active_text = ""
        for cell in row:
            style, character = ("", " ") if cell is None else cell
            if style != active_style and active_text:
                fragments.append((active_style, active_text))
                active_text = ""
            active_style = style
            active_text += character
        if active_text:
            fragments.append((active_style, active_text.rstrip()))
        if row_number + 1 < len(grid):
            fragments.append(("", "\n"))
    return fragments


def render_melting(context: ScreenClearContext, style: MeltStyle) -> list[tuple[str, str]]:
    height = len(context.lines)
    if height == 0 or context.width < 1 or context.progress >= 1:
        return []
    progress = min(1.0, max(0.0, context.progress))
    grid: list[list[tuple[str, str] | None]] = [
        [None for _ in range(context.width)] for _ in range(height)
    ]
    neon = style == "neon"
    hot_styles = (
        ("bold fg:#ffffff", "bold fg:#5fffff", "fg:#ff5fff", "fg:#5f00af")
        if neon
        else ("bold fg:#ffffd7", "bold fg:#ffd75f", "fg:#ff8700", "fg:#875f00")
    )
    for row, column, width, character, source_style in _source_cells(context):
        if character.isspace():
            continue
        salt = row * 1_009 + column * 37 + sum(map(ord, character))
        activation = 0.02 + row / max(1, height - 1) * 0.1 + _variation(context.seed, salt) * 0.16
        lifetime = (0.54 if neon else 0.68) + _variation(context.seed, salt + 1) * 0.12
        local = (progress - activation) / lifetime
        if local <= 0:
            grid[row][column] = (source_style, character)
            continue
        if local >= 1:
            continue
        sway_value = _variation(context.seed, salt + 2)
        sway = -1 if sway_value < 0.33 else 1 if sway_value > 0.67 else 0
        if local < 0.2:
            grid[row][column] = (hot_styles[0 if local < 0.08 else 1], character)
            continue
        if local < 0.5:
            stretch = 1 + int((local - 0.2) / 0.3 * (3 if neon else 4))
            grid[row][column] = (hot_styles[1], character.lower())
            for offset in range(1, stretch + 1):
                target_row = row + offset
                if target_row >= height:
                    break
                glyph = "•" if offset >= stretch else "╎" if neon else "│"
                grid[target_row][max(0, min(context.width - 1, column + sway))] = (
                    hot_styles[min(3, 1 + offset // 2)],
                    glyph,
                )
            continue
        fall = int(((local - 0.5) / 0.5) ** 2 * max(1, height - row))
        target_row = min(height - 1, row + fall)
        target_column = max(0, min(context.width - 1, column + sway * min(2, fall // 3)))
        if target_row < height - 1:
            glyph = "·" if neon else "●"
            grid[target_row][target_column] = (hot_styles[2], glyph)
        else:
            spread = 1 if neon else 2
            glyph = "~" if neon else "_"
            for offset in range(-spread, spread + 1):
                puddle_column = target_column + offset
                if 0 <= puddle_column < context.width:
                    grid[height - 1][puddle_column] = (hot_styles[3], glyph)
        for offset in range(1, width):
            if column + offset < context.width and grid[row][column + offset] is None:
                grid[row][column + offset] = ("", " ")
    return _render_grid(grid)


class MeltingPlugin:
    api_version = PLUGIN_API_VERSION

    def __init__(self, name: str, style: MeltStyle, default_duration: float) -> None:
        self.name = name
        self.style = style
        self.default_duration = default_duration

    def register(self, registrar: PluginRegistrar, config: Mapping[str, Any]) -> None:
        unknown = set(config) - _FIELDS
        if unknown:
            raise PluginRegistrationError(
                f"unknown {self.name} fields: " + ", ".join(sorted(unknown))
            )
        duration = _positive_number(
            config.get("duration_seconds", self.default_duration),
            self.name,
            "duration_seconds",
        )
        if duration > MAX_SCREEN_CLEAR_DURATION_SECONDS:
            raise PluginRegistrationError(
                f"{self.name} duration_seconds cannot exceed {MAX_SCREEN_CLEAR_DURATION_SECONDS:g}"
            )
        frames_per_second = _positive_number(
            config.get("frames_per_second", 24.0),
            self.name,
            "frames_per_second",
        )
        if not 1 <= frames_per_second <= 30:
            raise PluginRegistrationError(
                f"{self.name} frames_per_second must be between 1 and 30"
            )

        def render(context: ScreenClearContext) -> list[tuple[str, str]]:
            return render_melting(context, self.style)

        registrar.register_screen_clear_effect(
            render,
            duration_seconds=duration,
            frames_per_second=frames_per_second,
        )
