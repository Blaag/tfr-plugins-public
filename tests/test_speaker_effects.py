from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

import pytest
from tfr.core import CommandBus, EventBus
from tfr.events import Direction, Event, EventKind, Provenance
from tfr.gateway_web import browser_event
from tfr.pager import FormattedRow, wrap_ansi_text
from tfr.plugins import PluginManager
from tfr.presentation import (
    ActiveEffectProgram,
    PresentationStyle,
    effect_programs_as_dict,
    validate_effect_programs,
)
from tfr.text_effects import TextEffectKind


@dataclass
class FakeEntryPoint:
    name: str
    plugin: object

    def load(self) -> object:
        return self.plugin


class MemorySink:
    def __init__(self) -> None:
        self.events: list[Event] = []

    async def write(self, event: Event) -> None:
        self.events.append(event)

    async def close(self) -> None:
        pass


def speech(
    text: str,
    *,
    kind: EventKind = EventKind.SAY,
    sender: str | None = None,
    event_id: UUID | None = None,
) -> Event:
    values: dict[str, Any] = {}
    if event_id is not None:
        values["event_id"] = event_id
    return Event(
        session_id=UUID(int=1),
        world="alpha",
        connection_generation=1,
        sequence=1,
        direction=Direction.INBOUND,
        kind=kind,
        canonical_text=text,
        plain_text=text,
        display_text=text,
        provenance=Provenance(sender_name=sender) if sender is not None else None,
        **values,
    )


async def manager() -> PluginManager:
    from tfr_plugins_public.speaker_effects import plugin

    return await PluginManager.load(
        enabled=("speaker_effects",),
        config={
            "speaker_effects": {
                "rules": [
                    {
                        "speaker": "Alice",
                        "effect": "shimmer",
                        "color": "#d70000",
                        "accent_color": "#ffffff",
                        "period_seconds": 1.4,
                        "kinds": ["say", "pose", "page"],
                    },
                    {
                        "speaker": "carol",
                        "effect": "capitalization_roll",
                        "color": "#a9914a",
                        "accent_color": "#e6c965",
                        "step_seconds": 0.5,
                        "kinds": ["say", "pose"],
                    },
                ]
            }
        },
        event_bus=EventBus(),
        command_bus=CommandBus(),
        targets={},
        discovered=(FakeEntryPoint("speaker_effects", plugin),),
        scope="ui",
    )


async def test_rules_match_attributed_speakers_case_insensitively() -> None:
    plugins = await manager()
    alice = speech("\x1b[1mALICE\x1b[0m says, hello", sender="alice")
    carol = speech("Carol waves.", kind=EventKind.POSE, sender="CAROL")

    alice_programs = plugins.presentation_programs(alice, alice.display_text or "")
    carol_programs = plugins.presentation_programs(carol, carol.display_text or "")

    assert (alice_programs[0].start, alice_programs[0].end) == (0, 5)
    assert alice_programs[0].variants[0].character_sweep is not None
    assert carol_programs[0].variants[0].character_style_sweep is not None


async def test_rules_apply_to_singular_pages() -> None:
    plugins = await manager()
    page = speech("Alice pages: how's it going", kind=EventKind.PAGE, sender="Alice")

    programs = plugins.presentation_programs(page, page.display_text or "")

    assert (programs[0].start, programs[0].end) == (0, 5)
    assert programs[0].variants[0].character_sweep is not None


async def test_shimmer_keeps_base_color_when_motion_is_disabled() -> None:
    plugins = await manager()
    text = "Alice says, hello"
    event = speech(text, sender="Alice")
    (program,) = plugins.presentation_programs(event, text)

    def render(animations_enabled: bool) -> FormattedRow:
        (row,) = wrap_ansi_text(
            text,
            80,
            presentations=(ActiveEffectProgram(program),),
            elapsed_seconds=0.7,
            animations_enabled=animations_enabled,
        )
        return row

    animated = render(True)
    assert any("fg:#ffffff" in style for style, _ in animated)
    assert render(False) == (("fg:#d70000 bold", "Alice"), ("", " says, hello"))
    assert render(True) == animated


