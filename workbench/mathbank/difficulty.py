"""Canonical five-level question difficulty scale."""

from __future__ import annotations

from typing import Any


DIFFICULTY_OPTIONS = [
    {"value": "level_1", "label": "容易", "color": "text-green-700 bg-green-50 border-green-200"},
    {"value": "level_2", "label": "较易", "color": "text-teal-700 bg-teal-50 border-teal-200"},
    {"value": "level_3", "label": "中等", "color": "text-blue-700 bg-blue-50 border-blue-200"},
    {"value": "level_4", "label": "较难", "color": "text-amber-700 bg-amber-50 border-amber-200"},
    {"value": "level_5", "label": "困难", "color": "text-red-700 bg-red-50 border-red-200"},
]
DIFFICULTY_VALUES = tuple(item["value"] for item in DIFFICULTY_OPTIONS)
DIFFICULTY_LABELS = {item["value"]: item["label"] for item in DIFFICULTY_OPTIONS}
LEGACY_DIFFICULTY_LABELS = {
    "basic": "旧标签：基础（待重评）",
    "medium": "旧标签：中等（待重评）",
    "advanced": "旧标签：压轴（待重评）",
}
# 「exact」只匹配所选档位；「below」匹配所选档位及更容易的档位。
DIFFICULTY_SCOPES = ("exact", "below")


def normalize_difficulty_scope(value: Any) -> str:
    """Validate the module-two difficulty scope selector."""

    scope = str(value or "").strip().lower() or "exact"
    if scope not in DIFFICULTY_SCOPES:
        raise ValueError("difficulty_scope 仅支持 exact 或 below")
    return scope


def difficulty_match_values(difficulty: Any, scope: Any = "exact") -> list[str]:
    """Return every difficulty value a bank filter should match.

    ``scope="below"`` means “the selected level and easier ones”, so choosing
    中等 (``level_3``) also keeps 较易 (``level_2``) and 容易 (``level_1``).
    Legacy three-tier values have no position on the five-level scale, so they
    are never widened — an old bookmark still matches exactly what it named.
    """

    value = str(difficulty or "").strip()
    if not value:
        return []
    scope_name = normalize_difficulty_scope(scope)
    if scope_name == "below" and value in DIFFICULTY_VALUES:
        return list(DIFFICULTY_VALUES[: DIFFICULTY_VALUES.index(value) + 1])
    return [value]


def normalize_question_difficulty(value: Any) -> str:
    """Accept the new five levels and preserve old values during regrading."""

    difficulty = str(value or "").strip()
    if difficulty not in DIFFICULTY_VALUES and difficulty not in LEGACY_DIFFICULTY_LABELS:
        raise ValueError("题目难度必须是五档之一")
    return difficulty


def parse_expected_solve_rate(value: Any) -> float | None:
    """Validate an optional expected solve rate in the inclusive 0..1 range."""

    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        raise ValueError("预估答对率必须是 0 到 1 之间的数字")
    try:
        rate = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("预估答对率必须是 0 到 1 之间的数字") from exc
    if not 0 <= rate <= 1:
        raise ValueError("预估答对率必须在 0 到 1 之间")
    return rate


def difficulty_from_solve_rate(value: Any) -> str | None:
    """Map estimated student solve rate to the agreed five-level scale."""

    try:
        rate = parse_expected_solve_rate(value)
    except ValueError:
        return None
    if rate is None:
        return None
    if rate >= 0.8:
        return "level_1"
    if rate >= 0.6:
        return "level_2"
    if rate >= 0.4:
        return "level_3"
    if rate >= 0.2:
        return "level_4"
    return "level_5"
