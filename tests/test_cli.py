from __future__ import annotations

import hashlib
import json

from th06nc_extractor import __version__
from th06nc_extractor.cli import main
from th06nc_extractor.config import load_config


def test_cli_version_and_help(capsys):
    try:
        main(["--version"])
    except SystemExit as error:
        assert error.code == 0
    assert __version__ in capsys.readouterr().out
    try:
        main(["--help"])
    except SystemExit as error:
        assert error.code == 0
    out = capsys.readouterr().out
    assert "run" in out and "gui" in out and "config" in out


def test_cli_config_set_show_path(tmp_path, capsys, synthetic_game):
    config_path = tmp_path / "config.toml"
    code = main(
        [
            "config",
            "set",
            "--config",
            str(config_path),
            "game_dir",
            str(synthetic_game.game_dir),
            "packages",
            "th06CM.dat",
            "include_patterns",
            "*.ecl, !*.dds",
            "parse_ecl",
            "false",
        ]
    )
    assert code == 0
    config = load_config(config_path)
    assert config.game_dir == str(synthetic_game.game_dir)
    assert config.packages == ["th06CM"]
    assert config.include_patterns == ["*.ecl", "!*.dds"]
    assert config.parse_ecl is False

    capsys.readouterr()
    assert main(["config", "path", "--config", str(config_path)]) == 0
    assert capsys.readouterr().out.strip() == str(config_path)

    capsys.readouterr()
    assert main(["config", "show", "--json", "--config", str(config_path)]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["packages"] == ["th06CM"]
    assert shown["parse_ecl"] is False


def test_cli_config_init(tmp_path, capsys):
    config_path = tmp_path / "init.toml"
    assert main(["config", "init", "--config", str(config_path)]) == 0
    assert config_path.is_file()
    assert main(["config", "init", "--config", str(config_path)]) == 1
    assert main(["config", "init", "--config", str(config_path), "--force"]) == 0


def test_cli_config_set_rejects_bad_pairs_and_values(tmp_path, capsys):
    config_path = tmp_path / "bad.toml"
    assert main(["config", "set", "--config", str(config_path), "parse_ecl"]) == 1
    assert main(["config", "set", "--config", str(config_path), "parse_ecl", "maybe"]) == 1
    assert not config_path.exists()


def test_cli_check(synthetic_game, tmp_path, capsys):
    config_path = tmp_path / "check.toml"
    capsys.readouterr()
    code = main(
        [
            "check",
            "--config",
            str(config_path),
            "--game",
            str(synthetic_game.game_dir),
            "--json",
        ]
    )
    result = json.loads(capsys.readouterr().out)
    assert code == 0
    assert result["ready"] is True
    assert result["packages"] == ["th06CM.dat"]
    assert result["executable"].endswith("th06nc.exe")
    assert "thecl" in result and "ffmpeg" in result
    expected_sha = hashlib.sha256(
        (synthetic_game.game_dir / "th06nc.exe").read_bytes()
    ).hexdigest()
    assert result["exe_sha256"] == expected_sha
    assert result["exe_size"] == (synthetic_game.game_dir / "th06nc.exe").stat().st_size
    assert result["known_build"] is None

    capsys.readouterr()
    code = main(["check", "--config", str(config_path), "--game", str(tmp_path / "nope")])
    assert code == 1
    assert "结论" in capsys.readouterr().out


def test_cli_check_classic_game(tmp_path, capsys):
    root = tmp_path / "th06c"
    root.mkdir()
    (root / "th06c.exe").write_bytes(b"MZ")
    (root / "th06CM.dat").write_bytes(b"PKGL" + b"\x00" * 16)
    (root / "th06ST.dat").write_bytes(b"PKGL" + b"\x00" * 16)
    (root / "msg1.dat").write_bytes(b"loose classic text")

    config_path = tmp_path / "check-classic.toml"
    capsys.readouterr()
    code = main(
        [
            "check",
            "--config",
            str(config_path),
            "--game",
            str(root),
            "--json",
        ]
    )
    result = json.loads(capsys.readouterr().out)
    assert code == 0
    assert result["edition"] == "classic"
    assert result["edition_label"] == "原典（TH06C）"
    assert result["ready"] is True
    assert result["executable"].endswith("th06c.exe")
    assert result["packages"] == ["th06CM.dat", "th06ST.dat"]
    assert result["warnings"] == []

    capsys.readouterr()
    code = main(["check", "--config", str(config_path), "--game", str(root)])
    out = capsys.readouterr().out
    assert code == 0
    assert "版本：原典（TH06C）" in out
    assert "EXE SHA-256：" in out and "未登记" in out
    assert "结论：可以开始处理" in out


def test_cli_check_recognizes_known_build(tmp_path, capsys, monkeypatch):
    from th06nc_extractor import cli as cli_module

    root = tmp_path / "th06c"
    root.mkdir()
    exe_bytes = b"MZ-known-build"
    (root / "th06c.exe").write_bytes(exe_bytes)
    (root / "th06CM.dat").write_bytes(b"PKGL" + b"\x00" * 16)
    sha = hashlib.sha256(exe_bytes).hexdigest()
    monkeypatch.setitem(
        cli_module.KNOWN_NEW_CLASSIC_BUILDS,
        sha,
        {
            "build": "12345678",
            "version": "9.9.9",
            "notice_date": "2026-01-01",
        },
    )
    config_path = tmp_path / "check-known.toml"
    capsys.readouterr()
    code = main(
        ["check", "--config", str(config_path), "--game", str(root), "--json"]
    )
    result = json.loads(capsys.readouterr().out)
    assert code == 0
    assert result["known_build"] == {
        "build": "12345678",
        "version": "9.9.9",
        "notice_date": "2026-01-01",
    }

    capsys.readouterr()
    code = main(["check", "--config", str(config_path), "--game", str(root)])
    out = capsys.readouterr().out
    assert code == 0
    assert sha in out
    assert (
        "已知构建：Steam build 12345678 · 9.9.9（公告 2026-01-01）"
    ) in out


def test_known_new_classic_builds_table():
    from th06nc_extractor.discovery import KNOWN_NEW_CLASSIC_BUILDS

    by_build = {entry["build"]: sha for sha, entry in KNOWN_NEW_CLASSIC_BUILDS.items()}
    assert by_build["25306795"] == (
        "48630a42a2eb6762d0db2a7e0d151203efbe67220fef7d2f9d0d51857928ac82"
    )
    assert by_build["27253772"] == (
        "ef36252b990b9b4a402f7e1730758b3af0e924b7ed21f14c2df726987534c90d"
    )
    assert by_build["27438036"] == (
        "aaaf4bb974a4e652cd5a7a573af6c28104d5d413d7594df9115358c053f23b55"
    )
    assert by_build["25160848"] == (
        "07850c8c6e469c0e82c13423e6d0d096a88d693455bdacacbb44c0aa3bcce473"
    )
    assert all(len(sha) == 64 for sha in KNOWN_NEW_CLASSIC_BUILDS)
    assert all(
        entry.get("build") and entry.get("version") and entry.get("notice_date")
        for entry in KNOWN_NEW_CLASSIC_BUILDS.values()
    )


def test_cli_run_with_include(synthetic_game, tmp_path, capsys):
    config_path = tmp_path / "run.toml"
    output = tmp_path / "out-cli"
    capsys.readouterr()
    code = main(
        [
            "run",
            "--config",
            str(config_path),
            "--game",
            str(synthetic_game.game_dir),
            "--output",
            str(output),
            "--include",
            "*.ecl",
            "--no-use-thecl",
            "--json",
        ]
    )
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["status"] == "ok", payload.get("issues")
    assert payload["config"]["include_patterns"] == ["*.ecl"]
    assert payload["steps"]["packages"][0]["written"] == 1
    assert payload["steps"]["ecl"]["parsed"] == 1
    assert (output / "decoded" / "ecl" / "th06CM" / "ecl" / "ecl01.ecl.asm").is_file()


def test_cli_run_handoff_dir(synthetic_game, tmp_path, capsys):
    output = tmp_path / "out-handoff-cli"
    handoff = tmp_path / "handoff-cli"
    code = main(
        [
            "run",
            "--config",
            str(tmp_path / "handoff-cli.toml"),
            "--game",
            str(synthetic_game.game_dir),
            "--output",
            str(output),
            "--handoff-dir",
            str(handoff),
            "--include",
            "*.ecl",
            "--no-use-thecl",
            "--json",
        ]
    )
    payload = json.loads(capsys.readouterr().out)
    assert code == 0, payload.get("issues")
    assert payload["config"]["handoff_dir"] == str(handoff)
    assert payload["steps"]["handoff"]["enabled"] is True
    assert payload["steps"]["handoff"]["unique_files"] == 1
    assert payload["steps"]["handoff"]["thunpack_ready"] is True
    assert (handoff / "handoff.json").is_file()
    assert (handoff / "ecl" / "ecl01.ecl").is_file()
    assert (handoff / "th06nc.exe").is_file()


def test_cli_run_dry_run(synthetic_game, tmp_path, capsys):
    output = tmp_path / "dry-cli"
    capsys.readouterr()
    code = main(
        [
            "run",
            "--game",
            str(synthetic_game.game_dir),
            "--output",
            str(output),
            "--config",
            str(tmp_path / "dry.toml"),
            "--dry-run",
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "预演模式" in out
    assert "th06CM.dat" in out
    assert not output.exists()


def test_cli_run_returns_one_on_issues(synthetic_game, tmp_path, capsys):
    code = main(
        [
            "run",
            "--game",
            str(synthetic_game.game_dir),
            "--output",
            str(tmp_path / "out-issues"),
            "--config",
            str(tmp_path / "issues.toml"),
            "--include",
            "*.nomatch",
            "--json",
        ]
    )
    payload = json.loads(capsys.readouterr().out)
    assert code == 1
    assert payload["status"] == "issues"
    assert any("未匹配任何资源" in item for item in payload["issues"])
