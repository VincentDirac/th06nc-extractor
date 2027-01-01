"""Output categories and path layout helpers.

The extractor writes each resource once, directly into its final location. The
old two-tree design (``extracted`` + ``extracted-organized``) duplicated every
file and forced users to keep two directories audited and converted.
"""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path
from typing import Iterable, Mapping

UNKNOWN_CATEGORY = "other"

CATEGORIES: dict[str, str] = {
    ".anm": "animation",
    ".ecl": "scripts",
    ".end": "scripts",
    ".std": "scripts",
    ".json": "localization",
    ".msgpack": "localization",
    ".txt": "text",
    ".dds": "textures",
    ".png": "textures",
    ".wav": "audio",
    ".opus": "audio",
    ".pos": "metadata",
    ".dat": "metadata",
}

_SAFE_SEGMENT = re.compile(r"[^A-Za-z0-9_.-]+")


def sanitize_segment(value: str, fallback: str = UNKNOWN_CATEGORY) -> str:
    cleaned = _SAFE_SEGMENT.sub("_", value.strip()).strip(" .")
    if not cleaned or cleaned in {".", ".."}:
        return fallback
    return cleaned


def normalize_overrides(overrides: Mapping[str, str] | None) -> dict[str, str]:
    normalized: dict[str, str] = {}
    if not overrides:
        return normalized
    for suffix, category in overrides.items():
        key = suffix.strip().lower()
        if not key:
            continue
        if not key.startswith("."):
            key = "." + key
        normalized[key] = sanitize_segment(category)
    return normalized


def category_for(
    path: Path | str, overrides: Mapping[str, str] | None = None
) -> str:
    suffix = Path(path).suffix.lower()
    rules = normalize_overrides(overrides) if overrides else CATEGORIES
    if overrides and suffix not in rules:
        # User overrides extend the built-in rules instead of replacing them.
        merged = dict(CATEGORIES)
        merged.update(rules)
        rules = merged
    return rules.get(suffix, UNKNOWN_CATEGORY)


def resource_relative_path(
    package: str,
    relative: Path,
    layout: str,
    overrides: Mapping[str, str] | None = None,
) -> Path:
    """Where a resource lives inside ``resources/``."""
    if layout == "category":
        return Path(category_for(relative, overrides)) / package / relative
    if layout == "package":
        return Path(package) / relative
    raise ValueError(f"unknown layout: {layout}")


def _pattern_matches(pattern: str, resource_name: str) -> bool:
    normalized_name = resource_name.replace("\\", "/").lstrip("/").lower()
    normalized_pattern = pattern.replace("\\", "/").strip().lower()
    if normalized_pattern.startswith("data/"):
        normalized_pattern = normalized_pattern[5:]
    if not normalized_pattern:
        return False
    basename = normalized_name.rsplit("/", 1)[-1]
    if "/" not in normalized_pattern:
        return fnmatch.fnmatchcase(basename, normalized_pattern)
    return fnmatch.fnmatchcase(normalized_name, normalized_pattern)


def resource_selected(
    resource_name: str, patterns: Iterable[str] | None = None
) -> bool:
    """Match a resource against include/exclude glob patterns.

    Patterns are evaluated in order.  A pattern prefixed with ``!`` excludes
    matches.  Without any positive pattern everything starts selected, so
    ``["!*.dds"]`` means "everything except textures".  Examples:
    ``*.ecl``, ``ecldata1.ecl``, ``tex/*.dds``, ``!env*.dds``.
    """
    cleaned = [pattern.strip() for pattern in (patterns or []) if pattern.strip()]
    if not cleaned:
        return True
    positives = [pattern for pattern in cleaned if not pattern.startswith("!")]
    selected = not positives
    for raw in cleaned:
        exclude = raw.startswith("!")
        pattern = raw[1:].strip() if exclude else raw
        if pattern and _pattern_matches(pattern, resource_name):
            selected = not exclude
    return selected


def package_relative_path(relative: Path, layout: str) -> Path:
    """Strip the layout prefix from a path relative to ``resources/``."""
    parts = relative.parts
    if layout == "category" and len(parts) >= 2:
        return Path(*parts[2:])
    if layout == "package" and len(parts) >= 2:
        return Path(*parts[1:])
    return relative
