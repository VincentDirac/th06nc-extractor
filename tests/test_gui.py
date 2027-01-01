from __future__ import annotations

import json

import pytest

tk = pytest.importorskip("tkinter")


@pytest.fixture
def tk_root():
    try:
        root = tk.Tk()
    except tk.TclError as error:
        pytest.skip(f"当前环境无法创建 Tk 窗口: {error}")
    root.withdraw()
    try:
        yield root
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


def test_gui_launch_smoke(tmp_path, capsys):
    from th06nc_extractor import gui

    code = gui.main(["--smoke-test", "--config", str(tmp_path / "gui.toml")])
    assert code == 0


def test_resource_selection_dialog(tk_root, synthetic_game, tmp_path):
    from th06nc_extractor.gui import ResourceSelectionDialog

    dialog = ResourceSelectionDialog(
        tk_root,
        game_dir=str(synthetic_game.game_dir),
        executable="th06nc.exe",
        data_dir="data",
        selected_packages=[],
        initial_patterns=["*.ecl"],
    )
    try:
        tk_root.update_idletasks()
        assert dialog._package_order == ["th06CM"]
        assert dialog._selected == {"th06CM"}
        values = dialog.tree.item("th06CM", "values")
        assert values[0] == "☑"
        assert values[2] == "1"  # matched by *.ecl
        assert values[3] == "5"  # total in package
        assert dialog.preview.size() == 1
        assert dialog.preview.get(0) == "[th06CM] ecl/ecl01.ecl"
        assert dialog._patterns() == ["*.ecl"]

        dialog._pattern_var.set("!*.dds")
        tk_root.update_idletasks()
        assert dialog.tree.item("th06CM", "values")[2] == "4"
        assert dialog.preview.size() == 4

        dialog._select_none()
        assert dialog._selected == set()
        assert dialog.tree.item("th06CM", "values")[0] == "☐"
        assert dialog.preview.size() == 0
        dialog._select_all()
        assert dialog._selected == {"th06CM"}

        dialog._pattern_var.set("*.ecl")
        dialog._confirm()
        # All packages selected -> empty package list means "all packages".
        assert dialog.result == ([], ["*.ecl"])
    finally:
        try:
            if dialog.winfo_exists():
                dialog.destroy()
        except tk.TclError:
            pass


def test_resource_selection_dialog_explicit_all_packages(tk_root, synthetic_game):
    from th06nc_extractor.gui import ResourceSelectionDialog

    dialog = ResourceSelectionDialog(
        tk_root,
        game_dir=str(synthetic_game.game_dir),
        executable="th06nc.exe",
        data_dir="data",
        selected_packages=["th06CM"],
        initial_patterns=[],
    )
    try:
        tk_root.update_idletasks()
        assert dialog._selected == {"th06CM"}
        assert dialog.tree.item("th06CM", "values")[2] == "5"
        dialog._confirm()
        assert dialog.result == ([], [])
    finally:
        try:
            if dialog.winfo_exists():
                dialog.destroy()
        except tk.TclError:
            pass
