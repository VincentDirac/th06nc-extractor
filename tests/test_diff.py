from __future__ import annotations

import json
import shutil
from pathlib import Path

import msgpack
from PIL import Image

from helpers import (
    RESOURCE_CONTENTS,
    build_pkgl,
    create_synthetic_game,
    make_bgm_container,
    make_dds_bgra,
)
from th06nc_extractor.cli import main
from th06nc_extractor.diff import compare_games, format_diff_summary


def _make_version_pair(tmp_path: Path):
    old = create_synthetic_game(tmp_path / "old")
    new_game = tmp_path / "new" / "game"
    shutil.copytree(old.game_dir, new_game)

    resources = dict(RESOURCE_CONTENTS)
    resources["readme.txt"] = b"hello from the newer version with a longer body\n"
    resources["new_extra.txt"] = b"new resource"
    del resources["other.bin"]
    build_pkgl(new_game / "data" / "th06CM.dat", resources)
    build_pkgl(new_game / "data" / "th06NEW.dat", {"extra/file.txt": b"extra"})
    (new_game / "data" / "bgm" / "th06_01.opus").write_bytes(make_bgm_container(3))
    (new_game / "data" / "bgm2" / "th06_02.opus").write_bytes(make_bgm_container(1))
    (new_game / "th06nc.exe").write_bytes((new_game / "th06nc.exe").read_bytes() + b"v108")
    return old, new_game


def _resource_items(report, package_name):
    package = next(item for item in report["packages"] if item["package"] == package_name)
    return {item["name"]: item for item in package["resources"]}


def test_diff_content_mode_and_partial_extract(tmp_path):
    old, new_game = _make_version_pair(tmp_path)
    extract = tmp_path / "changed"
    report = compare_games(
        old.game_dir, new_game, extract_dir=extract, progress=lambda message: None
    )
    assert report["mode"] == "content"
    summary = report["summary"]
    assert summary["packages_added"] == 1
    assert summary["packages_removed"] == 0
    assert summary["packages_changed"] == 1
    assert summary["resources_added"] == 2
    assert summary["resources_removed"] == 1
    assert summary["resources_changed"] == 1
    assert summary["resources_same"] == 3
    assert summary["resource_errors"] == 0
    assert summary["loose_added"] == 1
    assert summary["loose_changed"] == 1
    assert summary["loose_same"] == 1
    assert summary["executable_status"] == "changed"
    assert summary["extracted_files"] == 5

    cm = _resource_items(report, "th06CM")
    assert cm["ecl/ecl01.ecl"]["status"] == "same"
    assert cm["readme.txt"]["status"] == "changed"
    assert cm["readme.txt"]["old_size"] != cm["readme.txt"]["new_size"]
    assert cm["readme.txt"]["old_sha256"] is None
    assert cm["new_extra.txt"]["status"] == "added"
    assert cm["other.bin"]["status"] == "removed"
    new_pkg = _resource_items(report, "th06NEW")
    assert new_pkg["extra/file.txt"]["status"] == "added"

    files = sorted(p.relative_to(extract).as_posix() for p in extract.rglob("*") if p.is_file())
    assert files == [
        "loose/bgm/th06_01.opus",
        "loose/bgm2/th06_02.opus",
        "th06CM/new_extra.txt",
        "th06CM/readme.txt",
        "th06NEW/extra/file.txt",
    ]
    assert (extract / "th06CM" / "readme.txt").read_bytes() == b"hello from the newer version with a longer body\n"
    assert not (extract / "th06CM" / "other.bin").exists()
    assert not (extract / "th06CM" / "ecl" / "ecl01.ecl").exists()


def test_diff_metadata_only_skips_hashing(tmp_path):
    old, new_game = _make_version_pair(tmp_path)
    report = compare_games(old.game_dir, new_game, metadata_only=True)
    assert report["mode"] == "metadata"
    summary = report["summary"]
    assert summary["resources_changed"] == 1
    assert summary["resources_added"] == 2
    assert summary["resources_removed"] == 1
    assert summary["resources_same"] == 0
    assert summary["resources_same_size"] == 3
    cm = _resource_items(report, "th06CM")
    assert cm["ecl/ecl01.ecl"]["status"] == "same_size"
    assert cm["ecl/ecl01.ecl"]["old_sha256"] is None
    assert cm["readme.txt"]["status"] == "changed"


