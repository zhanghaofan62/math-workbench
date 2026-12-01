"""Shared HTTP request validation helpers for the game adapter."""

from .adapter import (
    build_daily_start_payload,
    build_dungeon_start_payload,
    build_question_pool_exhausted_command,
    build_weapon_loadout_payload,
    build_weapon_switch_answer_payload,
    build_weapon_switch_payload,
    normalize_confirmed_answer,
    normalize_error,
    require_client_request_id,
)

__all__ = [
    "build_daily_start_payload",
    "build_dungeon_start_payload",
    "build_question_pool_exhausted_command",
    "build_weapon_loadout_payload",
    "build_weapon_switch_answer_payload",
    "build_weapon_switch_payload",
    "normalize_confirmed_answer",
    "normalize_error",
    "require_client_request_id",
]
