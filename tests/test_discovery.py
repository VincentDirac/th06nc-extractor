from __future__ import annotations

from th06nc_extractor.discovery import discover_game, normalize_game_dir


def test_discover_from_game_dir(synthetic_game):
    files = discover_game(synthetic_game.game_dir)
    assert files.game_dir == synthetic_game.game_dir.resolve()
    assert files.exe_path == synthetic_game.exe_path.resolve()
    assert files.data_dir == synthetic_game.data_dir.resolve()
    assert [p.name for p in files.packages] == ["th06CM.dat"]
    assert files.ok and files.has_game_assets
    assert files.warnings == []


def test_discover_accepts_exe_dat_and_data_dir(synthetic_game):
    expected = synthetic_game.game_dir.resolve()
    assert discover_game(synthetic_game.exe_path).game_dir == expected
    assert discover_game(synthetic_game.package_path).game_dir == expected
    assert discover_game(synthetic_game.data_dir).game_dir == expected
    assert normalize_game_dir(synthetic_game.exe_path) == expected


def test_discover_package_filter(synthetic_game):
    found = discover_game(synthetic_game.game_dir, package_filter=["th06CM.dat"])
    assert [p.name for p in found.packages] == ["th06CM.dat"]
    missing = discover_game(synthetic_game.game_dir, package_filter=["nope"])
    assert missing.packages == []
    assert any("未找到指定的资源包" in item for item in missing.warnings)


def test_discover_missing_path(tmp_path):
    files = discover_game(tmp_path / "missing")
    assert not files.ok
    assert files.packages == []
    assert any("不存在" in item for item in files.warnings)


def test_discover_non_pkgl_dat_is_skipped(tmp_path):
    game = tmp_path / "game"
    data = game / "data"
    data.mkdir(parents=True)
    (data / "notes.dat").write_bytes(b"not a package")
    (game / "th06nc.exe").write_bytes(b"MZ")
    files = discover_game(game)
    assert files.packages == []
    assert any("非 PKGL" in item for item in files.warnings)
