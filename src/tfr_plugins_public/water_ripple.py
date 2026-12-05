from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from tfr.plugin_api import (
    MAX_SCREEN_CLEAR_DURATION_SECONDS,
    PLUGIN_API_VERSION,
    PluginRegistrar,
    PluginRegistrationError,
    ScreenClearContext,
    terminal_cell_width,
)

_FIELDS = frozenset({"duration_seconds", "frames_per_second"})
_CELL_ASPECT = 0.5


def _positive_number(value: object, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PluginRegistrationError(f"water_ripple {field} must be a number")
    result = float(value)
    if not math.isfinite(result) or result <= 0:
        raise PluginRegistrationError(f"water_ripple {field} must be positive")
    return result


def _variation(seed: int, row: int, column: int) -> float:
    value = (seed * 0x9E3779B1 + row * 0x85EBCA77 + column * 0xC2B2AE3D) & 0xFFFFFFFF
    value ^= value >> 16
    value = (value * 0x7FEB352D) & 0xFFFFFFFF
    value ^= value >> 15
    return value / 0xFFFFFFFF


def _source_cells(context: ScreenClearContext) -> list[tuple[int, int, int, str, str]]:
    cells: list[tuple[int, int, int, str, str]] = []
    styled_lines = context.styled_lines or tuple((("", line),) for line in context.lines)
    for row, fragments in enumerate(styled_lines):
        column = 0
        line_cells: list[tuple[int, int, int, str, str]] = []
        for style, text in fragments:
            for character in text:
                width = terminal_cell_width(character)
                if width <= 0:
                    if line_cells:
                        previous = line_cells[-1]
                        line_cells[-1] = (*previous[:3], previous[3] + character, previous[4])
                    continue
                if column + width > context.width:
                    break
                line_cells.append((row, column, width, character, style))
                column += width
            if column >= context.width:
                break
        cells.extend(line_cells)
    return cells


def _ripple_cell(character: str, local_progress: float) -> tuple[str, str] | None:
    if local_progress <= 0:
        return "", character
    if local_progress < 0.12:
        return "bold fg:#d7ffff", character
    if local_progress < 0.28:
        return "fg:#87d7ff", character
    if local_progress < 0.45:
        return "fg:#5fafff", character
    if local_progress < 0.62:
        return "fg:#5f87d7", character
    if local_progress < 0.79:
        return "fg:#5f5faf", character
    if local_progress < 0.9:
        return "fg:#30305f", character
    return None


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


def render_water_ripple(context: ScreenClearContext) -> list[tuple[str, str]]:
    height = len(context.lines)
    if height == 0 or context.width < 1:
        return []
    progress = min(1.0, max(0.0, context.progress))
    center_column = (context.width - 1) * (0.44 + _variation(context.seed, 71, 1) * 0.12)
    center_row = (height - 1) * (0.42 + _variation(context.seed, 73, 2) * 0.16)
    maximum_radius = max(
        math.hypot((column - center_column) * _CELL_ASPECT, row - center_row)
        for column in (0, context.width - 1)
        for row in (0, height - 1)
    )
    grid: list[list[tuple[str, str] | None]] = [
        [None for _ in range(context.width)] for _ in range(height)
    ]

    for row, column, character_width, character, source_style in _source_cells(context):
        if character.isspace():
            continue
        cell_center = column + (character_width - 1) / 2
        radius = math.hypot(
            (cell_center - center_column) * _CELL_ASPECT,
            row - center_row,
        )
        angle = math.atan2(row - center_row, (cell_center - center_column) * _CELL_ASPECT)
        irregularity = 1 + math.sin(angle * 3 + context.seed * 0.17) * 0.055
        irregularity += math.sin(angle * 7 - context.seed * 0.09) * 0.025
        jitter = (_variation(context.seed, row, column) - 0.5) * 0.018
        activation = min(
            0.64,
            (radius / maximum_radius if maximum_radius else 0.0) * 0.58 * irregularity + jitter,
        )
        age = progress - activation
        if age < 0:
            grid[row][column] = (source_style, character)
            for offset in range(1, character_width):
                grid[row][column + offset] = ("", "")
            continue
        if age >= 0.3:
            continue
        radial_column = -1 if cell_center < center_column else 1
        radial_row = -1 if row < center_row else 1
        if age < 0.055:
            target_column = max(0, min(context.width - character_width, column + radial_column))
            target_row = max(0, min(height - 1, row + radial_row))
            style, output_character = "bold fg:#d7ffff", character
        elif age < 0.115:
            target_column = column
            target_row = row
            style = "bold fg:#5fd7ff"
            output_character = (
                "≈"
                if character_width == 1
                and _variation(context.seed, row + 11, column) > 0.55
                else character
            )
        elif age < 0.19:
            pull = 1 if age > 0.15 else 0
            target_column = max(
                0,
                min(context.width - character_width, column - radial_column * pull),
            )
            target_row = max(0, min(height - 1, row - radial_row * pull))
            style, output_character = "fg:#5f87d7", character
        else:
            target_column = column
            target_row = row
            style = "fg:#30305f"
            output_character = "·" if character_width == 1 else character
        grid[target_row][target_column] = (style, output_character)
        padding = max(0, character_width - terminal_cell_width(output_character))
        for offset in range(1, character_width):
            if target_column + offset < context.width:
                grid[target_row][target_column + offset] = (
                    "",
                    " " if offset <= padding else "",
                )

    if 0.035 < progress < 0.5:
        for index in range(10):
            launch = 0.035 + _variation(context.seed, index, 80) * 0.06
            age = (progress - launch) / 0.42
            if not 0 <= age <= 1:
                continue
            direction = (_variation(context.seed, index, 81) - 0.5) * 2
            distance = (2 + _variation(context.seed, index, 82) * context.width * 0.18) * age
            column = round(center_column + direction * distance)
            height_offset = 2 + _variation(context.seed, index, 83) * height * 0.2
            row = round(center_row - math.sin(age * math.pi) * height_offset)
            if 0 <= row < height and 0 <= column < context.width:
                grid[row][column] = (
                    "bold fg:#87d7ff" if age < 0.55 else "fg:#5f87d7",
                    "•" if age < 0.45 else "°" if age < 0.75 else "·",
                )

    return _render_grid(grid)


class WaterRipplePlugin:
    api_version = PLUGIN_API_VERSION

    def register(self, registrar: PluginRegistrar, config: Mapping[str, Any]) -> None:
        unknown = set(config) - _FIELDS
        if unknown:
            raise PluginRegistrationError(
                "unknown water_ripple fields: " + ", ".join(sorted(unknown))
            )
        duration_seconds = _positive_number(
            config.get("duration_seconds", 3.0), "duration_seconds"
        )
        if duration_seconds > MAX_SCREEN_CLEAR_DURATION_SECONDS:
            raise PluginRegistrationError(
                f"water_ripple duration_seconds cannot exceed "
                f"{MAX_SCREEN_CLEAR_DURATION_SECONDS:g}"
            )
        frames_per_second = _positive_number(
            config.get("frames_per_second", 24.0), "frames_per_second"
        )
        if not 1 <= frames_per_second <= 30:
            raise PluginRegistrationError(
                "water_ripple frames_per_second must be between 1 and 30"
            )
        registrar.register_screen_clear_effect(
            render_water_ripple,
            duration_seconds=duration_seconds,
            frames_per_second=frames_per_second,
        )


plugin = WaterRipplePlugin()
