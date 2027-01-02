from __future__ import annotations

import json
import struct
from pathlib import Path
from threading import Event
from typing import Any

import pytest
from helpers import (
    EXE_RESOURCE_PATHS,
    RESOURCE_CONTENTS,
    build_pkgl,
    make_bgm_container,
    make_dds_bc1,
)

from th06nc_extractor.config import AppConfig
from th06nc_extractor.ecl import resolve_thecl
from th06nc_extractor.errors import ConfigError, PipelineCancelled
from th06nc_extractor.pipeline import iter_package_resources, run_pipeline


def _base_config(synthetic_game, output_dir: Path, **overrides) -> AppConfig:
    values: dict[str, Any] = {
        "game_dir": str(synthetic_game.game_dir),
        "output_dir": str(output_dir),
        "collect_exe_resources": True,
        "decode_msgpack": True,
        "localization_tables": True,
        "parse_ecl": True,
        "use_thecl": False,
        "convert_textures": True,
        "skip_existing_textures": True,
        "clean_output": False,
    }
    values.update(overrides)
    return AppConfig(**values).validate()


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_pipeline_full_run(synthetic_game, tmp_path):
    output = tmp_path / "out"
    config = _base_config(synthetic_game, output)
    progress_events = []
    summary = run_pipeline(config, progress=progress_events.append)

    assert summary["status"] == "ok", summary.get("issues")
    assert summary["issues"] == []
    assert summary["output_dir"] == str(output)
    assert progress_events and progress_events[-1].fraction == 1.0
    assert (output / ".th06nc-output").is_file()

    # Step summaries.
    steps = summary["steps"]
    assert steps["packages"][0]["record_count"] == 5
    assert steps["packages"][0]["selected_count"] == 5
    assert steps["packages"][0]["written"] == 5
    assert steps["packages"][0]["skipped_by_filter"] == 0
    assert steps["exe"]["collected"] is True
    assert steps["exe"]["resource_count"] == 6
    assert steps["exe"]["package_count"] == 1
    assert steps["msgpack"]["decoded"] == 1
    assert steps["localization"]["languages"] == {"ja": 2, "zh-CN": 1}
    assert steps["localization"]["table_rows"] == 1
    assert steps["localization"]["missing_zh_cn"] == 1
    assert steps["ecl"]["parsed"] == 1
    assert steps["ecl"]["failed"] == 0
    assert steps["ecl"]["thecl_used"] == 0
    assert steps["audio"]["total"] == 2
    assert steps["audio"]["converted"] == 2
    assert steps["audio"]["failed"] == 0
    assert steps["audio"]["folders"] == ["bgm", "bgm2"]
    assert steps["textures"]["converted"] == 1
    assert steps["textures"]["failed"] == 0
    assert steps["audit"]["status"] == "ok"
    assert steps["audit"]["dat"]["selected_records"] == 5
    assert steps["audit"]["dat"]["missing"] == []
    assert steps["audit"]["dat"]["unexpected_files"] == []
    assert steps["audit"]["exe"]["unresolved"] == []

    # Resources land directly in their final category layout.
    resources = output / "resources"
    for relative in (
        "scripts/th06CM/ecl/ecl01.ecl",
        "localization/th06CM/localization.msgpack",
        "textures/th06CM/textures/test.dds",
        "text/th06CM/readme.txt",
        "other/th06CM/other.bin",
    ):
        assert (resources / relative).is_file(), relative
    assert sorted(
        path.relative_to(resources).as_posix()
        for path in resources.rglob("*")
        if path.is_file()
    ) == sorted(
        [
            "scripts/th06CM/ecl/ecl01.ecl",
            "localization/th06CM/localization.msgpack",
            "textures/th06CM/textures/test.dds",
            "text/th06CM/readme.txt",
            "other/th06CM/other.bin",
        ]
    )
    assert (resources / "text/th06CM/readme.txt").read_bytes() == b"hello from th06nc\n"

    # Decoded artifacts.
    assert (output / "manifests" / "th06CM.json").is_file()
    assert (output / "decoded" / "th06CM" / "localization.msgpack.json").is_file()
    assert (output / "decoded" / "th06CM" / "localization_ja.json").is_file()
    assert (output / "decoded" / "th06CM" / "localization_zh-CN.json").is_file()
    assert (output / "decoded" / "th06CM" / "localization_ja_zh-CN.csv").is_file()
    assert (output / "decoded" / "th06CM" / "localization_ja_zh-CN.md").is_file()
    ecl_asm = output / "decoded" / "ecl" / "th06CM" / "ecl" / "ecl01.ecl.asm"
    ecl_json = output / "decoded" / "ecl" / "th06CM" / "ecl" / "ecl01.ecl.json"
    assert ecl_asm.is_file() and "spellcard_start" in ecl_asm.read_text(encoding="utf-8")
    assert _load(ecl_json)["stats"]["instructions"] == 4
    png = output / "textures-png" / "th06CM" / "textures" / "test.png"
    assert png.is_file() and png.stat().st_size > 0
    for folder in ("bgm", "bgm2"):
        ogg = output / "audio-ogg" / folder / "th06_01.ogg"
        assert ogg.is_file() and ogg.read_bytes()[:4] == b"OggS"
    assert _load(output / "reports" / "audio.json")["converted"] == 2

    # Reports.
    for name in (
        "run.json",
        "audit.json",
        "ecl.json",
        "audio.json",
        "textures.json",
        "msgpack.json",
        "localization.json",
        "exe-resources.json",
    ):
        assert (output / "reports" / name).is_file(), name
    run_report = _load(output / "reports" / "run.json")
    assert run_report["status"] == "ok"