def test_diff_filters_and_report_text(tmp_path):
    old, new_game = _make_version_pair(tmp_path)
    report = compare_games(
        old.game_dir,
        new_game,
        include_patterns=["*.ecl"],
        packages=["th06CM.dat"],
    )
    assert [item["package"] for item in report["packages"]] == ["th06CM"]
    summary = report["summary"]
    assert summary["resources_added"] == 0
    assert summary["resources_removed"] == 0
    assert summary["resources_changed"] == 0
    assert summary["resources_same"] == 1
    assert summary["loose_added"] == 0 and summary["loose_changed"] == 0

    text = format_diff_summary(report)
    assert "版本对比" in text
    assert "th06CM" in text
    missing = compare_games(
        old.game_dir, new_game, packages=["does_not_exist"]
    )
    assert any("未找到指定资源包" in item for item in missing["warnings"])

    # Content mode with equal size but different bytes must detect the change.
    same_size = tmp_path / "same_size"
    shutil.copytree(new_game, same_size)
    resources = dict(RESOURCE_CONTENTS)
    resources["other.bin"] = bytes(range(1, 17))  # same length as old, different bytes
    build_pkgl(same_size / "data" / "th06CM.dat", resources)
    report = compare_games(old.game_dir, same_size, include_patterns=["other.bin"])
    item = _resource_items(report, "th06CM")["other.bin"]
    assert item["status"] == "changed"
    assert item["old_size"] == item["new_size"] == 16