@pytest.mark.parametrize(
    "text",
    (
        "Alice pages (black Blood): testes testes",
        "To (Black, wedge), Alice pages: testing",
    ),
)
async def test_rules_apply_to_attributed_multipages(text: str) -> None:
    plugins = await manager()
    page = speech(text, kind=EventKind.PAGE, sender="Alice")

    programs = plugins.presentation_programs(page, text)

    assert (programs[0].start, programs[0].end) == (
        text.index("Alice"),
        text.index("Alice") + len("Alice"),
    )


async def test_pose_rules_infer_configured_speakers_from_unclassified_output() -> None:
    plugins = await manager()
    raw_pose = speech("Alice waves.", kind=EventKind.RAW_OUTPUT, sender="ALICE")
    ambiguous_pose = speech("Carol smiles.", kind=EventKind.SPEECH, sender="CAROL")

    raw_programs = plugins.presentation_programs(raw_pose, raw_pose.display_text or "")
    ambiguous_programs = plugins.presentation_programs(
        ambiguous_pose,
        ambiguous_pose.display_text or "",
    )

    assert raw_programs[0].variants[0].character_sweep is not None
    assert ambiguous_programs[0].variants[0].character_style_sweep is not None


async def test_inferred_poses_still_reject_mentions_and_say_only_rules() -> None:
    plugins = await manager()
    mention = speech("Someone waves to Alice.", kind=EventKind.RAW_OUTPUT, sender="Alice")
    unattributed = speech("Alice waves.", kind=EventKind.RAW_OUTPUT)
    misattributed = speech("Alice waves.", kind=EventKind.RAW_OUTPUT, sender="Someone")
    say_shaped = speech("Alice says, hello", kind=EventKind.RAW_OUTPUT, sender="Alice")

    assert plugins.decorate_display(mention, mention.display_text or "") == ()
    assert plugins.decorate_display(unattributed, unattributed.display_text or "") == ()
    assert plugins.decorate_display(misattributed, misattributed.display_text or "") == ()
    assert plugins.decorate_display(say_shaped, say_shaped.display_text or "") == ()
    for event in (mention, unattributed, misattributed, say_shaped):
        assert plugins.presentation_programs(event, event.display_text or "") == ()

    from tfr_plugins_public.speaker_effects import plugin

    say_only = await PluginManager.load(
        enabled=("speaker_effects",),
        config={
            "speaker_effects": {
                "rules": [
                    {
                        "speaker": "Alice",
                        "effect": "shimmer",
                        "color": "#d70000",
                        "kinds": ["say"],
                    }
                ]
            }
        },
        event_bus=EventBus(),
        command_bus=CommandBus(),
        targets={},
        discovered=(FakeEntryPoint("speaker_effects", plugin),),
        scope="ui",
    )
    raw_pose = speech("Alice waves.", kind=EventKind.RAW_OUTPUT, sender="Alice")

    assert say_only.decorate_display(raw_pose, raw_pose.display_text or "") == ()
    assert say_only.presentation_programs(raw_pose, raw_pose.display_text or "") == ()


async def test_rules_do_not_match_mentions_or_misattributed_names() -> None:
    plugins = await manager()

    assert (
        plugins.decorate_display(
            speech("Someone says, Alice is here", sender="Someone"),
            "Someone says, Alice is here",
        )
        == ()
    )
    assert (
        plugins.presentation_programs(
            speech("Someone says, Alice is here", sender="Someone"),
            "Someone says, Alice is here",
        )
        == ()
    )
    assert (
        plugins.decorate_display(
            speech("Alice says, hello", sender="Someone"),
            "Alice says, hello",
        )
        == ()
    )
    assert (
        plugins.decorate_display(
            speech("Someone says, Alice is here"),
            "Someone says, Alice is here",
        )
        == ()
    )


async def test_rules_find_name_after_visible_nospoof_prefix() -> None:
    plugins = await manager()
    event = speech("[#12] Alice says, hello", sender="Alice")

    program = plugins.presentation_programs(event, event.display_text or "")[0]

    assert (program.start, program.end) == (6, 11)