def test_pipeline_classic_root_layout(tmp_path, synthetic_game):
    root = tmp_path / "th06c"
    root.mkdir()
    build_pkgl(
        root / "th06CM.dat",
        RESOURCE_CONTENTS,
        compress_names={"readme.txt"},
    )
    exe = root / "th06c.exe"
    exe.write_bytes(
        b"MZ\x90\x00\x00" + b"\x00".join(
            item.encode("ascii") for item in EXE_RESOURCE_PATHS
        ) + b"\x00"
    )
    output = tmp_path / "out-classic"
    config = _base_config(synthetic_game, output)
    config.game_dir = str(root)
    summary = run_pipeline(config)

    assert summary["status"] == "ok", summary.get("issues")
    assert summary["game"]["edition"] == "classic"
    assert summary["game"]["edition_label"] == "原典（TH06C）"
    assert summary["game"]["packages"] == ["th06CM.dat"]
    assert summary["game"]["executable"] == str(exe.resolve())
    assert summary["steps"]["packages"][0]["written"] == 5
    assert summary["steps"]["ecl"]["parsed"] == 1
    assert summary["steps"]["textures"]["converted"] == 1
    assert summary["steps"]["audit"]["status"] == "ok"
    assert (output / "resources" / "scripts" / "th06CM" / "ecl" / "ecl01.ecl").is_file()
    assert (output / "textures-png" / "th06CM" / "textures" / "test.png").is_file()


