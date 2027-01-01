from __future__ import annotations

from pathlib import Path

from th06nc_extractor.resources import (
    CATEGORIES,
    category_for,
    package_relative_path,
    resource_relative_path,
    resource_selected,
    sanitize_segment,
)


def test_category_lookup_and_overrides():
    assert category_for("a.ecl") == "scripts"
    assert category_for("a.DDS") == "textures"
    assert category_for("a.unknown") == "other"
    assert category_for("a.bin", {".bin": "other"}) == "other"
    # Overrides extend built-in categories rather than replacing them.
    assert category_for("a.ecl", {".bin": "other"}) == "scripts"
    assert CATEGORIES[".ecl"] == "scripts"


def test_resource_relative_path_layouts():
    rel = Path("ecl") / "sub" / "x.ecl"
    assert (
        resource_relative_path("th06CM", rel, "category").as_posix()
        == "scripts/th06CM/ecl/sub/x.ecl"
    )
    assert (
        resource_relative_path("th06CM", rel, "package").as_posix()
        == "th06CM/ecl/sub/x.ecl"
    )
    assert (
        resource_relative_path("th06CM", Path("x.bin"), "category", {".bin": "misc"})
        .as_posix()
        == "misc/th06CM/x.bin"
    )
    assert (
        package_relative_path(Path("scripts/th06CM/ecl/x.ecl"), "category").as_posix()
        == "ecl/x.ecl"
    )
    assert (
        package_relative_path(Path("th06CM/ecl/x.ecl"), "package").as_posix()
        == "ecl/x.ecl"
    )


def test_sanitize_segment():
    assert sanitize_segment(" weird name! ") == "weird_name_"
    assert sanitize_segment("...") == "other"
    assert sanitize_segment("", "fallback") == "fallback"


def test_resource_selected_include_exclude():
    assert resource_selected("ecl/ecl01.ecl", []) is True
    assert resource_selected("ecl/ecl01.ecl", None) is True
    assert resource_selected("ecl/ecl01.ecl", ["*.ecl"]) is True
    assert resource_selected("textures/t.dds", ["*.ecl"]) is False
    assert resource_selected("textures/t.dds", ["!*.dds"]) is False
    assert resource_selected("readme.txt", ["!*.dds"]) is True
    # Exclude overrides an earlier include; a later include re-adds.
    assert resource_selected("ecl/ecl01.ecl", ["*.ecl", "!ecl01.ecl"]) is False
    assert resource_selected("ecl/ecl01.ecl", ["*.ecl", "!*.ecl", "ecl01.ecl"]) is True
    # data/ prefix, directory patterns and case-insensitivity.
    assert resource_selected("ecl01.ecl", ["data/ecl01.ecl"]) is True
    assert resource_selected("ECL/ECL01.ECL", ["*.ecl"]) is True
    assert resource_selected("ecl/sub/a.ecl", ["ecl/*"]) is True
    assert resource_selected("other/sub/a.ecl", ["ecl/*"]) is False
    # Patterns match basename when no slash is present.
    assert resource_selected("ecl/sub/a.ecl", ["a.ecl"]) is True