async def test_rule_offsets_ignore_unsupported_cursor_controls() -> None:
    plugins = await manager()
    event = speech("\x1b[3CAlice says, hello", sender="Alice")

    program = plugins.presentation_programs(event, event.display_text or "")[0]

    assert (program.start, program.end) == (0, 5)


async def test_rules_default_to_a_ten_second_repeat_cycle() -> None:
    plugins = await manager()
    first = speech("Alice says, one", sender="Alice", event_id=UUID(int=1))
    second = speech("Alice says, two", sender="Alice", event_id=UUID(int=2))

    first_program = plugins.presentation_programs(first, first.display_text or "")[0]
    second_program = plugins.presentation_programs(second, second.display_text or "")[0]

    assert first_program.repeat_seconds == 10
    assert second_program.repeat_seconds == 10


@pytest.mark.parametrize(
    "effect",
    [
        effect
        for effect in TextEffectKind
        if effect is not TextEffectKind.TERMINAL_REVEAL and not effect.value.startswith("combo_")
    ],
)
def test_every_effect_type_has_a_valid_rule_configuration(effect: TextEffectKind) -> None:
    from tfr_plugins_public.speaker_effects import _parse_rule

    value: dict[str, object] = {
        "speaker": "Example",
        "effect": effect.value,
    }
    if effect is TextEffectKind.AGE_DECAY:
        value["end_color"] = "#6f7782"
    else:
        value["color"] = "#6f7782"

    rule = _parse_rule(value)

    assert rule.effect is effect
    assert rule.color == "#6f7782"
    assert rule.accent_color != rule.color
    assert rule.loop is (effect is not TextEffectKind.AGE_DECAY)

    program = rule.presentation(0, len(rule.speaker), seed=42)
    validate_effect_programs(f"{rule.speaker} says, hello", (program,))
    projected = effect_programs_as_dict((program,))
    assert projected["programs"][0]["variants"][0]


@pytest.mark.parametrize(
    ("effect", "track"),
    [
        ("capitalization_roll", "character_style_sweep"),
        ("case_wave", "character_style_sweep"),
        ("underline_sweep", "character_style_sweep"),
        ("bold_sweep", "character_style_sweep"),
        ("reverse_sweep", "character_style_sweep"),
        ("sparkle", "character_sparkle"),
        ("frost", "character_sweep"),
    ],
)
def test_remaining_speaker_effects_compile_to_shared_portable_tracks(
    effect: str, track: str
) -> None:
    from tfr_plugins_public.speaker_effects import _parse_rule

    rule = _parse_rule({"speaker": "Example", "effect": effect, "color": "#6f7782"})
    variant = effect_programs_as_dict((rule.presentation(0, len(rule.speaker), seed=42),))[
        "programs"
    ][0]["variants"][0]

    assert track in variant


def test_age_decay_can_loop_only_when_repeat_exceeds_decay_duration() -> None:
    from tfr_plugins_public.speaker_effects import _parse_rule

    with pytest.raises(ValueError, match="repeat_seconds must exceed"):
        _parse_rule(
            {
                "speaker": "Example",
                "effect": "age_decay",
                "end_color": "#6f7782",
                "duration_seconds": 30,
                "loop": True,
                "repeat_seconds": 10,
            }
        )


def test_age_decay_rejects_an_explicit_start_color() -> None:
    from tfr_plugins_public.speaker_effects import _parse_rule

    with pytest.raises(ValueError, match="accent_color is not supported"):
        _parse_rule(
            {
                "speaker": "Example",
                "effect": "age_decay",
                "end_color": "#6f7782",
                "accent_color": "#ffffff",
            }
        )


