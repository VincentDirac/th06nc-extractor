from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from PIL import Image

tk = pytest.importorskip("tkinter")


def _tree_values(tree, iid: str):
    """Return a Treeview row's values as a tuple (Tk yields tuple | "")."""
    values = tree.item(iid, "values")
    assert isinstance(values, tuple)
    return values


def _walk_tree(tree, parent: str = "") -> list[str]:
    """Return every iid in a Treeview, depth first."""
    found: list[str] = []
    for iid in tree.get_children(parent):
        found.append(iid)
        found.extend(_walk_tree(tree, iid))
    return found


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


def test_diff_dialog_render_and_save_report(tk_root, synthetic_game, tmp_path):
    from th06nc_extractor.diff import compare_games
    from th06nc_extractor.gui import DiffDialog

    dialog = DiffDialog(
        tk_root,
        initial_old=str(synthetic_game.game_dir),
        initial_new=str(synthetic_game.game_dir),
    )
    try:
        tk_root.update_idletasks()
        assert dialog.old_var.get() == str(synthetic_game.game_dir)
        assert dialog.empty_card.grid_info() != {}
        assert dialog.result_card.grid_info() == {}
        assert dialog.detail.prev_button.cget("style") == "Tool.TButton"
        assert all(dialog.wm_resizable())
        assert dialog.transient() == ""
        dialog._toggle_settings()
        assert dialog.form_card.grid_info() == {}
        assert dialog.collapse_button.cget("text") == "展开设置"
        dialog._toggle_settings()
        assert dialog.form_card.grid_info() != {}
        assert dialog.collapse_button.cget("text") == "收起设置"
        assert dialog.extract_entry.instate(["disabled"])
        dialog.extract_var.set(True)
        dialog._toggle_extract()
        assert not dialog.extract_entry.instate(["disabled"])
        assert dialog.extract_entry.grid_info() != {}
        dialog.extract_var.set(False)
        dialog._toggle_extract()
        assert dialog.extract_entry.instate(["disabled"])
        assert dialog.extract_entry.grid_info() == {}

        report = compare_games(
            synthetic_game.game_dir,
            synthetic_game.game_dir,
            metadata_only=True,
        )
        dialog._render_report(report)
        assert dialog.empty_card.grid_info() == {}
        assert dialog.result_card.grid_info() != {}
        assert "资源：新增 0 / 变化 0 / 移除 0 / 相同 0" in dialog.summary_var.get()
        assert "同大小 5" in dialog.summary_var.get()
        assert not dialog.save_button.instate(["disabled"])
        # Same-sized resources are hidden by default; toggling shows them.
        dialog.show_same_var.set(True)
        dialog._on_toggle_same()
        assert any(
            "localization.msgpack" in _tree_values(dialog.tree, iid)[1]
            for iid in dialog.tree.get_children()
        )
        target = next(
            iid
            for iid in dialog.tree.get_children()
            if "localization.msgpack" in _tree_values(dialog.tree, iid)[1]
        )
        dialog._show_iid(target)
        assert dialog.detail._text_diff is not None
        assert "こんにちは" in dialog.detail._text_diff.left_content.get("1.0", "end")

        output = tmp_path / "diff.json"
        dialog._write_report(output)
        saved = json.loads(output.read_text(encoding="utf-8"))
        assert saved["format"] == "th06nc-diff-v1"
        assert saved["summary"]["resources_same_size"] == 5
    finally:
        try:
            if dialog.winfo_exists():
                dialog.destroy()
        except tk.TclError:
            pass


