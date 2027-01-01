from __future__ import annotations

from th06nc_extractor.discovery import (
    EDITION_CLASSIC,
    EDITION_NEW_CLASSIC,
    EDITION_STANDARD,
    discover_game,
    normalize_game_dir,
)


def _make_classic_game(tmp_path):
    root = tmp_path / "th06c"
    root.mkdir()
    (root / "th06c.exe").write_bytes(b"MZ")
    (root / "th06CM.dat").write_bytes(b"PKGL" + b"\x00" * 16)
    (root / "th06ST.dat").write_bytes(b"PKGL" + b"\x00" * 16)
    (root / "msg1.dat").write_bytes(b"dialogue data")
    (root / "ver0103.dat").write_bytes(b"ver")
    return root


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
    assert files.edition == EDITION_NEW_CLASSIC
    assert files.packages == []
    assert any("非 PKGL" in item for item in files.warnings)


def test_discover_classic_layout_and_inputs(tmp_path):
    root = _make_classic_game(tmp_path)
    files = discover_game(root)
    assert files.edition == EDITION_CLASSIC
    assert files.game_dir == root.resolve()
    assert files.exe_path == (root / "th06c.exe").resolve()
    assert files.data_dir == root.resolve()
    assert [item.name for item in files.packages] == ["th06CM.dat", "th06ST.dat"]
    assert files.warnings == []
    assert files.ok and files.has_game_assets
    info = files.to_dict()
    assert info["edition"] == EDITION_CLASSIC
    assert info["edition_label"] == "原典（TH06C）"

    assert discover_game(root / "th06c.exe").edition == EDITION_CLASSIC
    from_dat = discover_game(root / "th06CM.dat")
    assert from_dat.game_dir == root.resolve()
    assert from_dat.edition == EDITION_CLASSIC
    assert [item.name for item in from_dat.packages] == ["th06CM.dat", "th06ST.dat"]


def test_discover_classic_package_filter(tmp_path):
    root = _make_classic_game(tmp_path)
    found = discover_game(root, package_filter=["th06cm.dat"])
    assert [item.name for item in found.packages] == ["th06CM.dat"]
    assert found.warnings == []

    missing = discover_game(root, package_filter=["nope"])
    assert missing.packages == []
    assert any("未找到指定的资源包" in item for item in missing.warnings)
    assert any("原典游戏目录中没有可用的 PKGL" in item for item in missing.warnings)


def test_discover_standard_th06_not_misclassified(tmp_path):
    root = tmp_path / "th06"
    root.mkdir()
    (root / "th06.exe").write_bytes(b"MZ")
    (root / "th06c.exe").write_bytes(b"MZ")
    (root / "th06_IN.DAT").write_bytes(b"standard th06 archive")
    (root / "th06c_IN.DAT").write_bytes(b"localized standard archive")
    files = discover_game(root)
    assert files.edition == EDITION_STANDARD
    assert files.packages == []
    assert not files.ok and not files.has_game_assets
    assert files.exe_path == (root / "th06.exe").resolve()
    assert any(
        "标准 TH06 DAT" in item and "thwiki-extract" in item
        for item in files.warnings
    )
    info = files.to_dict()
    assert info["edition_label"] == "原版 / 汉化版（标准 TH06 DAT）"