def test_cli_diff_json_report_and_extract(tmp_path, capsys):
    old, new_game = _make_version_pair(tmp_path)
    report_path = tmp_path / "report" / "diff.json"
    extract = tmp_path / "cli-changed"
    code = main(
        [
            "diff",
            "--old",
            str(old.game_dir),
            "--new",
            str(new_game),
            "--metadata-only",
            "--extract-changed",
            str(extract),
            "--report",
            str(report_path),
            "--json",
        ]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["mode"] == "metadata"
    assert payload["summary"]["packages_added"] == 1
    saved = json.loads(report_path.read_text(encoding="utf-8"))
    assert saved["summary"] == payload["summary"]
    assert (extract / "th06CM" / "readme.txt").is_file()
    assert (extract / "th06NEW" / "extra" / "file.txt").is_file()

    capsys.readouterr()
    code = main(["diff", "--old", str(old.game_dir), "--new", str(new_game), "--metadata-only"])
    assert code == 0
    text = capsys.readouterr().out
    assert "版本对比" in text
    assert "报告已写入" not in text
    assert "th06NEW" in text


def test_diff_localization_structured(tmp_path):
    old = create_synthetic_game(tmp_path / "old-loc")
    new_game = tmp_path / "new-loc" / "game"
    shutil.copytree(old.game_dir, new_game)
    old_loc = {
        "greeting": {"ja": "こんにちは", "zh-CN": "你好", "en": "Hello"},
        "keep": {"ja": "同じ", "zh-CN": "相同"},
        "bye": {"ja": "さようなら", "zh-CN": "再见"},
    }
    new_loc = {
        "greeting": {"ja": "こんにちは", "zh-CN": "您好", "en": "Hello"},
        "keep": {"ja": "同じ", "zh-CN": "相同"},
        "new": {"ja": "新しい", "zh-CN": "新的"},
    }
    resources = dict(RESOURCE_CONTENTS)
    resources["localization.msgpack"] = msgpack.packb(new_loc, use_bin_type=True)
    build_pkgl(new_game / "data" / "th06CM.dat", resources)
    old_resources = dict(RESOURCE_CONTENTS)
    old_resources["localization.msgpack"] = msgpack.packb(old_loc, use_bin_type=True)
    build_pkgl(old.package_path, old_resources)

    extract = tmp_path / "loc-changed"
    report = compare_games(
        old.game_dir,
        new_game,
        include_patterns=["localization.msgpack"],
        extract_dir=extract,
    )
    assert len(report["translation_diff"]) == 1
    entry = report["translation_diff"][0]
    assert entry["resource"] == "th06CM/localization.msgpack"
    assert entry["counts"] == {
        "keys_added": 1,
        "keys_removed": 1,
        "keys_changed": 1,
        "cells_changed": 1,
    }
    assert entry["keys_added"] == ["new"]
    assert entry["keys_removed"] == ["bye"]
    assert entry["keys_changed"] == [
        {
            "key": "greeting",
            "languages": {"zh-CN": {"old": "你好", "new": "您好"}},
        }
    ]
    assert entry["added_values"]["new"] == {"ja": "新しい", "zh-CN": "新的"}
    summary = report["summary"]
    assert summary["translation_keys_added"] == 1
    assert summary["translation_keys_removed"] == 1
    assert summary["translation_keys_changed"] == 1
    assert summary["translation_cells_changed"] == 1
    assert summary["extracted_files"] == 1
    assert (extract / "th06CM" / "localization.msgpack").is_file()
    translation_report = Path(report["translation_report"])
    assert translation_report == extract / "translation-diff.json"
    saved = json.loads(translation_report.read_text(encoding="utf-8"))
    assert saved["files"][0]["resource"] == "th06CM/localization.msgpack"
    text = format_diff_summary(report)
    assert "翻译差异" in text and "greeting" in text and "new" in text


def test_diff_localization_same_size_and_metadata_mode(tmp_path):
    old_game = create_synthetic_game(tmp_path / "old-loc2").game_dir
    new_game = tmp_path / "new-loc2" / "game"
    shutil.copytree(old_game, new_game)
    old_loc = {"k": {"ja": "あ", "zh-CN": "你好"}}
    new_loc = {"k": {"ja": "あ", "zh-CN": "您好"}}
    assert len(msgpack.packb(old_loc, use_bin_type=True)) == len(
        msgpack.packb(new_loc, use_bin_type=True)
    )
    old_resources = dict(RESOURCE_CONTENTS)
    old_resources["localization.msgpack"] = msgpack.packb(old_loc, use_bin_type=True)
    build_pkgl(old_game / "data" / "th06CM.dat", old_resources)
    new_resources = dict(RESOURCE_CONTENTS)
    new_resources["localization.msgpack"] = msgpack.packb(new_loc, use_bin_type=True)
    build_pkgl(new_game / "data" / "th06CM.dat", new_resources)

    content = compare_games(
        old_game, new_game, include_patterns=["localization.msgpack"]
    )
    assert content["summary"]["resources_changed"] == 1
    assert content["translation_diff"][0]["counts"]["cells_changed"] == 1
    assert content["translation_diff"][0]["keys_changed"][0]["languages"]["zh-CN"] == {
        "old": "你好",
        "new": "您好",
    }

    metadata = compare_games(
        old_game,
        new_game,
        include_patterns=["localization.msgpack"],
        metadata_only=True,
    )
    assert metadata["summary"]["resources_same_size"] == 1
    assert metadata["translation_diff"] == []


def test_diff_extract_dds_png(tmp_path):
    old = create_synthetic_game(tmp_path / "old-dds")
    new_game = tmp_path / "new-dds" / "game"
    shutil.copytree(old.game_dir, new_game)
    resources = dict(RESOURCE_CONTENTS)
    resources["textures/test.dds"] = make_dds_bgra()
    build_pkgl(new_game / "data" / "th06CM.dat", resources)

    extract = tmp_path / "dds-changed"
    report = compare_games(
        old.game_dir,
        new_game,
        include_patterns=["*.dds"],
        extract_dir=extract,
        convert_png=True,
    )
    counts = report["packages"][0]["counts"]
    assert counts["changed"] == 1 and counts["added"] == 0
    assert report["summary"]["extracted_files"] == 2
    assert report["summary"]["extracted_resources"] == 1
    dds = extract / "th06CM" / "textures" / "test.dds"
    png = extract / "th06CM" / "textures" / "test.png"
    assert dds.is_file() and png.is_file()
    with Image.open(png) as image:
        assert image.size == (2, 2)
        assert image.getpixel((0, 0)) == (255, 0, 0, 255)


def test_diff_missing_directory_raises(tmp_path):
    import pytest
    from th06nc_extractor.errors import Th06Error

    old = create_synthetic_game(tmp_path / "old")
    with pytest.raises(Th06Error, match="新版本游戏目录不存在"):
        compare_games(old.game_dir, tmp_path / "missing")