def test_app_opens_diff_dialog(tk_root, synthetic_game, monkeypatch, tmp_path):
    from th06nc_extractor.gui import DiffDialog, ExtractorApp

    root = tk_root
    app = ExtractorApp(root, config_path=tmp_path / "gui-diff.toml")
    app.game_var.set(str(synthetic_game.game_dir))
    created = []
    monkeypatch.setattr(DiffDialog, "show", lambda self: created.append(self))
    app._open_diff_dialog()
    assert len(created) == 1
    assert created[0].old_var.get() == str(synthetic_game.game_dir)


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
        assert isinstance(values, tuple)
        assert values[0] == "☑"
        assert values[2] == "1"  # matched by *.ecl
        assert values[3] == "5"  # total in package
        assert dialog.preview.size() == 1
        assert dialog.preview.get(0) == "[th06CM] ecl/ecl01.ecl"
        assert dialog._patterns() == ["*.ecl"]

        dialog._pattern_var.set("!*.dds")
        tk_root.update_idletasks()
        values = dialog.tree.item("th06CM", "values")
        assert isinstance(values, tuple)
        assert values[2] == "4"
        assert dialog.preview.size() == 4

        dialog._select_none()
        assert dialog._selected == set()
        values = dialog.tree.item("th06CM", "values")
        assert isinstance(values, tuple)
        assert values[0] == "☐"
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
        values = dialog.tree.item("th06CM", "values")
        assert isinstance(values, tuple)
        assert values[2] == "5"
        dialog._confirm()
        assert dialog.result == ([], [])
    finally:
        try:
            if dialog.winfo_exists():
                dialog.destroy()
        except tk.TclError:
            pass


def test_diff_dialog_shows_decoded_localization_json(
    tk_root, synthetic_game, tmp_path
):
    from helpers import RESOURCE_CONTENTS, build_pkgl, pack_msgpack

    from th06nc_extractor.diff import compare_games
    from th06nc_extractor.gui import DiffDialog

    new_game = tmp_path / "new" / "game"
    shutil.copytree(synthetic_game.game_dir, new_game)
    resources = dict(RESOURCE_CONTENTS)
    resources["localization.msgpack"] = pack_msgpack(
        {
            "greeting": {"ja": "こんにちは", "zh-CN": "您好"},
            "extra": {"ja": "追加", "zh-CN": "新增"},
        }
    )
    build_pkgl(new_game / "data" / "th06CM.dat", resources)
    report = compare_games(
        synthetic_game.game_dir,
        new_game,
        include_patterns=["localization.msgpack"],
    )
    dialog = DiffDialog(
        tk_root,
        initial_old=str(synthetic_game.game_dir),
        initial_new=str(new_game),
    )
    try:
        dialog._render_report(report)
        tk_root.update_idletasks()
        children = dialog.tree.get_children()
        assert len(children) == 1
        row_values = dialog.tree.item(children[0], "values")
        assert isinstance(row_values, tuple)
        assert "localization.msgpack" in row_values[1]
        text_diff = dialog.detail._text_diff
        assert text_diff is not None
        assert "规范 JSON" in dialog.detail.meta_var.get()
        old_text = text_diff.left_content.get("1.0", "end")
        new_text = text_diff.right_content.get("1.0", "end")
        assert "你好" in old_text and "您好" in new_text
        assert "新增" in new_text
        assert '"greeting"' in new_text and '"extra"' in new_text

        assert dialog._current_row is not None
        materialized = dialog._materialize_row(dialog._current_row, "new")
        assert materialized is not None
        assert materialized.suffix == ".json"
        assert "您好" in materialized.read_text(encoding="utf-8")

        from th06nc_extractor.diff_gui import FileDiffWindow

        dialog._open_current_in_window()
        tk_root.update_idletasks()
        windows = [
            child for child in dialog.winfo_children() if isinstance(child, FileDiffWindow)
        ]
        assert len(windows) == 1
        assert windows[0].detail._text_diff is not None
        assert "您好" in windows[0].detail._text_diff.right_content.get("1.0", "end")
        windows[0].destroy()
    finally:
        try:
            if dialog.winfo_exists():
                dialog.destroy()
        except tk.TclError:
            pass


