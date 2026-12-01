"""Dungeon and battle projection helpers."""

from .adapter import (
    DIFFICULTIES,
    build_weapon_switch_request,
    difficulty_options,
    normalize_answer_feedback,
    normalize_battle_snapshot,
    normalize_critical_strike,
    normalize_settlement,
    normalize_skill_events,
    normalize_weapon_durability_awards,
    normalize_weapon_loadout,
    normalize_weapon_switch,
    power_warning,
)

__all__ = [
    "DIFFICULTIES",
    "build_weapon_switch_request",
    "difficulty_options",
    "normalize_answer_feedback",
    "normalize_battle_snapshot",
    "normalize_critical_strike",
    "normalize_settlement",
    "normalize_skill_events",
    "normalize_weapon_durability_awards",
    "normalize_weapon_loadout",
    "normalize_weapon_switch",
    "power_warning",
]