def test_pipeline_on_demand_ecl_and_thecl(synthetic_game, tmp_path):
    output = tmp_path / "out-ecl"
    config = _base_config(
        synthetic_game,
        output,
        include_patterns=["*.ecl"],
        use_thecl=True,
    )
    summary = run_pipeline(config)
    assert summary["status"] == "ok", summary.get("issues")

    package = summary["steps"]["packages"][0]
    assert package["record_count"] == 5
    assert package["selected_count"] == 1
    assert package["written"] == 1
    assert package["skipped_by_filter"] == 4

    resources = output / "resources"
    extracted = [
        path.relative_to(resources).as_posix()
        for path in resources.rglob("*")
        if path.is_file()
    ]
    assert extracted == ["scripts/th06CM/ecl/ecl01.ecl"]

    manifest = _load(output / "manifests" / "th06CM.json")
    selected = {item["name"]: item["selected"] for item in manifest["resources"]}
    assert selected == {
        "ecl/ecl01.ecl": True,
        "localization.msgpack": False,
        "textures/test.dds": False,
        "readme.txt": False,
        "other.bin": False,
    }

    assert summary["steps"]["msgpack"]["total"] == 0
    assert summary["steps"]["localization"]["sources"] == 0
    assert summary["steps"]["audio"]["total"] == 0
    assert summary["steps"]["textures"]["total"] == 0
    assert not (output / "audio-ogg").exists()
    assert not (output / "textures-png" / "th06CM" / "textures" / "test.png").exists()
    assert summary["steps"]["audit"]["status"] == "ok"
    assert summary["steps"]["audit"]["dat"]["selected_records"] == 1
    assert summary["steps"]["audit"]["exe"]["unresolved"] == []

    base = output / "decoded" / "ecl" / "th06CM" / "ecl"
    assert (base / "ecl01.ecl.asm").is_file()
    assert (base / "ecl01.ecl.json").is_file()
    ecl_report = _load(output / "reports" / "ecl.json")
    assert ecl_report["total"] == 1 and ecl_report["parsed"] == 1
    assert ecl_report["thecl_path"] is not None

    if resolve_thecl() is None:
        assert ecl_report["thecl_used"] == 0
        assert any("未检测到 thecl.exe" in item for item in summary["warnings"])
    else:
        assert ecl_report["thecl_used"] == 1
        assert ecl_report["thecl_failed"] == 0
        thecl_asm = base / "ecl01.ecl.thecl.asm"
        assert thecl_asm.is_file() and thecl_asm.stat().st_size > 0
        assert "spellcard_start" in thecl_asm.read_text(encoding="utf-8", errors="replace")
        assert (output / "reports" / "th06.eclm").is_file()
        assert summary["steps"]["ecl"]["thecl_used"] == 1


def test_pipeline_include_exclude_dds(synthetic_game, tmp_path):
    output = tmp_path / "out-no-dds"
    config = _base_config(synthetic_game, output, include_patterns=["!*.dds"])
    summary = run_pipeline(config)
    assert summary["status"] == "ok", summary.get("issues")
    assert summary["steps"]["packages"][0]["written"] == 4
    assert summary["steps"]["packages"][0]["skipped_by_filter"] == 1
    assert summary["steps"]["textures"]["total"] == 0
    assert summary["steps"]["audit"]["dat"]["selected_records"] == 4
    assert not (output / "resources" / "textures").exists()


def test_pipeline_audio_only(synthetic_game, tmp_path):
    output = tmp_path / "out-audio"
    config = _base_config(
        synthetic_game,
        output,
        extract_packages=False,
        collect_exe_resources=False,
        decode_msgpack=False,
        localization_tables=False,
        parse_ecl=False,
        convert_textures=False,
        include_patterns=["*.opus"],
    )
    summary = run_pipeline(config)
    assert summary["status"] == "ok", summary.get("issues")
    assert summary["steps"]["audio"]["total"] == 2
    assert summary["steps"]["audio"]["converted"] == 2
    assert (output / "audio-ogg" / "bgm" / "th06_01.ogg").is_file()
    assert (output / "audio-ogg" / "bgm2" / "th06_01.ogg").is_file()
    assert not (output / "resources").exists() or not any((output / "resources").rglob("*"))
    assert _load(output / "reports" / "audio.json")["results"][0]["source"] == "bgm/th06_01.opus"