def test_directory_diff_dialog_line_diff_and_image_preview(tk_root, tmp_path):
    from th06nc_extractor.diff_gui import DirectoryDiffDialog
    from th06nc_extractor.filediff import compare_directories

    left = tmp_path / "left"
    right = tmp_path / "right"
    (left / "loc").mkdir(parents=True)
    (right / "loc").mkdir(parents=True)
    (left / "pic").mkdir()
    (right / "pic").mkdir()
    (left / "loc" / "localization_ja_zh-CN.csv").write_text(
        "key,ja,zh-CN\nMD_00_DESC,説明,旧翻译\nKEEP,同じ,保持\n",
        encoding="utf-8-sig",
    )
    (right / "loc" / "localization_ja_zh-CN.csv").write_text(
        "key,ja,zh-CN\nMD_00_DESC,説明,新翻译\nKEEP,同じ,保持\nNEW_KEY,追加,新增\n",
        encoding="utf-8-sig",
    )
    Image.new("RGB", (8, 8), (255, 0, 0)).save(left / "pic" / "x.png")
    Image.new("RGB", (8, 8), (0, 255, 0)).save(right / "pic" / "x.png")
    (left / "same.txt").write_text("same\n", encoding="utf-8")
    (right / "same.txt").write_text("same\n", encoding="utf-8")
    (left / "docs").mkdir()
    (right / "docs").mkdir()
    (left / "docs" / "readme.txt").write_text("same docs\n", encoding="utf-8")
    (right / "docs" / "readme.txt").write_text("same docs\n", encoding="utf-8")
    (left / "bin.dat").write_bytes(b"\x00\x01\x02")
    (right / "bin.dat").write_bytes(b"\x00\x09\x02")

    report = compare_directories(left, right)
    dialog = DirectoryDiffDialog(tk_root, initial_old=str(left), initial_new=str(right))
    assert dialog.empty_card.grid_info() != {}
    assert dialog.result_card.grid_info() == {}
    assert all(dialog.wm_resizable())
    assert dialog.transient() == ""
    try:
        dialog._toggle_settings()
        assert dialog.form_card.grid_info() == {}
        dialog._toggle_settings()
        assert dialog.form_card.grid_info() != {}
        dialog._render_report(report)
        tk_root.update_idletasks()
        assert dialog.empty_card.grid_info() == {}
        assert dialog.result_card.grid_info() != {}
        # Result list is a real folder tree: directories first, then root files.
        top_iids = dialog.tree.get_children()
        assert [dialog.tree.item(iid, "text") for iid in top_iids] == [
            "loc",
            "pic",
            "bin.dat",
        ]
        assert dialog.tree.item("d:loc", "image")
        assert _tree_values(dialog.tree, "d:loc")[0] == "变化"
        assert _tree_values(dialog.tree, "d:pic")[0] == "变化"
        assert "d:docs" not in _walk_tree(dialog.tree)

        all_iids = _walk_tree(dialog.tree)
        file_iids = {
            str(dialog._rows_by_iid[iid]["path"]): iid
            for iid in all_iids
            if iid in dialog._rows_by_iid
        }
        assert set(file_iids) == {
            "bin.dat",
            "loc/localization_ja_zh-CN.csv",
            "pic/x.png",
        }
        assert _tree_values(dialog.tree, file_iids["bin.dat"])[0] == "变化"
        csv_iid = file_iids["loc/localization_ja_zh-CN.csv"]
        dialog._show_iid(csv_iid)
        text_diff = dialog.detail._text_diff
        assert text_diff is not None
        assert "旧翻译" in text_diff.left_content.get("1.0", "end")
        assert "新翻译" in text_diff.right_content.get("1.0", "end")
        assert "新增" in text_diff.right_content.get("1.0", "end")
        assert text_diff.change_starts
        # Only the changed character inside the replaced line is strongly marked.
        old_ranges = text_diff.left_content.tag_ranges("del-inline")
        assert len(old_ranges) == 2
        assert text_diff.left_content.get(str(old_ranges[0]), str(old_ranges[1])) == "旧"
        new_ranges = text_diff.right_content.tag_ranges("add-inline")
        assert len(new_ranges) == 2
        assert text_diff.right_content.get(str(new_ranges[0]), str(new_ranges[1])) == "新"
        assert dialog.detail.next_button.instate(["!disabled"])
        before = text_diff._change_index
        dialog.detail._next()
        assert text_diff._change_index == (before + 1) % len(text_diff.change_starts)

        # Selecting a folder shows a summary instead of keeping a stale diff.
        dialog.tree.selection_set("d:loc")
        dialog._on_select()
        assert dialog.detail._text_diff is None
        assert dialog.detail.title_var.get() == "loc/"
        message_text = dialog.detail._message_text
        assert "当前列表中可见文件 1 个" in message_text.get("1.0", "end")
        assert "localization_ja_zh-CN.csv" not in dialog.detail.title_var.get()
        assert dialog.detail.popout_button.instate(["disabled"])

        image_iid = file_iids["pic/x.png"]
        dialog._show_iid(image_iid)
        tk_root.update_idletasks()
        assert dialog.detail._text_diff is None
        assert len(dialog.detail._images) == 2
        assert dialog.detail.meta_var.get().startswith("变化")

        # Folders can be collapsed/expanded individually or all at once.
        assert bool(dialog.tree.item("d:loc", "open"))
        dialog._toggle_folder("d:loc")
        assert not bool(dialog.tree.item("d:loc", "open"))
        dialog._toggle_folder("d:loc")
        assert bool(dialog.tree.item("d:loc", "open"))
        dialog._collapse_all()
        assert not any(bool(dialog.tree.item(iid, "open")) for iid in dialog._folder_iids)
        dialog._expand_all()
        assert all(bool(dialog.tree.item(iid, "open")) for iid in dialog._folder_iids)

        dialog.show_same_var.set(True)
        dialog._on_toggle_same()
        assert len(dialog._rows_by_iid) == 5
        # Same-only folders stay collapsed by default when same files are shown.
        assert "d:docs" in _walk_tree(dialog.tree)
        assert not bool(dialog.tree.item("d:docs", "open"))
        assert bool(dialog.tree.item("d:loc", "open"))

        report_path = tmp_path / "dir-diff.json"
        dialog._write_report(report_path)
        saved = json.loads(report_path.read_text(encoding="utf-8"))
        assert saved["format"] == "th06nc-dir-diff-v1"
        assert saved["summary"]["files_changed"] == 3
    finally:
        try:
            if dialog.winfo_exists():
                dialog.destroy()
        except tk.TclError:
            pass