@pytest.mark.parametrize(
    ("effect", "extra", "message"),
    [
        ("age_decay", {"repeat_seconds": 10}, "repeat_seconds is supported only"),
        (
            "capitalization_roll",
            {"frames_per_second": 20},
            "frames_per_second is not used",
        ),
    ],
)
def test_rules_reject_timing_options_that_cannot_affect_the_effect(
    effect: str,
    extra: dict[str, object],
    message: str,
) -> None:
    from tfr_plugins_public.speaker_effects import _parse_rule

    value: dict[str, object] = {
        "speaker": "Example",
        "effect": effect,
        "color" if effect != "age_decay" else "end_color": "#6f7782",
        **extra,
    }

    with pytest.raises(ValueError, match=message):
        _parse_rule(value)


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        ({"duration_seconds": 0.5}, "duration_seconds must be between 1 and 3"),
        ({"duration_seconds": 4}, "duration_seconds must be between 1 and 3"),
        ({"repeat_seconds": 61}, "repeat_seconds must be between 1 and 60"),
        ({"frames_per_second": 21}, "frames_per_second cannot exceed 20"),
    ],
)
def test_portable_color_pulse_rejects_values_outside_dsl_limits(
    extra: dict[str, object],
    message: str,
) -> None:
    from tfr_plugins_public.speaker_effects import _parse_rule

    with pytest.raises(ValueError, match=message):
        _parse_rule(
            {
                "speaker": "Example",
                "effect": "color_pulse",
                "color": "#6f7782",
                **extra,
            }
        )


def test_cylon_defaults_to_a_continuous_dark_to_bright_red_sweep() -> None:
    from tfr_plugins_public.speaker_effects import _parse_rule

    rule = _parse_rule({"speaker": "Example", "effect": "cylon"})

    assert rule.effect == "cylon"
    assert rule.color == "#180000"
    assert rule.accent_color == "#ff0000"
    assert rule.interval_seconds == 2
    assert rule.repeat_seconds == 2
    assert rule.effect_width == 2
    assert rule.frames_per_second == 20


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        ({"duration_seconds": 0.5}, "duration_seconds must be between 1 and 3"),
        ({"repeat_seconds": 61}, "repeat_seconds must be between 1 and 60"),
        ({"frames_per_second": 21}, "frames_per_second cannot exceed 20"),
        ({"trail_width": 9}, "trail_width must be an integer between 1 and 8"),
    ],
)
def test_cylon_rejects_values_outside_portable_limits(
    extra: dict[str, object],
    message: str,
) -> None:
    from tfr_plugins_public.speaker_effects import _parse_rule

    with pytest.raises(ValueError, match=message):
        _parse_rule({"speaker": "Example", "effect": "cylon", **extra})


async def test_first_matching_rule_wins() -> None:
    from tfr_plugins_public.speaker_effects import plugin

    plugins = await PluginManager.load(
        enabled=("speaker_effects",),
        config={
            "speaker_effects": {
                "rules": [
                    {
                        "speaker": "Alice",
                        "effect": "shimmer",
                        "color": "#d70000",
                        "accent_color": "#ffffff",
                    },
                    {
                        "speaker": "alice",
                        "effect": "color_pulse",
                        "color": "#0000ff",
                        "accent_color": "#ffffff",
                    },
                ]
            }
        },
        event_bus=EventBus(),
        command_bus=CommandBus(),
        targets={},
        discovered=(FakeEntryPoint("speaker_effects", plugin),),
        scope="ui",
    )
    event = speech("Alice says, hello", sender="Alice")

    programs = plugins.presentation_programs(event, event.display_text or "")

    assert len(programs) == 1
    assert programs[0].fallback.foreground == "#d70000"


async def test_color_pulse_uses_portable_presentation_in_ui_and_gateway() -> None:
    from tfr_plugins_public.speaker_effects import plugin

    config = {
        "speaker_effects": {
            "rules": [
                {
                    "speaker": "Alice",
                    "effect": "color_pulse",
                    "color": "#0000ff",
                    "accent_color": "#ffffff",
                    "duration_seconds": 1.2,
                    "repeat_seconds": 10,
                    "frames_per_second": 12,
                }
            ]
        }
    }
    event = speech("Alice says, hello", sender="Alice")
    for scope in ("ui", "gateway"):
        plugins = await PluginManager.load(
            enabled=("speaker_effects",),
            config=config,
            event_bus=EventBus(),
            command_bus=CommandBus(),
            targets={},
            discovered=(FakeEntryPoint("speaker_effects", plugin),),
            scope=scope,
        )

        assert plugins.registry.display_decorators == {}
        assert plugins.decorate_display(event, event.display_text or "") == ()
        program = plugins.presentation_programs(event, "Alice says, hello")[0]
        assert (program.start, program.end) == (0, 5)
        assert program.duration_seconds == 1.2
        assert program.repeat_seconds == 10
        assert program.repeat_count == 20
        assert program.frames_per_second == 12
        assert program.reduced_motion == PresentationStyle(foreground="#ffffff", bold=True)