def test_pipeline_audio_embeds_pos_loop_points(tmp_path):
    game = tmp_path / "game"
    data = game / "data"
    for folder in ("bgm", "bgm2"):
        (data / folder).mkdir(parents=True)
        (data / folder / "th06_01.opus").write_bytes(make_bgm_container(4))
    build_pkgl(
        data / "th06MD.dat",
        {
            "th06_01.pos": struct.pack("<II", 441, 882),
            "th06_01o.pos": struct.pack("<II", 882, 1323),
        },
    )
    (game / "th06nc.exe").write_bytes(b"MZ\x90\x00")
    output = tmp_path / "out-loop"
    config = AppConfig(
        game_dir=str(game),
        output_dir=str(output),
        collect_exe_resources=False,
        decode_msgpack=False,
        localization_tables=False,
        parse_ecl=False,
        use_thecl=False,
        convert_bgm=True,
        embed_bgm_loop_points=True,
        convert_textures=False,
    ).validate()
    summary = run_pipeline(config)

    assert summary["status"] == "ok", summary.get("issues")
    audio = summary["steps"]["audio"]
    assert audio["total"] == 2
    assert audio["loop_points_enabled"] is True
    assert audio["loop_points_embedded"] == 2
    assert audio["loop_points_missing"] == 0
    report = _load(output / "reports" / "audio.json")
    by_source = {item["source"]: item for item in report["results"]}
    assert by_source["bgm/th06_01.opus"]["loop_start"] == 480
    assert by_source["bgm/th06_01.opus"]["loop_end"] == 960
    assert by_source["bgm2/th06_01.opus"]["loop_start"] == 960
    assert by_source["bgm2/th06_01.opus"]["loop_end"] == 1440
    bgm_ogg = (output / "audio-ogg" / "bgm" / "th06_01.ogg").read_bytes()
    bgm2_ogg = (output / "audio-ogg" / "bgm2" / "th06_01.ogg").read_bytes()
    assert b"LOOPSTART=480" in bgm_ogg and b"LOOPEND=960" in bgm_ogg
    assert b"LOOPSTART=960" in bgm2_ogg and b"LOOPEND=1440" in bgm2_ogg


def test_pipeline_no_matching_resource_is_reported(synthetic_game, tmp_path):
    output = tmp_path / "out-empty"
    config = _base_config(synthetic_game, output, include_patterns=["*.nomatch"])
    summary = run_pipeline(config)
    assert summary["status"] == "issues"
    assert any("未匹配任何资源" in item for item in summary["issues"])
    assert summary["steps"]["packages"][0]["selected_count"] == 0
    assert summary["steps"]["audit"]["dat"]["selected_records"] == 0


def test_pipeline_skip_existing_textures(synthetic_game, tmp_path):
    output = tmp_path / "out-skip"
    config = _base_config(
        synthetic_game,
        output,
        collect_exe_resources=False,
        decode_msgpack=False,
        localization_tables=False,
        parse_ecl=False,
    )
    first = run_pipeline(config)
    assert first["status"] == "ok", first.get("issues")
    assert first["steps"]["textures"]["converted"] == 1
    assert first["steps"]["textures"]["skipped"] == 0

    second = run_pipeline(config)
    assert second["status"] == "ok", second.get("issues")
    assert second["steps"]["textures"]["converted"] == 0
    assert second["steps"]["textures"]["skipped"] == 1
    assert second["steps"]["textures"]["succeeded"] == 1


def test_pipeline_clean_output_safety(synthetic_game, tmp_path):
    output = tmp_path / "out-clean"
    output.mkdir()
    (output / "precious.txt").write_text("do not delete", encoding="utf-8")
    config = _base_config(
        synthetic_game,
        output,
        collect_exe_resources=False,
        decode_msgpack=False,
        localization_tables=False,
        parse_ecl=False,
        convert_textures=False,
        clean_output=True,
    )
    with pytest.raises(ConfigError, match="只清理由本工具创建"):
        run_pipeline(config)
    assert (output / "precious.txt").is_file()

    # Once the directory carries the tool marker it may be cleaned.
    (output / ".th06nc-output").write_text("th06nc-extractor\n", encoding="utf-8")
    summary = run_pipeline(config)
    assert summary["status"] == "ok", summary.get("issues")
    assert not (output / "precious.txt").exists()
    assert (output / ".th06nc-output").is_file()