def test_directory_diff_dialog_opens_external_file(
    tk_root, tmp_path, monkeypatch
):
    from th06nc_extractor import diff_gui
    from th06nc_extractor.diff_gui import DirectoryDiffDialog

    left = tmp_path / "left"
    right = tmp_path / "right"
    left.mkdir()
    right.mkdir()
    Image.new("RGB", (4, 4), (255, 0, 0)).save(left / "a.png")
    Image.new("RGB", (4, 4), (0, 0, 255)).save(right / "a.png")
    opened: list[Path] = []
    monkeypatch.setattr(diff_gui, "_open_with_default_app", lambda path: opened.append(path))
    dialog = DirectoryDiffDialog(tk_root, initial_old=str(left), initial_new=str(right))
    try:
        from th06nc_extractor.filediff import compare_directories

        dialog._render_report(compare_directories(left, right))
        dialog._open_external(left / "a.png")
        assert opened == [left / "a.png"]
        # For DDS, a decoded temporary PNG is opened so ordinary image viewers work.
        dds = left / "dds.dds"
        from helpers import make_dds_bgra

        dds.write_bytes(make_dds_bgra())
        opened.clear()
        dialog._open_external(dds)
        assert len(opened) == 1
        assert opened[0].suffix.lower() == ".png"
        assert opened[0].is_file()
    finally:
        try:
            if dialog.winfo_exists():
                dialog.destroy()
        except tk.TclError:
            pass