async def test_non_looping_color_pulse_runs_once() -> None:
    from tfr_plugins_public.speaker_effects import plugin

    plugins = await PluginManager.load(
        enabled=("speaker_effects",),
        config={
            "speaker_effects": {
                "rules": [
                    {
                        "speaker": "Alice",
                        "effect": "color_pulse",
                        "color": "#0000ff",
                        "duration_seconds": 1.2,
                        "loop": False,
                    }
                ]
            }
        },
        event_bus=EventBus(),
        command_bus=CommandBus(),
        targets={},
        discovered=(FakeEntryPoint("speaker_effects", plugin),),
        scope="gateway",
    )
    event = speech("Alice says, hello", sender="Alice")

    program = plugins.presentation_programs(event, event.display_text or "")[0]

    assert program.repeat_seconds == 1.2
    assert program.repeat_count == 1


async def test_color_pulse_is_projected_to_the_browser_protocol() -> None:
    from tfr_plugins_public.speaker_effects import plugin

    plugins = await PluginManager.load(
        enabled=("speaker_effects",),
        config={
            "speaker_effects": {
                "rules": [
                    {
                        "speaker": "Alice",
                        "effect": "color_pulse",
                        "color": "#0000ff",
                        "accent_color": "#ffffff",
                    }
                ]
            }
        },
        event_bus=EventBus(),
        command_bus=CommandBus(),
        targets={},
        discovered=(FakeEntryPoint("speaker_effects", plugin),),
        scope="gateway",
    )

    projected = browser_event(1, speech("Alice says, hello", sender="Alice"), plugins)

    assert projected is not None
    presentation = projected["event"]["presentation"]
    assert presentation["version"] == 1
    assert presentation["programs"][0]["start"] == 0
    assert presentation["programs"][0]["end"] == 5
    assert presentation["programs"][0]["variants"][0]["foreground_keyframes"] == [
        {"at": 0.0, "color": "#0000ff"},
        {"at": 0.5, "color": "#ffffff"},
        {"at": 1.0, "color": "#0000ff"},
    ]


async def test_cylon_is_portable_in_ui_and_browser_protocol() -> None:
    from tfr_plugins_public.speaker_effects import plugin

    config = {
        "speaker_effects": {
            "rules": [
                {
                    "speaker": "Alice",
                    "effect": "cylon",
                    "duration_seconds": 2.4,
                    "repeat_seconds": 3,
                    "trail_width": 3,
                    "frames_per_second": 12,
                }
            ]
        }
    }
    event = speech("Alice says, hello", sender="Alice")
    for scope in ("ui", "gateway"):
        plugins = await PluginManager.load(
            enabled=("speaker_effects",),
            config=config,
            event_bus=EventBus(),
            command_bus=CommandBus(),
            targets={},
            discovered=(FakeEntryPoint("speaker_effects", plugin),),
            scope=scope,
        )
        assert plugins.decorate_display(event, event.display_text or "") == ()
        program = plugins.presentation_programs(event, event.display_text or "")[0]
        assert (program.start, program.end) == (0, 5)
        assert program.duration_seconds == 2.4
        assert program.repeat_seconds == 3
        assert program.frames_per_second == 12
        assert program.variants[0].character_sweep is not None
        assert program.variants[0].character_sweep.trail_width == 3

    projected = browser_event(1, event, plugins)
    assert projected is not None
    sweep = projected["event"]["presentation"]["programs"][0]["variants"][0]["character_sweep"]
    assert sweep == {
        "positions": [
            {"at": 0.0, "position": 0.0},
            {"at": 0.5, "position": 1.0},
            {"at": 1.0, "position": 0.0},
        ],
        "base_color": "#180000",
        "head_color": "#ff0000",
        "trail_width": 3,
        "uppercase_head": True,
    }


