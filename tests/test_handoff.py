from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from helpers import build_pkgl, make_ecl_bytes

from th06nc_extractor.config import AppConfig
from th06nc_extractor.errors import ConfigError
from th06nc_extractor.handoff import (
    HANDOFF_FORMAT,
    HANDOFF_MARKER,
    resolve_handoff_dir,
    validate_handoff_destination,
)
from th06nc_extractor.pipeline import run_pipeline


def _config(
    game_dir: Path, output: Path, handoff: Path, **overrides: Any
) -> AppConfig:
    values: dict[str, Any] = {
        "game_dir": str(game_dir),
        "output_dir": str(output),
        "handoff_dir": str(handoff),
        "collect_exe_resources": False,
        "decode_msgpack": False,
        "localization_tables": False,
        "parse_ecl": False,
        "use_thecl": False,
        "convert_bgm": False,
        "convert_textures": False,
    }
    values.update(overrides)
    return AppConfig(**values).validate()


def test_handoff_classic_flat_export_dedup_and_marker(tmp_path):
    root = tmp_path / "th06c"
    root.mkdir()
    (root / "th06c.exe").write_bytes(b"MZclassic")
    build_pkgl(
        root / "th06CM.dat",
        {
            "ascii.anm": b"anm-data",
            "ver0103.dat": b"same-version",
            "dup.dat": b"same-dup",
        },
    )
    build_pkgl(
        root / "th06ST.dat",
        {
            "ecldata1.ecl": make_ecl_bytes(),
            "ver0103.dat": b"same-version",
            "dup.dat": b"same-dup",
        },
    )
    output = tmp_path / "out"
    handoff = tmp_path / "handoff"
    summary = run_pipeline(_config(root, output, handoff))

    assert summary["status"] == "ok", summary.get("issues")
    assert summary["game"]["edition"] == "classic"
    handoff_summary = summary["steps"]["handoff"]
    assert handoff_summary["enabled"] is True
    assert handoff_summary["unique_files"] == 4
    assert handoff_summary["duplicate_identical"] == 2
    assert handoff_summary["duplicate_files"] == ["dup.dat", "ver0103.dat"]
    assert handoff_summary["conflicts"] == 0
    assert handoff_summary["executable"] == "th06c.exe"
    assert handoff_summary["thunpack_ready"] is True
    assert summary["reports"]["handoff"] == str(handoff / HANDOFF_MARKER)

    top_files = sorted(path.name for path in handoff.iterdir() if path.is_file())
    assert top_files == [
        "ascii.anm",
        "dup.dat",
        "ecldata1.ecl",
        "handoff.json",
        "th06c.exe",
        "ver0103.dat",
    ]
    assert (handoff / "ascii.anm").read_bytes() == b"anm-data"
    assert (handoff / "th06c.exe").read_bytes() == b"MZclassic"
    assert not (handoff / "th06CM.dat").exists()  # never include PKGL archives
    marker = json.loads((handoff / HANDOFF_MARKER).read_text(encoding="utf-8"))
    assert marker["format"] == HANDOFF_FORMAT
    assert marker["edition"] == "classic"
    assert marker["edition_label"] == "原典（TH06C）"
    assert marker["thunpack_ready"] is True
    assert marker["filtered"] is False
    assert marker["source_files"] == 6
    assert marker["unique_files"] == 4
    assert marker["duplicate_identical"] == 2
    assert marker["conflicts"] == []
    assert "thunpack.exe unpack" in marker["thunpack_usage"]


def test_handoff_different_duplicate_bytes_go_to_conflicts(tmp_path):
    root = tmp_path / "th06c"
    root.mkdir()
    (root / "th06c.exe").write_bytes(b"MZclassic")
    build_pkgl(root / "th06CM.dat", {"same.bin": b"from-CM"})
    build_pkgl(root / "th06ST.dat", {"same.bin": b"from-ST"})
    output = tmp_path / "out"
    handoff = tmp_path / "handoff"
    summary = run_pipeline(_config(root, output, handoff))

    assert summary["status"] == "issues"
    assert summary["steps"]["handoff"]["conflicts"] == 1
    assert any("同名异内容冲突" in item for item in summary["issues"])
    assert (handoff / "same.bin").read_bytes() == b"from-CM"
    conflict = handoff / "_conflicts" / "th06ST" / "same.bin"
    assert conflict.read_bytes() == b"from-ST"
    marker = json.loads((handoff / HANDOFF_MARKER).read_text(encoding="utf-8"))
    assert marker["conflicts"][0]["name"] == "same.bin"
    assert marker["conflicts"][0]["first_package"] == "th06CM"


def test_handoff_filtered_new_classic_includes_executable(synthetic_game, tmp_path):
    output = tmp_path / "out-new"
    handoff = tmp_path / "handoff-new"
    config = _config(
        synthetic_game.game_dir,
        output,
        handoff,
        include_patterns=["*.ecl"],
    )
    summary = run_pipeline(config)

    assert summary["status"] == "ok", summary.get("issues")
    handoff_summary = summary["steps"]["handoff"]
    assert handoff_summary["unique_files"] == 1
    assert handoff_summary["filtered"] is True
    assert handoff_summary["executable"] == "th06nc.exe"
    assert handoff_summary["executable_copied"] is True
    assert handoff_summary["thunpack_ready"] is True
    assert any("仅包含本次筛选出的资源" in item for item in handoff_summary["notes"])
    assert any(
        "thunpack 0.4.1+" in item for item in handoff_summary["notes"]
    )
    assert any(
        "仅生成 anm/anm.txt" in item for item in handoff_summary["notes"]
    )
    assert any(
        item.startswith("handoff:") and "仅包含" in item
        for item in summary["warnings"]
    )
    assert (handoff / "ecl" / "ecl01.ecl").is_file()
    assert (handoff / "th06nc.exe").is_file()


def test_handoff_directory_validation_and_rerun(tmp_path, synthetic_game):
    output = tmp_path / "out"
    game_dir = synthetic_game.game_dir
    with pytest.raises(ConfigError, match="游戏目录"):
        resolve_handoff_dir(game_dir / "handoff", output_dir=output, game_dir=game_dir)
    with pytest.raises(ConfigError, match="输出目录"):
        resolve_handoff_dir(output, output_dir=output, game_dir=game_dir)
    with pytest.raises(ConfigError, match="生成子目录"):
        resolve_handoff_dir(
            output / "resources" / "handoff", output_dir=output, game_dir=game_dir
        )

    foreign = tmp_path / "foreign"
    foreign.mkdir()
    (foreign / "keep.txt").write_text("user data", encoding="utf-8")
    with pytest.raises(ConfigError, match="非空且不是本工具生成"):
        validate_handoff_destination(foreign)

    handoff = tmp_path / "handoff"
    first = run_pipeline(_config(game_dir, output, handoff, include_patterns=["*.ecl"]))
    assert first["status"] == "ok"
    (handoff / "stale.bin").write_bytes(b"old")
    second = run_pipeline(
        _config(game_dir, output, handoff, include_patterns=["*.ecl"])
    )
    assert second["status"] == "ok"
    assert not (handoff / "stale.bin").exists()
    assert (handoff / HANDOFF_MARKER).is_file()