def test_app_opens_directory_diff_dialog(tk_root, tmp_path, monkeypatch):
    from th06nc_extractor.gui import DirectoryDiffDialog, ExtractorApp

    app = ExtractorApp(tk_root, config_path=tmp_path / "gui-dir-diff.toml")
    app.output_var.set(str(tmp_path))
    created = []
    monkeypatch.setattr(DirectoryDiffDialog, "show", lambda self: created.append(self))
    app._open_dir_diff_dialog()
    assert len(created) == 1
    assert created[0].old_var.get() == str(tmp_path)



def test_directory_diff_popout_file_window(tk_root, tmp_path):
    from th06nc_extractor.diff_gui import DirectoryDiffDialog, FileDiffWindow
    from th06nc_extractor.filediff import compare_directories

    left = tmp_path / "left"
    right = tmp_path / "right"
    left.mkdir()
    right.mkdir()
    (left / "x.json").write_text('{"a": 1}\n', encoding="utf-8")
    (right / "x.json").write_text('{"a": 2}\n', encoding="utf-8")
    dialog = DirectoryDiffDialog(tk_root, initial_old=str(left), initial_new=str(right))
    try:
        dialog._render_report(compare_directories(left, right))
        assert not dialog.detail.popout_button.instate(["disabled"])
        dialog._open_current_in_window()
        tk_root.update_idletasks()
        windows = [
            child for child in dialog.winfo_children() if isinstance(child, FileDiffWindow)
        ]
        assert len(windows) == 1
        window = windows[0]
        assert window.title().startswith("文件对比 - x.json")
        assert all(window.wm_resizable())
        assert window.transient() == ""
        text_diff = window.detail._text_diff
        assert text_diff is not None
        assert '"a": 1' in text_diff.left_content.get("1.0", "end")
        assert '"a": 2' in text_diff.right_content.get("1.0", "end")
        window.destroy()
    finally:
        try:
            if dialog.winfo_exists():
                dialog.destroy()
        except tk.TclError:
            pass


def test_detail_panel_large_text_diff_renders(tk_root):
    from th06nc_extractor.diff_gui import DiffDetailPanel

    panel = DiffDetailPanel(
        tk_root, font_family="Arial", mono_family="Courier"
    )
    panel.pack(fill="both", expand=True)
    try:
        old_lines = [
            f"line {index:05d} some reasonably long text for diffing" for index in range(6000)
        ]
        new_lines = list(old_lines)
        new_lines[3000] = "line 03000 changed"
        old_text, new_text = "\n".join(old_lines), "\n".join(new_lines)
        assert len(old_text) + len(new_text) > 300_000

        widget = panel.show_text_diff("large.txt", old_text, new_text)
        assert panel._text_diff is widget
        assert len(widget.rows) == 6000
        assert widget.change_starts
        changed = [row for row in widget.rows if row.tag != "equal"]
        assert len(changed) == 1
        assert changed[0].new_text == "line 03000 changed"
    finally:
        try:
            if panel.winfo_exists():
                panel.destroy()
        except tk.TclError:
            pass


def test_detail_panel_text_diff_after_image_pair_fills_body(tk_root):
    from PIL import Image

    from th06nc_extractor.diff_gui import DiffDetailPanel

    tk_root.geometry("1400x900")
    panel = DiffDetailPanel(tk_root, font_family="Arial", mono_family="Courier")
    panel.pack(fill="both", expand=True)
    try:
        panel.show_image_pair(
            "a.png", Image.new("RGB", (8, 8), "red"), Image.new("RGB", (8, 8), "blue")
        )
        assert panel.body.grid_columnconfigure(1)["weight"] == 1
        panel.show_text_diff("a.json", '{"a": 1}', '{"a": 2}')
        tk_root.update_idletasks()
        assert panel.body.grid_columnconfigure(1)["weight"] == 0
        assert panel._text_diff is not None
        assert panel._text_diff.winfo_width() >= panel.body.winfo_width() - 32
    finally:
        try:
            if panel.winfo_exists():
                panel.destroy()
        except tk.TclError:
            pass