async def test_configured_speaker_effects_use_portable_character_tracks() -> None:
    from tfr_plugins_public.speaker_effects import plugin

    rules = [
        {
            "speaker": "Blood",
            "effect": "shimmer",
            "color": "#d70000",
            "accent_color": "#ffffff",
            "period_seconds": 1.4,
            "repeat_seconds": 10,
        },
        {
            "speaker": "wedge",
            "effect": "ember",
            "color": "#a9914a",
            "duration_seconds": 3,
        },
        {
            "speaker": "Jarin",
            "effect": "rainbow_wave",
            "color": "#ffc9d7",
            "duration_seconds": 1.8,
            "repeat_seconds": 10,
        },
        {
            "speaker": "Adrick",
            "effect": "comet",
            "color": "#5f87af",
            "accent_color": "#ffffff",
            "duration_seconds": 1.2,
            "trail_width": 3,
            "repeat_seconds": 10,
        },
    ]
    plugins = await PluginManager.load(
        enabled=("speaker_effects",),
        config={"speaker_effects": {"rules": rules}},
        event_bus=EventBus(),
        command_bus=CommandBus(),
        targets={},
        discovered=(FakeEntryPoint("speaker_effects", plugin),),
        scope="gateway",
    )

    expected_tracks = {
        "Blood": "character_sweep",
        "wedge": "character_palette_front",
        "Jarin": "character_hue_wave",
        "Adrick": "character_sweep",
    }
    for speaker, track_name in expected_tracks.items():
        event = speech(f"{speaker} says, hello", sender=speaker)
        assert plugins.decorate_display(event, event.display_text or "") == ()
        projected = browser_event(1, event, plugins)
        assert projected is not None
        variant = projected["event"]["presentation"]["programs"][0]["variants"][0]
        assert track_name in variant
        program = plugins.presentation_programs(event, event.display_text or "")[0]
        assert program.fallback.foreground == next(
            rule["color"] for rule in rules if rule["speaker"] == speaker
        )
        assert program.reduced_motion.bold is True

    shimmer = browser_event(1, speech("Blood says, hello", sender="Blood"), plugins)
    comet = browser_event(1, speech("Adrick says, hello", sender="Adrick"), plugins)
    assert shimmer is not None and comet is not None
    shimmer_track = shimmer["event"]["presentation"]["programs"][0]["variants"][0][
        "character_sweep"
    ]
    comet_track = comet["event"]["presentation"]["programs"][0]["variants"][0]["character_sweep"]
    assert shimmer_track["trail_width"] == 1.5
    assert shimmer_track["start_padding"] == 1.5
    assert shimmer_track["end_padding"] == 1.5
    assert comet_track["trail_mode"] == "behind"
    assert comet_track["end_padding"] == 3.0


async def test_missing_rules_loads_successfully_as_a_no_op() -> None:
    from tfr_plugins_public.speaker_effects import plugin

    sink = MemorySink()
    plugins = await PluginManager.load(
        enabled=("speaker_effects",),
        config={"speaker_effects": {}},
        event_bus=EventBus([sink]),
        command_bus=CommandBus(),
        targets={},
        discovered=(FakeEntryPoint("speaker_effects", plugin),),
        scope="ui",
    )
    event = speech("Alice says, hello", sender="Alice")

    decorations = plugins.decorate_display(event, event.display_text or "")

    assert decorations == ()
    assert [item for item in sink.events if item.kind is EventKind.PLUGIN] == []


async def test_empty_rules_list_loads_successfully_as_a_no_op() -> None:
    from tfr_plugins_public.speaker_effects import plugin

    sink = MemorySink()
    plugins = await PluginManager.load(
        enabled=("speaker_effects",),
        config={"speaker_effects": {"rules": []}},
        event_bus=EventBus([sink]),
        command_bus=CommandBus(),
        targets={},
        discovered=(FakeEntryPoint("speaker_effects", plugin),),
        scope="ui",
    )
    event = speech("Alice says, hello", sender="Alice")

    decorations = plugins.decorate_display(event, event.display_text or "")

    assert decorations == ()
    assert [item for item in sink.events if item.kind is EventKind.PLUGIN] == []