def test_pipeline_rejects_output_equal_to_game_dir(synthetic_game):
    config = _base_config(synthetic_game, synthetic_game.game_dir)
    with pytest.raises(ConfigError, match="输出目录"):
        run_pipeline(config)


def test_pipeline_dry_run_writes_nothing(synthetic_game, tmp_path):
    output = tmp_path / "dry-out"
    config = _base_config(synthetic_game, output)
    summary = run_pipeline(config, dry_run=True)
    assert summary["status"] == "dry-run"
    assert "packages" in summary["steps"] and "ecl" in summary["steps"]
    assert summary["game"]["packages"] == ["th06CM.dat"]
    assert not output.exists()


def test_pipeline_cancel(synthetic_game, tmp_path):
    output = tmp_path / "cancel-out"
    config = _base_config(synthetic_game, output)
    event = Event()
    event.set()
    with pytest.raises(PipelineCancelled):
        run_pipeline(config, cancel_event=event)
    assert (output / ".th06nc-output").is_file()
    assert not (output / "manifests" / "th06CM.json").exists()


def test_iter_package_resources_layouts(tmp_path):
    category = tmp_path / "cat"
    (category / "scripts" / "pkg" / "ecl").mkdir(parents=True)
    (category / "scripts" / "pkg" / "ecl" / "a.ecl").write_bytes(b"x")
    (category / "scripts" / "pkg" / "b.ecl").write_bytes(b"x")
    found = iter_package_resources(category, "category", ".ecl")
    assert [(pkg, rel.as_posix()) for pkg, rel, _ in found] == [
        ("pkg", "b.ecl"),
        ("pkg", "ecl/a.ecl"),
    ]
    package = tmp_path / "pkg-layout"
    (package / "pkg" / "ecl").mkdir(parents=True)
    (package / "pkg" / "ecl" / "a.ecl").write_bytes(b"x")
    found = iter_package_resources(package, "package", ".ecl")
    assert [(pkg, rel.as_posix()) for pkg, rel, _ in found] == [("pkg", "ecl/a.ecl")]
    assert iter_package_resources(tmp_path / "missing", "category", ".ecl") == []


def test_pipeline_texture_workers_parallel_and_serial(tmp_path):
    game_dir = tmp_path / "multi-game"
    data_dir = game_dir / "data"
    data_dir.mkdir(parents=True)
    resources = {f"textures/t{index}.dds": make_dds_bc1() for index in range(6)}
    build_pkgl(data_dir / "th06CM.dat", resources)
    (game_dir / "th06nc.exe").write_bytes(b"MZ")
    for workers in (3, 1):
        output = tmp_path / f"out-workers-{workers}"
        config = AppConfig(
            game_dir=str(game_dir),
            output_dir=str(output),
            collect_exe_resources=False,
            decode_msgpack=False,
            localization_tables=False,
            parse_ecl=False,
            use_thecl=False,
            convert_bgm=False,
            convert_textures=True,
            skip_existing_textures=False,
            texture_workers=workers,
            clean_output=False,
        ).validate()
        summary = run_pipeline(config)
        assert summary["status"] == "ok", summary.get("issues")
        textures = summary["steps"]["textures"]
        assert textures["total"] == 6
        assert textures["converted"] == 6
        assert textures["failed"] == 0
        assert textures["workers"] == workers
        report = _load(output / "reports" / "textures.json")
        assert report["workers"] == workers
        assert len(report["results"]) == 6
        assert all(item["ok"] for item in report["results"])
        assert [item["source"] for item in report["results"]] == [
            f"textures/th06CM/textures/t{index}.dds" for index in range(6)
        ]
        for index in range(6):
            assert (
                output / "textures-png" / "th06CM" / "textures" / f"t{index}.png"
            ).is_file()
