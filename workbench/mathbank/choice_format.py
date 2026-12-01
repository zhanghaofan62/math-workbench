"""Conservative parsing and normalization for plain-text choice options."""

from __future__ import annotations

import re


_CHOICES_ENV_RE = re.compile(
    r"\\begin\s*\{\s*choices\s*\}([\s\S]*?)\\end\s*\{\s*choices\s*\}",
    re.IGNORECASE,
)
_EMPTY_ANSWER_SLOT_RE = re.compile(
    r"[（(][ \t\r\n\u3000]*(?:\\(?:quad|qquad)\s*)?[）)]"
)
_INLINE_OPTION_MARKER_RE = re.compile(
    r"(^|\s)([A-D])(?:[.．、)）]|[:：](?=\s)|(?=\s{2,}|$))"
)
_LEGACY_INLINE_OPTION_MARKER_RE = re.compile(
    r"(?<!\S)([A-D])\s*(?:[.\uFF0E\u3001]|[:：](?=\s))"
)


def extract_four_inline_options(
    content: str, *, allow_empty: bool = False
) -> tuple[str, list[str]] | None:
    """Parse an unwrapped A-D list only when its structure is unambiguous.

    If the stem has an empty answer slot, option scanning starts after its last
    occurrence so geometry labels such as ``\u2220 A、\u2220 B`` before the answer
    slot do not get mistaken for options. Text between the answer slot and the
    first A marker stays in the stem. Standalone labels (``A`` on its own line)
    are accepted in this mode. Without an answer slot, keep the older stricter
    punctuation-based parsing for compatibility.
    """

    value = str(content or "")
    if _CHOICES_ENV_RE.search(value):
        return None

    answer_slots = list(_EMPTY_ANSWER_SLOT_RE.finditer(value))
    option_region_start = answer_slots[-1].end() if answer_slots else 0
    option_region = value[option_region_start:]
    if answer_slots:
        markers = list(_INLINE_OPTION_MARKER_RE.finditer(option_region))
        label_group = 2
        marker_start_group = 2
    else:
        markers = list(_LEGACY_INLINE_OPTION_MARKER_RE.finditer(option_region))
        label_group = 1
        marker_start_group = 1

    if [marker.group(label_group) for marker in markers] != list("ABCD"):
        return None
    options = []
    for index, marker in enumerate(markers):
        end = (
            markers[index + 1].start(marker_start_group)
            if index + 1 < len(markers)
            else len(option_region)
        )
        options.append(option_region[marker.end() : end].strip())
    if not allow_empty and not all(options):
        return None

    stem = value[: option_region_start + markers[0].start(marker_start_group)].rstrip()
    return stem, options


def _has_four_registered_images(image_paths: object) -> bool:
    if not isinstance(image_paths, (list, tuple)) or len(image_paths) != 4:
        return False
    paths = [str(path or "").strip() for path in image_paths]
    return all(paths) and len(set(paths)) == 4


def normalize_inline_choice_content(
    content: str, *, image_paths: object = None
) -> str:
    """Wrap a safely parsed four-option list in the canonical choices env."""

    value = str(content or "").strip()
    if _CHOICES_ENV_RE.search(value):
        return value
    parsed = extract_four_inline_options(value)
    if parsed is None and _has_four_registered_images(image_paths):
        blank_options = extract_four_inline_options(value, allow_empty=True)
        if blank_options and not any(option.strip() for option in blank_options[1]):
            parsed = blank_options
    if parsed is None:
        return value
    stem, options = parsed
    choices = "\\begin{choices}\n" + "\n".join(
        f"\\item {option}" for option in options
    ) + "\n\\end{choices}"
    return f"{stem}\n{choices}".strip() if stem else choices


def needs_legacy_choice_normalization(
    content: str, *, image_paths: object = None
) -> bool:
    """Return whether the old game exporter rejects a safely parseable list."""

    value = str(content or "")
    if _CHOICES_ENV_RE.search(value):
        return False
    blank_options = extract_four_inline_options(value, allow_empty=True)
    if (
        blank_options
        and not any(option.strip() for option in blank_options[1])
        and _has_four_registered_images(image_paths)
    ):
        return True
    old_labels = [match.group(1) for match in _LEGACY_INLINE_OPTION_MARKER_RE.finditer(value)]
    if old_labels == list("ABCD"):
        return False
    if extract_four_inline_options(value) is not None:
        return True
    return False
