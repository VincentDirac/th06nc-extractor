"""Tkinter desktop interface for th06nc-extractor."""

from __future__ import annotations

import argparse
import base64
import contextlib
import copy
import hashlib
import io
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
import traceback
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter import font as tkfont
from typing import Any, ClassVar

from PIL import Image, ImageDraw

from . import __version__
from .config import AppConfig, default_config_path, load_config, save_config
from .diff import compare_games, load_package_resource
from .diff_gui import (
    IMAGE_SUFFIXES,
    STATUS_LABELS,
    DiffDetailPanel,
    DirectoryDiffDialog,
    EmptyState,
    FileDiffWindow,
    _looks_like_image,
    _open_folder,
    _open_with_default_app,
)
from .discovery import (
    EDITION_CLASSIC,
    discover_game,
    edition_label,
    normalize_game_dir,
)
from .errors import ConfigError, Th06Error
from .filediff import (
    TEXT_PREVIEW_LIMIT,
    decode_resource_text,
    first_difference_offset,
    format_byte_size,
    localization_map,
)
from .msgpack_codec import decode_bytes as decode_msgpack_bytes
from .pipeline import ProgressEvent, resolve_output_dir, run_pipeline
from .pkgl import read_package, safe_name
from .resources import resource_selected
from .textures import decode_image_bytes
from .worker import pause_cyclic_gc, resume_cyclic_gc

BG = "#f1f5f9"
CARD = "#ffffff"
BORDER = "#dbe3ee"
TEXT = "#0f172a"
MUTED = "#64748b"
ACCENT = "#2563eb"
ACCENT_HOVER = "#1d4ed8"
HEADER = "#0f172a"
SUCCESS = "#15803d"
WARNING = "#b45309"
DANGER = "#b91c1c"

LAYOUT_LABELS = {
    "category": "按类型整理（推荐）",
    "package": "按资源包整理",
}
LAYOUT_BY_LABEL = {label: key for key, label in LAYOUT_LABELS.items()}
TEXTURE_WORKER_LABELS = {
    0: "自动（最多 3 线程）",
    1: "1（关闭多线程）",
    2: "2",
    3: "3",
    4: "4",
    6: "6",
    8: "8",
}
TEXTURE_WORKERS_BY_LABEL = {
    label: value for value, label in TEXTURE_WORKER_LABELS.items()
}


def _texture_workers_value(label: str) -> int:
    text = label.strip()
    if text in TEXTURE_WORKERS_BY_LABEL:
        return TEXTURE_WORKERS_BY_LABEL[text]
    try:
        return int(text)
    except ValueError:
        return 0


def _pick_font_family(root: tk.Misc) -> str:
    available = set(tkfont.families(root))
    if sys.platform == "win32":
        candidates = ("Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI")
    elif sys.platform == "darwin":
        candidates = ("PingFang SC", "Hiragino Sans GB", "Helvetica Neue")
    else:
        candidates = ("Noto Sans CJK SC", "WenQuanYi Micro Hei", "DejaVu Sans")
    for candidate in candidates:
        if candidate in available:
            return candidate
    return tkfont.nametofont("TkDefaultFont").actual("family")


def _pick_mono_family(root: tk.Misc) -> str:
    available = set(tkfont.families(root))
    for candidate in ("Cascadia Mono", "Consolas", "JetBrains Mono", "DejaVu Sans Mono"):
        if candidate in available:
            return candidate
    return tkfont.nametofont("TkFixedFont").actual("family")


def _open_in_file_manager(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


class ResourceSelectionDialog(tk.Toplevel):
    """Modal dialog for package/resource level on-demand extraction."""

    QUICK_FILTERS: ClassVar[list[tuple[str, str]]] = [
        ("ECL 脚本", "*.ecl"),
        ("贴图", "*.dds"),
        ("动画", "*.anm"),
        ("本地化", "*.json,*.msgpack,*.txt"),
        ("音频", "*.wav,*.opus"),
        ("脚本", "*.std,*.end"),
    ]

    def __init__(
        self,
        parent: tk.Misc,
        *,
        game_dir: str,
        executable: str,
        data_dir: str,
        selected_packages: list[str],
        initial_patterns: list[str],
    ) -> None:
        super().__init__(parent)
        self.title("按需选择提取内容")
        self.configure(bg=BG)
        self.geometry("860x720")
        self.minsize(760, 620)
        if isinstance(parent, (tk.Tk, tk.Toplevel)):
            self.transient(parent)
        self.result: tuple[list[str], list[str]] | None = None
        self._package_order: list[str] = []
        self._resources: dict[str, list[str]] = {}
        self._selected: set[str] = set()
        self._load_errors: list[str] = []

        files = discover_game(
            game_dir,
            executable=executable,
            data_subdir=data_dir,
            package_filter=(),
        )
        self._load_packages(files.packages, selected_packages)
        self._pattern_var = tk.StringVar(value=", ".join(initial_patterns))
        self._preview_var = tk.StringVar()
        self._build()
        self._pattern_var.trace_add("write", lambda *_: self._refresh())
        self._refresh()
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.bind("<Escape>", lambda _event: self._cancel())

    def _load_packages(self, packages: list[Path], selected_packages: list[str]) -> None:
        for dat in packages:
            try:
                _raw, _seed, _index_size, records = read_package(dat)
                names = [str(record["name"]) for record in records]
            except Exception as error:  # noqa: BLE001 - shown in the dialog log
                names = []
                self._load_errors.append(f"{dat.name}: {error}")
            self._package_order.append(dat.stem)
            self._resources[dat.stem] = names
        if selected_packages:
            wanted = {name.casefold() for name in selected_packages}
            self._selected = {
                package
                for package in self._package_order
                if package.casefold() in wanted
            }
        else:
            self._selected = set(self._package_order)

    def _build(self) -> None:
        outer = ttk.Frame(self, style="Root.TFrame", padding=16)
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(4, weight=1)

        heading = ttk.Frame(outer, style="Root.TFrame")
        heading.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        heading.columnconfigure(0, weight=1)
        tk.Label(
            heading,
            text="按需选择要拆包的资源",
            bg=BG,
            fg=TEXT,
            font=(self._font_family(), 14, "bold"),
        ).grid(row=0, column=0, sticky="w")
        hint = "点击资源包切换勾选；不填筛选规则则提取所选包内的全部资源。支持通配符和 !排除，例如：*.ecl、ecldata1.ecl、!*.dds"
        if self._load_errors:
            hint += "　读取失败：" + "；".join(self._load_errors)
        tk.Label(
            heading,
            text=hint,
            bg=BG,
            fg=DANGER if self._load_errors else MUTED,
            font=(self._font_family(), 9),
            justify="left",
            wraplength=810,
        ).grid(row=1, column=0, sticky="w", pady=(4, 0))

        tree_frame = ttk.Frame(outer, style="Card.TFrame", padding=8)
        tree_frame.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        tree_frame.columnconfigure(0, weight=1)
        columns = ("pick", "package", "matched", "total")
        self.tree = ttk.Treeview(
            tree_frame,
            columns=columns,
            show="headings",
            height=min(8, max(3, len(self._package_order))),
            selectmode="browse",
        )
        self.tree.heading("pick", text="选择")
        self.tree.heading("package", text="资源包")
        self.tree.heading("matched", text="筛选匹配")
        self.tree.heading("total", text="包内资源")
        self.tree.column("pick", width=56, anchor="center", stretch=False)
        self.tree.column("package", width=220, anchor="w")
        self.tree.column("matched", width=100, anchor="center", stretch=False)
        self.tree.column("total", width=100, anchor="center", stretch=False)
        self.tree.grid(row=0, column=0, sticky="ew")
        self.tree.bind("<Button-1>", self._on_tree_click)
        for package in self._package_order:
            self.tree.insert("", "end", iid=package, values=("", package, "", ""))
        buttons = ttk.Frame(tree_frame, style="Card.TFrame")
        buttons.grid(row=1, column=0, sticky="w", pady=(6, 0))
        ttk.Button(
            buttons, text="全选", style="Chip.TButton", command=self._select_all
        ).pack(side="left")
        ttk.Button(
            buttons, text="全不选", style="Chip.TButton", command=self._select_none
        ).pack(side="left", padx=(6, 0))

        filter_frame = ttk.Frame(outer, style="Root.TFrame")
        filter_frame.grid(row=2, column=0, sticky="ew", pady=(2, 4))
        filter_frame.columnconfigure(1, weight=1)
        tk.Label(
            filter_frame,
            text="资源筛选",
            bg=BG,
            fg=TEXT,
            font=(self._font_family(), 10),
        ).grid(row=0, column=0, sticky="w", padx=(0, 10))
        ttk.Entry(filter_frame, textvariable=self._pattern_var).grid(
            row=0, column=1, sticky="ew"
        )
        ttk.Button(
            filter_frame,
            text="清空",
            style="Chip.TButton",
            command=lambda: self._pattern_var.set(""),
        ).grid(row=0, column=2, padx=(8, 0))
        quick = ttk.Frame(outer, style="Root.TFrame")
        quick.grid(row=3, column=0, sticky="w", pady=(0, 6))
        tk.Label(
            quick,
            text="快捷筛选：",
            bg=BG,
            fg=MUTED,
            font=(self._font_family(), 9),
        ).pack(side="left")
        for label, pattern in self.QUICK_FILTERS:
            ttk.Button(
                quick,
                text=label,
                style="Chip.TButton",
                command=lambda value=pattern: self._pattern_var.set(value),
            ).pack(side="left", padx=(0, 5))

        preview_card = ttk.Frame(outer, style="Card.TFrame", padding=8)
        preview_card.grid(row=4, column=0, sticky="nsew")
        preview_card.columnconfigure(0, weight=1)
        preview_card.rowconfigure(1, weight=1)
        ttk.Label(preview_card, textvariable=self._preview_var, style="Hint.TLabel").grid(
            row=0, column=0, sticky="w", pady=(0, 4)
        )
        list_frame = tk.Frame(preview_card, bg=CARD)
        list_frame.grid(row=1, column=0, sticky="nsew")
        list_frame.columnconfigure(0, weight=1)
        list_frame.rowconfigure(0, weight=1)
        self.preview = tk.Listbox(
            list_frame,
            height=8,
            bg="#f8fafc",
            fg=TEXT,
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER,
            font=(self._mono_family(), 9),
            activestyle="none",
        )
        self.preview.grid(row=0, column=0, sticky="nsew")
        preview_scroll = ttk.Scrollbar(
            list_frame, orient="vertical", command=self.preview.yview
        )
        preview_scroll.grid(row=0, column=1, sticky="ns")
        self.preview.configure(yscrollcommand=preview_scroll.set)

        footer = ttk.Frame(outer, style="Root.TFrame")
        footer.grid(row=5, column=0, sticky="ew", pady=(10, 0))
        footer.columnconfigure(0, weight=1)
        tk.Label(
            footer,
            text="确定后会把这些选择保存到本次配置",
            bg=BG,
            fg=MUTED,
            font=(self._font_family(), 9),
        ).grid(row=0, column=0, sticky="w")
        ttk.Button(
            footer, text="取消", style="Secondary.TButton", command=self._cancel
        ).grid(row=0, column=1, padx=(8, 0))
        self.confirm_button = ttk.Button(
            footer, text="确定选择", style="Accent.TButton", command=self._confirm
        )
        self.confirm_button.grid(row=0, column=2, padx=(8, 0))

    def _font_family(self) -> str:
        return tkfont.nametofont("TkDefaultFont").actual("family")

    def _mono_family(self) -> str:
        return tkfont.nametofont("TkFixedFont").actual("family")

    def _patterns(self) -> list[str]:
        import re

        return [
            item.strip()
            for item in re.split(r"[,;]", self._pattern_var.get())
            if item.strip()
        ]

    def _on_tree_click(self, event: tk.Event) -> str:
        package = self.tree.identify_row(event.y)
        if package:
            if package in self._selected:
                self._selected.remove(package)
            else:
                self._selected.add(package)
            self._refresh()
        return "break"

    def _select_all(self) -> None:
        self._selected = set(self._package_order)
        self._refresh()

    def _select_none(self) -> None:
        self._selected = set()
        self._refresh()

    def _refresh(self) -> None:
        patterns = self._patterns()
        selected_matches = 0
        for package in self._package_order:
            names = self._resources[package]
            matched = sum(1 for name in names if resource_selected(name, patterns))
            if package in self._selected:
                selected_matches += matched
            self.tree.item(
                package,
                values=(
                    "☑" if package in self._selected else "☐",
                    package,
                    str(matched),
                    str(len(names)),
                ),
            )
        self._preview_var.set(
            f"已勾选 {len(self._selected)} / {len(self._package_order)} 个资源包，"
            f"当前将提取 {selected_matches} 个资源（预览最多显示前 300 项）"
        )
        self.preview.delete(0, "end")
        shown = 0
        limit = 300
        for package in self._package_order:
            if package not in self._selected:
                continue
            for name in self._resources[package]:
                if not resource_selected(name, patterns):
                    continue
                if shown >= limit:
                    break
                self.preview.insert("end", f"[{package}] {name}")
                shown += 1
            if shown >= limit:
                break

    def _confirm(self) -> None:
        if not self._package_order:
            messagebox.showwarning(
                "没有资源包", "当前游戏目录中没有可读取的 PKGL 资源包。", parent=self
            )
            return
        if not self._selected:
            messagebox.showwarning(
                "未选择资源包", "请至少勾选一个资源包。", parent=self
            )
            return
        packages = (
            []
            if self._selected == set(self._package_order)
            else [p for p in self._package_order if p in self._selected]
        )
        self.result = (packages, self._patterns())
        self.destroy()

    def _cancel(self) -> None:
        self.result = None
        self.destroy()

    def show(self) -> tuple[list[str], list[str]] | None:
        self.update_idletasks()
        try:
            parent = self.master
            x = parent.winfo_rootx() + max(0, (parent.winfo_width() - 860) // 2)
            y = parent.winfo_rooty() + max(0, (parent.winfo_height() - 720) // 2)
            self.geometry(f"+{x}+{y}")
        except tk.TclError:
            pass
        self.grab_set()
        self.focus_set()
        self.wait_window(self)
        return self.result


class DiffDialog(tk.Toplevel):
    """Non-modal dialog for disk-light comparison of two game versions."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        initial_old: str = "",
        initial_new: str = "",
    ) -> None:
        super().__init__(parent)
        self.title("版本对比（不落盘）")
        self.configure(bg=BG)
        screen_width = self.winfo_screenwidth()
        screen_height = self.winfo_screenheight()
        width = min(1320, max(960, screen_width - 60))
        height = min(900, max(620, screen_height - 80))
        self.geometry(f"{width}x{height}")
        self.minsize(min(900, width), min(600, height))
        self.resizable(True, True)
        self._queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._running = False
        self._report: dict[str, Any] | None = None
        self._extracted_dir: Path | None = None
        self._all_rows: list[dict[str, Any]] = []
        self._rows_by_iid: dict[str, dict[str, Any]] = {}
        self._shown_iid: str | None = None
        self._select_after: str | None = None
        self._gc_paused = False
        self._current_row: dict[str, Any] | None = None
        self._blob_cache: dict[tuple[str, str, str, str], bytes | None] = {}

        self.old_var = tk.StringVar(value=initial_old)
        self.new_var = tk.StringVar(value=initial_new)
        self.include_var = tk.StringVar()
        self.packages_var = tk.StringVar()
        self.extract_dir_var = tk.StringVar()
        if initial_old and Path(initial_old).exists():
            try:
                suggested = Path(initial_old).resolve().with_name(
                    Path(initial_old).resolve().name + "-changed"
                )
                self.extract_dir_var.set(str(suggested))
            except OSError:
                pass
        self.metadata_only_var = tk.BooleanVar(value=False)
        self.show_same_var = tk.BooleanVar(value=False)
        self.extract_var = tk.BooleanVar(value=False)
        self.png_var = tk.BooleanVar(value=False)
        if initial_old and initial_new:
            initial_status = "已填入版本目录，设置筛选条件后点击“开始对比”"
        elif initial_old:
            initial_status = "请选择新版本游戏目录"
        else:
            initial_status = "请选择旧版本和新版本游戏目录"
        self.status_var = tk.StringVar(value=initial_status)

        self._build()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _font_family(self) -> str:
        return tkfont.nametofont("TkDefaultFont").actual("family")

    def _mono_family(self) -> str:
        return tkfont.nametofont("TkFixedFont").actual("family")

    def _build(self) -> None:
        outer = ttk.Frame(self, style="Root.TFrame", padding=(14, 8, 14, 10))
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(3, weight=1)

        heading = ttk.Frame(outer, style="Root.TFrame")
        heading.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        heading.columnconfigure(1, weight=1)
        tk.Label(
            heading,
            text="版本对比",
            bg=BG,
            fg=TEXT,
            font=(self._font_family(), 13, "bold"),
        ).grid(row=0, column=0, sticky="w")
        tk.Label(
            heading,
            text="逐资源比较内容哈希与并排逐行差异；本地化 .msgpack 自动解码为 JSON，ECL 反汇编。",
            bg=BG,
            fg=MUTED,
            font=(self._font_family(), 9),
            justify="left",
            anchor="w",
        ).grid(row=0, column=1, sticky="w", padx=(12, 8))
        self.collapse_button = ttk.Button(
            heading,
            text="收起设置",
            style="Tool.TButton",
            command=self._toggle_settings,
        )
        self.collapse_button.grid(row=0, column=2, sticky="e")
        self._settings_collapsed = False

        self.form_card = ttk.Frame(outer, style="Card.TFrame", padding=(12, 6))
        self.form_card.grid(row=1, column=0, sticky="ew")
        form = self.form_card
        form.columnconfigure(1, weight=1)
        form.columnconfigure(4, weight=1)
        self._form_entries = []

        def add_dir_pair(
            row: int,
            left_label: str,
            left_var: tk.StringVar,
            left_browse,
            right_label: str,
            right_var: tk.StringVar,
            right_browse,
        ) -> None:
            for offset, (label, var, browse) in enumerate(
                ((left_label, left_var, left_browse), (right_label, right_var, right_browse))
            ):
                base = offset * 3
                ttk.Label(form, text=label, style="Card.TLabel").grid(
                    row=row,
                    column=base,
                    sticky="w",
                    padx=(0 if offset == 0 else 18, 8),
                    pady=2,
                )
                entry = ttk.Entry(form, textvariable=var)
                entry.grid(
                    row=row,
                    column=base + 1,
                    sticky="ew",
                    pady=2,
                )
                button = ttk.Button(
                    form, text="浏览…", style="Secondary.TButton", command=browse
                )
                button.grid(
                    row=row,
                    column=base + 2,
                    sticky="e",
                    padx=(6, 0),
                    pady=2,
                )
                self._form_entries.extend([(entry, "entry"), (button, "button")])

        add_dir_pair(
            0,
            "旧版本目录",
            self.old_var,
            self._browse_old,
            "新版本目录",
            self.new_var,
            self._browse_new,
        )

        ttk.Label(form, text="资源筛选", style="Card.TLabel").grid(
            row=1, column=0, sticky="w", padx=(0, 8), pady=2
        )
        include_entry = ttk.Entry(form, textvariable=self.include_var)
        include_entry.grid(row=1, column=1, columnspan=2, sticky="ew", pady=2)
        self._form_entries.append((include_entry, "entry"))
        ttk.Label(form, text="资源包", style="Card.TLabel").grid(
            row=1, column=3, sticky="w", padx=(18, 8), pady=2
        )
        packages_entry = ttk.Entry(form, textvariable=self.packages_var)
        packages_entry.grid(row=1, column=4, columnspan=2, sticky="ew", pady=2)
        self._form_entries.append((packages_entry, "entry"))

        ttk.Label(
            form,
            text="留空表示全部；支持 *.dds、localization.msgpack、!*.anm 等通配符，例如 frame_tutorial*.dds,replay00_ko.dds",
            style="Hint.TLabel",
            wraplength=1100,
            justify="left",
        ).grid(row=2, column=0, columnspan=6, sticky="w", pady=(1, 2))

        checks = ttk.Frame(form, style="Card.TFrame")
        checks.grid(row=3, column=0, columnspan=6, sticky="w")
        self.meta_check = ttk.Checkbutton(
            checks,
            text="仅元数据（只比名称与大小，最快）",
            variable=self.metadata_only_var,
            style="Card.TCheckbutton",
        )
        self.meta_check.pack(side="left")
        self.extract_check = ttk.Checkbutton(
            checks,
            text="提取新版本中新增 / 变化的文件",
            variable=self.extract_var,
            style="Card.TCheckbutton",
            command=self._toggle_extract,
        )
        self.extract_check.pack(side="left", padx=(16, 0))
        self.png_check = ttk.Checkbutton(
            checks,
            text="提取 DDS 时同时转 PNG",
            variable=self.png_var,
            style="Card.TCheckbutton",
        )
        self.png_check.pack(side="left", padx=(16, 0))

        self.extract_label = ttk.Label(form, text="提取到", style="Card.TLabel")
        self.extract_label.grid(row=4, column=0, sticky="w", padx=(0, 8), pady=(4, 0))
        self.extract_entry = ttk.Entry(form, textvariable=self.extract_dir_var)
        self.extract_entry.grid(
            row=4, column=1, columnspan=4, sticky="ew", pady=(4, 0)
        )
        self.extract_browse = ttk.Button(
            form,
            text="浏览…",
            style="Secondary.TButton",
            command=self._browse_extract,
        )
        self.extract_browse.grid(row=4, column=5, sticky="e", padx=(6, 0), pady=(4, 0))
        self._extract_row_widgets = [
            self.extract_label,
            self.extract_entry,
            self.extract_browse,
        ]
        self._form_entries.extend(
            [(self.extract_entry, "entry"), (self.extract_browse, "button")]
        )
        self._toggle_extract()

        actions = ttk.Frame(outer, style="Root.TFrame")
        actions.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        actions.columnconfigure(0, weight=1)
        tk.Label(
            actions,
            textvariable=self.status_var,
            bg=BG,
            fg=MUTED,
            font=(self._font_family(), 9),
            wraplength=640,
            justify="left",
        ).grid(row=0, column=0, sticky="w")
        self.open_button = ttk.Button(
            actions,
            text="打开提取目录",
            style="Secondary.TButton",
            command=self._open_extract,
        )
        self.open_button.grid(row=0, column=1, padx=(8, 0))
        self.open_button.state(["disabled"])
        self.save_button = ttk.Button(
            actions,
            text="保存报告…",
            style="Secondary.TButton",
            command=self._save_report,
        )
        self.save_button.grid(row=0, column=2, padx=(8, 0))
        self.save_button.state(["disabled"])
        self.start_button = ttk.Button(
            actions,
            text="开始对比",
            style="Accent.TButton",
            command=self._start_compare,
        )
        self.start_button.grid(row=0, column=3, padx=(8, 0))

        self.result_host = tk.Frame(outer, bg=BG)
        self.result_host.grid(row=3, column=0, sticky="nsew", pady=(6, 0))
        self.result_host.grid_columnconfigure(0, weight=1)
        self.result_host.grid_rowconfigure(0, weight=1)

        self.empty_card = ttk.Frame(
            self.result_host, style="Card.TFrame", padding=(12, 12)
        )
        self.empty_card.grid(row=0, column=0, sticky="nsew")
        self.empty_state = EmptyState(self.empty_card, font_family=self._font_family())
        self.empty_state.pack(fill="both", expand=True)

        result_card = ttk.Frame(self.result_host, style="Card.TFrame", padding=8)
        result_card.grid(row=0, column=0, sticky="nsew")
        result_card.grid_remove()
        self.result_card = result_card
        result_card.columnconfigure(0, weight=1)
        result_card.rowconfigure(1, weight=1)

        summary_bar = tk.Frame(result_card, bg=CARD)
        summary_bar.grid(row=0, column=0, sticky="ew", pady=(0, 5))
        summary_bar.columnconfigure(0, weight=1)
        self.summary_var = tk.StringVar(value="尚未对比")
        tk.Label(
            summary_bar,
            textvariable=self.summary_var,
            bg=CARD,
            fg=TEXT,
            font=(self._font_family(), 9, "bold"),
            anchor="w",
            justify="left",
        ).grid(row=0, column=0, sticky="w")
        self.show_same_check = ttk.Checkbutton(
            summary_bar,
            text="显示未变化资源",
            variable=self.show_same_var,
            style="Card.TCheckbutton",
            command=self._on_toggle_same,
        )
        self.show_same_check.grid(row=0, column=1, sticky="e")

        paned = tk.PanedWindow(
            result_card,
            orient="horizontal",
            bg=BORDER,
            bd=0,
            sashwidth=5,
            sashrelief="flat",
            showhandle=False,
        )
        paned.grid(row=1, column=0, sticky="nsew")

        list_frame = tk.Frame(paned, bg=CARD)
        list_frame.grid_columnconfigure(0, weight=1)
        list_frame.grid_rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(
            list_frame,
            columns=("status", "path", "old", "new"),
            show="headings",
            selectmode="browse",
        )
        self.tree.heading("status", text="状态")
        self.tree.heading("path", text="资源")
        self.tree.heading("old", text="旧大小")
        self.tree.heading("new", text="新大小")
        self.tree.column("status", width=64, minwidth=56, stretch=False, anchor="center")
        self.tree.column("path", width=270, minwidth=150, stretch=True)
        self.tree.column("old", width=74, minwidth=56, stretch=False, anchor="e")
        self.tree.column("new", width=74, minwidth=56, stretch=False, anchor="e")
        self.tree.grid(row=0, column=0, sticky="nsew")
        tree_y = ttk.Scrollbar(list_frame, orient="vertical", command=self.tree.yview)
        tree_y.grid(row=0, column=1, sticky="ns", padx=(2, 0))
        tree_x = ttk.Scrollbar(list_frame, orient="horizontal", command=self.tree.xview)
        tree_x.grid(row=1, column=0, sticky="ew", pady=(2, 0))
        self.tree.configure(yscrollcommand=tree_y.set, xscrollcommand=tree_x.set)
        self.tree.tag_configure("added", foreground=SUCCESS)
        self.tree.tag_configure("removed", foreground=DANGER)
        self.tree.tag_configure("changed", foreground=WARNING)
        self.tree.tag_configure("error", foreground=DANGER)
        self.tree.tag_configure("same", foreground=MUTED)
        self.tree.tag_configure("same_size", foreground=MUTED)
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self.tree.bind("<Double-1>", self._on_tree_double_click)

        self.detail = DiffDetailPanel(
            paned,
            font_family=self._font_family(),
            mono_family=self._mono_family(),
        )
        self.detail.set_popout(self._open_current_in_window)
        paned.add(list_frame, minsize=280, stretch="never", width=320)
        paned.add(self.detail, minsize=500, stretch="always")
        self._set_empty(
            "还没有对比内容",
            "选择旧版本和新版本目录后点击“开始对比”。\n\n"
            "默认在内存中比较解包后的内容哈希，不会把整个游戏解包到磁盘；\n"
            "结果里的 localization.msgpack 会自动解码为规范 JSON 后逐行对比，\n"
            "ECL 会反汇编后逐行对比，贴图可预览并用系统默认应用打开。",
        )

    def _toggle_settings(self) -> None:
        self._settings_collapsed = not self._settings_collapsed
        if self._settings_collapsed:
            self.form_card.grid_remove()
            self.collapse_button.configure(text="展开设置")
        else:
            self.form_card.grid()
            self.collapse_button.configure(text="收起设置")

    def _set_empty(self, title: str, body: str) -> None:
        self.empty_state.set_state(title, body)
        self.result_card.grid_remove()
        self.empty_card.grid()

    def _browse_old(self) -> None:
        self._browse_dir(self.old_var, "选择旧版本游戏目录")

    def _browse_new(self) -> None:
        self._browse_dir(self.new_var, "选择新版本游戏目录")

    def _browse_extract(self) -> None:
        selected = filedialog.askdirectory(
            parent=self, title="选择提取目录", initialdir=self._initial_dir(self.extract_dir_var)
        )
        if selected:
            self.extract_dir_var.set(selected)

    def _initial_dir(self, var: tk.StringVar) -> str:
        raw = var.get().strip()
        if raw:
            candidate = Path(raw).expanduser()
            if candidate.is_dir():
                return str(candidate)
            if candidate.parent.is_dir():
                return str(candidate.parent)
        return str(Path.home())

    def _browse_dir(self, var: tk.StringVar, title: str) -> None:
        selected = filedialog.askdirectory(
            parent=self, title=title, initialdir=self._initial_dir(var)
        )
        if selected:
            var.set(selected)
            if var is self.new_var and self._running is False:
                current = self.extract_dir_var.get().strip()
                if not current or current == self._suggest_extract(self.old_var.get()):
                    self.extract_dir_var.set(self._suggest_extract(selected))

    def _suggest_extract(self, game_dir: str) -> str:
        raw = game_dir.strip()
        if not raw:
            return ""
        try:
            path = Path(raw).expanduser().resolve()
            return str(path.with_name(path.name + "-changed"))
        except OSError:
            return ""

    def _toggle_extract(self) -> None:
        enabled = bool(self.extract_var.get())
        for widget in self._extract_row_widgets:
            if enabled:
                widget.grid()
            else:
                widget.grid_remove()
        state = ["!disabled"] if enabled else ["disabled"]
        self.extract_entry.state(state)
        self.extract_browse.state(state)
        self.png_check.state(state)

    def _set_busy(self, busy: bool) -> None:
        self._running = busy
        for widget, kind in self._form_entries:
            if busy:
                widget.state(["disabled"])
            elif kind == "entry":
                widget.state(["!disabled"])
            else:
                widget.state(["!disabled"])
        for widget in (self.meta_check, self.extract_check):
            if busy:
                widget.state(["disabled"])
            else:
                widget.state(["!disabled"])
        if busy:
            self.png_check.state(["disabled"])
            self.start_button.state(["disabled"])
        else:
            self.start_button.state(["!disabled"])
            self._toggle_extract()

    def _reset_results(self) -> None:
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        self._rows_by_iid = {}
        self._all_rows = []
        self._shown_iid = None
        self._current_row = None
        self._blob_cache = {}
        self._set_empty(
            "正在对比…",
            "正在读取并比较两个版本，请稍候。\n进度会显示在窗口上方状态栏中。",
        )

    def _on_toggle_same(self) -> None:
        if self._report is None:
            return
        self._populate_tree(select_first=True)

    def _on_tree_select(self, _event: tk.Event | None = None) -> None:
        selection = self.tree.selection()
        if not selection:
            return
        iid = selection[0]
        if iid == self._shown_iid:
            return
        # Debounce rapid selection changes so only the final resource is loaded.
        if self._select_after is not None:
            try:
                self.after_cancel(self._select_after)
            except tk.TclError:
                pass
        self._select_after = self.after(
            80, lambda chosen=iid: self._show_selected(chosen)
        )

    def _show_selected(self, iid: str) -> None:
        self._select_after = None
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        if iid in self._rows_by_iid:
            self._show_iid(iid)

    @staticmethod
    def _collect_rows(report: dict[str, Any]) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for package in report.get("packages", []):
            package_name = str(package.get("package", ""))
            old_file = package.get("old_file")
            new_file = package.get("new_file")
            for resource in package.get("resources", []):
                name = str(resource.get("name", ""))
                rows.append(
                    {
                        "key": f"resource:{package_name}:{name}",
                        "kind": "resource",
                        "status": str(resource.get("status", "error")),
                        "path": f"{package_name}/{name}",
                        "name": name,
                        "package": package_name,
                        "old_file": old_file,
                        "new_file": new_file,
                        "old_size": resource.get("old_size"),
                        "new_size": resource.get("new_size"),
                        "old_sha256": resource.get("old_sha256"),
                        "new_sha256": resource.get("new_sha256"),
                        "error": resource.get("error"),
                    }
                )
        for loose in report.get("loose_files", []):
            path = str(loose.get("path", ""))
            rows.append(
                {
                    "key": f"loose:{path}",
                    "kind": "loose",
                    "status": str(loose.get("status", "error")),
                    "path": f"data/{path}",
                    "name": path,
                    "old_size": loose.get("old_size"),
                    "new_size": loose.get("new_size"),
                    "old_sha256": loose.get("old_sha256"),
                    "new_sha256": loose.get("new_sha256"),
                }
            )
        executable = report.get("executable") or {}
        if executable.get("status"):
            old_path = executable.get("old_path")
            new_path = executable.get("new_path")
            display = Path(old_path or new_path or "th06nc.exe").name
            rows.append(
                {
                    "key": "executable",
                    "kind": "exe",
                    "status": str(executable.get("status", "error")),
                    "path": display,
                    "name": display,
                    "old_path": old_path,
                    "new_path": new_path,
                    "old_size": executable.get("old_size"),
                    "new_size": executable.get("new_size"),
                    "old_sha256": executable.get("old_sha256"),
                    "new_sha256": executable.get("new_sha256"),
                }
            )
        return rows

    def _visible_rows(self) -> list[dict[str, Any]]:
        if self.show_same_var.get():
            return list(self._all_rows)
        return [
            row
            for row in self._all_rows
            if row.get("status") not in {"same", "same_size"}
        ]

    def _populate_tree(self, *, select_first: bool = False) -> None:
        previous_key = self._current_row.get("key") if self._current_row else None
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        self._rows_by_iid = {}
        self._shown_iid = None
        self._current_row = None
        visible = self._visible_rows()
        target_iid: str | None = None
        for index, row in enumerate(visible, start=1):
            iid = f"r{index}"
            self._rows_by_iid[iid] = row
            status = str(row.get("status", "error"))
            self.tree.insert(
                "",
                "end",
                iid=iid,
                values=(
                    STATUS_LABELS.get(status, status),
                    row.get("path", ""),
                    format_byte_size(row.get("old_size")),
                    format_byte_size(row.get("new_size")),
                ),
                tags=(status,),
            )
            if previous_key is not None and row.get("key") == previous_key:
                target_iid = iid
        if target_iid is None and select_first and visible:
            target_iid = "r1"
        if target_iid is not None:
            self.tree.selection_set(target_iid)
            self.tree.focus(target_iid)
            self.tree.see(target_iid)
            self._show_iid(target_iid)
        elif self._report is not None:
            if self._all_rows:
                self.detail.show_message(
                    "没有需要显示的资源",
                    "当前筛选下没有新增 / 移除 / 变化的资源。\n"
                    "勾选“显示未变化资源”可以查看全部资源。",
                )
            else:
                self.detail.show_message(
                    "没有匹配的资源", "所选资源包 / 筛选条件下没有可比较的资源。"
                )

    def _show_iid(self, iid: str) -> None:
        row = self._rows_by_iid.get(iid)
        if row is None:
            return
        self._shown_iid = iid
        self._current_row = row
        self._render_detail(row)

    def _on_tree_double_click(self, event: tk.Event) -> None:
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        row = self._rows_by_iid.get(iid)
        if row is None:
            return
        self.tree.selection_set(iid)
        self._show_iid(iid)
        self._open_file_diff_window(row)

    def _open_current_in_window(self) -> None:
        if self._current_row is not None:
            self._open_file_diff_window(self._current_row)

    def _open_file_diff_window(self, row: dict[str, Any]) -> None:
        window = FileDiffWindow(
            self,
            title=str(row.get("path") or row.get("name") or ""),
            font_family=self._font_family(),
            mono_family=self._mono_family(),
        )
        self._render_detail(row, panel=window.detail)
        window.show()

    # -------------------------------------------------------------- detail data
    def _load_blob(self, row: dict[str, Any], side: str) -> bytes | None:
        key = (
            side,
            str(row.get("kind")),
            str(row.get("package", "")),
            str(row.get("name", "")),
        )
        if key in self._blob_cache:
            return self._blob_cache[key]
        data: bytes | None = None
        report = self._report or {}
        info = report.get(side) or {}
        try:
            if row.get("kind") == "resource":
                game_dir = info.get("game_dir")
                package_file = row.get(f"{side}_file")
                if game_dir and package_file:
                    data = load_package_resource(
                        game_dir, package_file, str(row.get("name", ""))
                    )
            elif row.get("kind") == "loose":
                data_dir = info.get("data_dir")
                if data_dir:
                    path = Path(str(data_dir)) / str(row.get("name", ""))
                    if path.is_file():
                        data = path.read_bytes()
            elif row.get("kind") == "exe":
                path_raw = row.get(f"{side}_path")
                if path_raw:
                    path = Path(str(path_raw))
                    if path.is_file():
                        data = path.read_bytes()
        except Exception:  # noqa: BLE001 - shown as missing/warning in detail
            data = None
        self._blob_cache[key] = data
        return data

    @staticmethod
    def _decoded_side(name: str, data: bytes | None, missing_label: str):
        if data is None:
            return None, missing_label, ""
        text, label = decode_resource_text(name, data)
        if text is None:
            return None, f"无法按文本解码：{label}", label
        return text, f"{label} · {format_byte_size(len(data))}", label

    def _render_detail(
        self, row: dict[str, Any], panel: DiffDetailPanel | None = None
    ) -> None:
        detail = panel or self.detail
        status = str(row.get("status", "error"))
        display = str(row.get("path") or row.get("name") or "")
        name = str(row.get("name") or display)
        old_data = self._load_blob(row, "old")
        new_data = self._load_blob(row, "new")
        open_left = (
            (lambda r=row: self._open_row_external(r, "old")) if old_data is not None else None
        )
        open_right = (
            (lambda r=row: self._open_row_external(r, "new")) if new_data is not None else None
        )
        open_location = lambda r=row: self._open_row_location(r)
        size_meta = (
            f"{STATUS_LABELS.get(status, status)} · 旧 {format_byte_size(row.get('old_size'))}"
            f" → 新 {format_byte_size(row.get('new_size'))}"
        )

        if row.get("error") and old_data is None and new_data is None:
            detail.show_message(
                display,
                f"读取 / 解码失败：\n{row.get('error')}\n",
                meta=size_meta,
                open_location=open_location,
            )
            return

        # 1) Text-like resources.  MessagePack and ECL are decoded to readable
        #    text first so the comparison is line based, not byte based.
        old_text, old_meta, _ = self._decoded_side(
            name, old_data, "（旧版本不存在）"
        )
        new_text, new_meta, _ = self._decoded_side(
            name, new_data, "（新版本不存在）"
        )
        has_data = old_data is not None or new_data is not None
        text_ok = has_data
        if old_data is not None and old_text is None:
            text_ok = False
        if new_data is not None and new_text is None:
            text_ok = False
        if text_ok:
            if (old_data is not None and len(old_data) > TEXT_PREVIEW_LIMIT) or (
                new_data is not None and len(new_data) > TEXT_PREVIEW_LIMIT
            ) or len(old_text or "") > 4_000_000 or len(new_text or "") > 4_000_000:
                detail.show_message(
                    display,
                    "文件超过内嵌逐行对比的大小限制。\n"
                    "可以使用“用默认应用打开左侧 / 右侧”查看，或用筛选条件减少比较范围。",
                    meta=size_meta,
                    open_left=open_left,
                    open_right=open_right,
                    open_location=open_location,
                )
                return
            note = ""
            suffix = Path(name).suffix.lower()
            if suffix == ".msgpack":
                is_localization = False
                for blob in (old_data, new_data):
                    if blob is None:
                        continue
                    try:
                        decoded = decode_msgpack_bytes(blob, name)
                    except Exception:  # noqa: BLE001, S112 - try the other side
                        continue
                    if localization_map(decoded) is not None:
                        is_localization = True
                        break
                note = (
                    "本地化 MessagePack 已解码为规范 JSON 后逐行对比"
                    if is_localization
                    else "MessagePack 已解码为规范 JSON 后逐行对比"
                )
            elif suffix == ".ecl":
                note = "ECL 已用内置反汇编器转换后逐行对比"
            detail.show_text_diff(
                display,
                old_text,
                new_text,
                old_title="旧版本",
                new_title="新版本",
                old_meta=old_meta,
                new_meta=new_meta,
                meta=" · ".join(part for part in (size_meta, note) if part),
                open_left=open_left,
                open_right=open_right,
                open_location=open_location,
            )
            return

        # 2) Image preview (DDS via native decoder, other formats via Pillow).
        suffix = Path(name).suffix.lower()
        image_candidate = suffix in IMAGE_SUFFIXES or any(
            _looks_like_image(data) for data in (old_data, new_data) if data
        )
        if image_candidate:
            old_image = None
            new_image = None
            old_error = ""
            new_error = ""
            if old_data is not None:
                try:
                    old_image = decode_image_bytes(old_data, suffix)
                except Exception as error:  # noqa: BLE001
                    old_error = str(error)
            if new_data is not None:
                try:
                    new_image = decode_image_bytes(new_data, suffix)
                except Exception as error:  # noqa: BLE001
                    new_error = str(error)
            if old_image is not None or new_image is not None:
                def image_meta(image, data, missing: str, error: str) -> str:
                    if data is None:
                        return missing
                    if image is None:
                        return f"无法预览：{error}" if error else "无法预览"
                    return (
                        f"{image.width}×{image.height} · {format_byte_size(len(data))}"
                    )

                detail.show_image_pair(
                    display,
                    old_image,
                    new_image,
                    old_title="旧版本",
                    new_title="新版本",
                    old_meta=image_meta(old_image, old_data, "（旧版本不存在）", old_error),
                    new_meta=image_meta(new_image, new_data, "（新版本不存在）", new_error),
                    meta=size_meta + (" · DDS 原生解码预览" if suffix == ".dds" else ""),
                    open_left=open_left,
                    open_right=open_right,
                    open_location=open_location,
                )
                return

        # 3) Binary metadata.
        lines = [f"资源：{display}", f"状态：{STATUS_LABELS.get(status, status)}"]
        if old_data is not None:
            lines.append(
                f"旧版本：{format_byte_size(len(old_data))}  SHA-256 {hashlib.sha256(old_data).hexdigest()}"
            )
        else:
            lines.append("旧版本：不存在")
        if new_data is not None:
            lines.append(
                f"新版本：{format_byte_size(len(new_data))}  SHA-256 {hashlib.sha256(new_data).hexdigest()}"
            )
        else:
            lines.append("新版本：不存在")
        if old_data is not None and new_data is not None:
            offset = first_difference_offset(old_data, new_data)
            if offset is None:
                lines.append("内容：完全相同")
            else:
                lines.append(f"首个不同字节偏移：{offset} (0x{offset:X})")
        if row.get("error"):
            lines.append(f"错误：{row.get('error')}")
        lines.append("\n该资源不是可逐行比较的文本 / 图片，可用“用默认应用打开”查看原始字节。")
        detail.show_message(
            display,
            "\n".join(lines) + "\n",
            meta=size_meta + " · 二进制资源",
            open_left=open_left,
            open_right=open_right,
            open_location=open_location,
        )

    def _materialize_row(self, row: dict[str, Any], side: str) -> Path | None:
        data = self._load_blob(row, side)
        if data is None:
            return None
        name = str(row.get("name") or row.get("path") or "resource.bin")
        suffix = Path(name).suffix.lower()
        root = Path(tempfile.gettempdir()) / "th06nc-diff-preview" / side
        kind = str(row.get("kind"))
        if kind == "resource":
            folder = root / safe_name(str(row.get("package", "package")), "package")
        elif kind == "loose":
            folder = root / "loose"
        else:
            folder = root / "exe"
        base = safe_name(Path(name).name, "resource.bin")
        folder.mkdir(parents=True, exist_ok=True)

        if suffix == ".dds":
            try:
                image = decode_image_bytes(data, suffix)
            except Exception:  # noqa: BLE001, S110 - fall through to raw bytes
                pass
            else:
                target = folder / (Path(base).stem + ".png")
                image.save(target, "PNG")
                return target
        if suffix in {".msgpack", ".ecl"}:
            text, _label = decode_resource_text(name, data)
            if text is not None:
                target = folder / (Path(base).stem + (".json" if suffix == ".msgpack" else ".asm"))
                target.write_text(text, encoding="utf-8", newline="\n")
                return target
        target = folder / base
        target.write_bytes(data)
        return target

    def _open_row_external(self, row: dict[str, Any], side: str) -> None:
        try:
            target = self._materialize_row(row, side)
            if target is None:
                return
            _open_with_default_app(target)
        except Exception as error:  # noqa: BLE001
            messagebox.showerror(
                "无法打开文件", f"{row.get('path', '')}\n\n{error}", parent=self
            )

    def _open_row_location(self, row: dict[str, Any]) -> None:
        try:
            side = "new" if self._load_blob(row, "new") is not None else "old"
            target = self._materialize_row(row, side)
            if target is None:
                return
            _open_folder(target)
        except Exception as error:  # noqa: BLE001
            messagebox.showerror(
                "无法打开位置", f"{row.get('path', '')}\n\n{error}", parent=self
            )

    def _start_compare(self) -> None:
        if self._running:
            return
        old_raw = self.old_var.get().strip()
        new_raw = self.new_var.get().strip()
        for label, raw in (("旧版本目录", old_raw), ("新版本目录", new_raw)):
            if not raw:
                messagebox.showwarning("缺少目录", f"请选择{label}。", parent=self)
                return
            if not Path(raw).expanduser().exists():
                messagebox.showwarning(
                    "目录不存在", f"{label}不存在：\n{raw}", parent=self
                )
                return
        extract_dir: Path | None = None
        if self.extract_var.get():
            raw_dir = self.extract_dir_var.get().strip()
            if not raw_dir:
                raw_dir = self._suggest_extract(new_raw)
                self.extract_dir_var.set(raw_dir)
            if not raw_dir:
                messagebox.showwarning("缺少提取目录", "请选择提取目录。", parent=self)
                return
            extract_dir = Path(raw_dir).expanduser().resolve()
            try:
                old_path = Path(old_raw).expanduser().resolve()
                new_path = Path(new_raw).expanduser().resolve()
            except OSError:
                old_path = new_path = Path()
            if extract_dir in {old_path, new_path}:
                messagebox.showwarning(
                    "提取目录无效",
                    "提取目录不能直接选择旧版本或新版本的根目录，请使用单独的子目录。",
                    parent=self,
                )
                return

        patterns = [
            item.strip()
            for item in self.include_var.get().replace(";", ",").split(",")
            if item.strip()
        ]
        packages = [
            item.strip()
            for item in self.packages_var.get().replace(";", ",").split(",")
            if item.strip()
        ]
        self._extracted_dir = extract_dir
        self._report = None
        self._blob_cache = {}
        self.save_button.state(["disabled"])
        self.open_button.state(["disabled"])
        self._reset_results()
        self.status_var.set("准备对比…")
        self._set_busy(True)
        self._queue = queue.Queue()

        def worker() -> None:
            try:
                report = compare_games(
                    old_raw,
                    new_raw,
                    include_patterns=patterns,
                    packages=packages,
                    metadata_only=bool(self.metadata_only_var.get()),
                    extract_dir=extract_dir,
                    convert_png=bool(self.png_var.get()),
                    progress=lambda message: self._queue.put(("progress", message)),
                )
                self._queue.put(("done", report))
            except Exception as error:  # noqa: BLE001 - surfaced in the dialog
                self._queue.put(("error", f"{type(error).__name__}: {error}"))

        pause_cyclic_gc()
        self._gc_paused = True
        threading.Thread(target=worker, daemon=True).start()
        self.after(80, self._poll_queue)

    def _resume_gc(self) -> None:
        if self._gc_paused:
            self._gc_paused = False
            resume_cyclic_gc()

    def _poll_queue(self) -> None:
        if not self.winfo_exists():
            return
        finished = False
        try:
            while True:
                kind, payload = self._queue.get_nowait()
                if kind == "progress":
                    self.status_var.set(str(payload))
                elif kind == "done":
                    self._finish(payload)
                    finished = True
                elif kind == "error":
                    self._finish_error(str(payload))
                    finished = True
        except queue.Empty:
            pass
        if self._running and not finished:
            self.after(80, self._poll_queue)

    def _finish(self, report: dict[str, Any]) -> None:
        self._resume_gc()
        self._report = report
        self._blob_cache = {}
        self._all_rows = self._collect_rows(report)
        self._current_row = None
        self._shown_iid = None
        summary = report.get("summary", {})
        parts = [
            (
                f"资源：新增 {summary.get('resources_added', 0)} / "
                f"变化 {summary.get('resources_changed', 0)} / "
                f"移除 {summary.get('resources_removed', 0)} / "
                f"相同 {summary.get('resources_same', 0)} / "
                f"同大小 {summary.get('resources_same_size', 0)}"
            ),
            (
                f"外部文件：新增 {summary.get('loose_added', 0)} / "
                f"变化 {summary.get('loose_changed', 0)} / "
                f"移除 {summary.get('loose_removed', 0)}"
            ),
        ]
        if any(
            summary.get(key)
            for key in (
                "translation_keys_added",
                "translation_keys_removed",
                "translation_keys_changed",
            )
        ):
            parts.append(
                f"翻译：+{summary.get('translation_keys_added', 0)} key / "
                f"-{summary.get('translation_keys_removed', 0)} key / "
                f"修改 {summary.get('translation_keys_changed', 0)} key"
                f"（{summary.get('translation_cells_changed', 0)} 个语言单元格）"
            )
        self.summary_var.set(" · ".join(parts))
        self.status_var.set(
            f"对比完成：资源新增 {summary.get('resources_added', 0)} / "
            f"变化 {summary.get('resources_changed', 0)} / "
            f"移除 {summary.get('resources_removed', 0)}"
        )
        self._set_busy(False)
        self.save_button.state(["!disabled"])
        if self._extracted_dir is not None and summary.get("extracted_files", 0):
            self.open_button.state(["!disabled"])
        else:
            self.open_button.state(["disabled"])
        self.empty_card.grid_remove()
        self.result_card.grid()
        self._populate_tree(select_first=True)

    def _finish_error(self, message: str) -> None:
        self._resume_gc()
        self.status_var.set("对比失败")
        self._set_busy(False)
        self._set_empty(
            "对比失败",
            message + "\n\n请检查目录路径与访问权限后重试。",
        )
        messagebox.showerror("对比失败", message, parent=self)

    def _render_report(self, report: dict[str, Any]) -> None:
        """Render an existing report (also used by tests)."""
        self._report = report
        self._finish(report)

    def _write_report(self, path: Path) -> None:
        if self._report is None:
            raise Th06Error("还没有可保存的对比结果")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(self._report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )

    def _save_report(self) -> None:
        if self._report is None:
            return
        selected = filedialog.asksaveasfilename(
            parent=self,
            title="保存对比报告",
            defaultextension=".json",
            initialfile="th06nc-diff.json",
            filetypes=[("JSON 报告", "*.json"), ("所有文件", "*.*")],
        )
        if not selected:
            return
        try:
            self._write_report(Path(selected))
        except Exception as error:  # noqa: BLE001 - GUI boundary, shown to the user
            messagebox.showerror("保存失败", str(error), parent=self)
        else:
            self.status_var.set(f"报告已保存：{selected}")

    def _open_extract(self) -> None:
        if self._extracted_dir is None or not self._extracted_dir.exists():
            messagebox.showinfo(
                "提取目录尚未生成", "还没有提取任何变化文件。", parent=self
            )
            return
        try:
            _open_in_file_manager(self._extracted_dir)
        except OSError as error:
            messagebox.showerror("无法打开目录", str(error), parent=self)

    def _on_close(self) -> None:
        if self._running:
            messagebox.showinfo(
                "正在对比", "对比仍在运行，请等待完成后再关闭。", parent=self
            )
            return
        self.destroy()

    def show(self) -> None:
        self.update_idletasks()
        try:
            parent = self.master
            width = self.winfo_width() or 1220
            height = self.winfo_height() or 840
            x = parent.winfo_rootx() + max(0, (parent.winfo_width() - width) // 2)
            y = parent.winfo_rooty() + max(0, (parent.winfo_height() - height) // 2)
            self.geometry(f"+{x}+{y}")
        except tk.TclError:
            pass
        self.lift()
        self.focus_set()


class ExtractorApp:
    def __init__(
        self,
        root: tk.Tk,
        *,
        config_path: Path | None = None,
        game_dir: str | Path | None = None,
    ) -> None:
        self.root = root
        self.config_path = (
            Path(config_path).expanduser() if config_path else default_config_path()
        )
        self.config_error = ""
        try:
            self.config = load_config(self.config_path)
        except ConfigError as error:
            self.config = AppConfig().validate()
            self.config_error = str(error)
        if game_dir:
            self.config.game_dir = str(game_dir)

        self._queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._worker: threading.Thread | None = None
        self._cancel_event = threading.Event()
        self._running = False
        self._last_output_dir = ""
        self._status_after: str | None = None
        self._lockable: list[tuple[ttk.Widget, str]] = []
        self._gc_paused = False
        self._scope_packages: list[str] = list(self.config.packages)
        self._scope_patterns: list[str] = list(self.config.include_patterns)

        self.font_family = _pick_font_family(root)
        self.mono_family = _pick_mono_family(root)
        self._configure_window()
        self._configure_styles()
        self._build_ui()
        self._load_config()
        self._refresh_game_status()
        self._update_output_hint()
        if self.config_error:
            self._append_log(f"配置文件读取失败，已使用默认设置：{self.config_error}")
            self.game_status.configure(
                text=f"配置文件有误：{self.config_error}", foreground=DANGER
            )
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------------------------------------------ styling
    def _configure_window(self) -> None:
        self.root.title(f"TH06 New Classic 资源提取器  v{__version__}")
        screen_width = self.root.winfo_screenwidth()
        screen_height = self.root.winfo_screenheight()
        width = min(1080, max(860, screen_width - 120))
        height = min(940, max(620, screen_height - 160))
        x = max(0, (screen_width - width) // 2)
        y = max(0, (screen_height - height) // 3)
        self.root.geometry(f"{width}x{height}+{x}+{y}")
        self.root.minsize(min(900, width), min(600, height))
        self.root.configure(bg=BG)
        for name in (
            "TkDefaultFont",
            "TkTextFont",
            "TkMenuFont",
            "TkHeadingFont",
            "TkCaptionFont",
            "TkSmallCaptionFont",
        ):
            try:
                tkfont.nametofont(name).configure(family=self.font_family, size=10)
            except tk.TclError:
                pass

    def _configure_checkbutton_style(self, style: ttk.Style, family: str) -> None:
        """Draw our own check indicator.

        Tk 9's clam theme renders the selected checkbutton indicator as an
        "×"-looking glyph, which is easily mistaken for "unchecked".  Using a
        small generated image pair keeps the checked state unambiguous at any
        DPI (and the old ``indicatorcolor`` option no longer exists in Tk 9's
        clam theme).
        """
        pixels_per_inch = float(self.root.winfo_fpixels("1i") or 96)
        size = max(16, round(16 * pixels_per_inch / 96))

        def indicator(*, checked: bool, disabled: bool) -> tk.PhotoImage:
            scale = 4
            canvas = size * scale
            image = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
            draw = ImageDraw.Draw(image)
            if disabled:
                border = "#93c5fd" if checked else "#cbd5e1"
                fill = "#93c5fd" if checked else "#f1f5f9"
            else:
                border = ACCENT if checked else "#94a3b8"
                fill = ACCENT if checked else "#ffffff"
            draw.rounded_rectangle(
                [2 * scale, 2 * scale, canvas - 2 * scale, canvas - 2 * scale],
                radius=3 * scale,
                fill=fill,
                outline=border,
                width=scale,
            )
            if checked:
                draw.line(
                    [
                        (canvas * 0.27, canvas * 0.52),
                        (canvas * 0.44, canvas * 0.69),
                        (canvas * 0.75, canvas * 0.33),
                    ],
                    fill="#ffffff",
                    width=2 * scale,
                    joint="curve",
                )
            image = image.resize((size, size), Image.Resampling.LANCZOS)
            buffer = io.BytesIO()
            image.save(buffer, "PNG")
            return tk.PhotoImage(data=base64.b64encode(buffer.getvalue()).decode("ascii"))

        normal = indicator(checked=False, disabled=False)
        checked = indicator(checked=True, disabled=False)
        disabled = indicator(checked=False, disabled=True)
        disabled_checked = indicator(checked=True, disabled=True)
        self._checkbutton_images = [normal, checked, disabled, disabled_checked]
        element = f"CardCheck{id(self)}.indicator"
        try:
            style.element_create(
                element,
                "image",
                str(normal),
                ("selected", str(checked)),
                ("disabled", str(disabled)),
                ("disabled", "selected", str(disabled_checked)),
                border=0,
                sticky="w",
            )
            style.layout(
                "Card.TCheckbutton",
                [
                    (
                        "Checkbutton.padding",
                        {
                            "sticky": "nswe",
                            "children": [
                                (element, {"side": "left", "sticky": ""}),
                                (
                                    "Checkbutton.focus",
                                    {
                                        "side": "left",
                                        "sticky": "w",
                                        "children": [
                                            ("Checkbutton.label", {"sticky": "nswe"})
                                        ],
                                    },
                                ),
                            ],
                        },
                    )
                ],
            )
        except tk.TclError:
            pass
        style.configure(
            "Card.TCheckbutton",
            background=CARD,
            foreground=TEXT,
            font=(family, 10),
            padding=(0, 2),
        )
        style.map(
            "Card.TCheckbutton",
            background=[("active", CARD)],
            foreground=[("disabled", "#94a3b8")],
        )

    def _configure_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        family = self.font_family
        style.configure("Root.TFrame", background=BG)
        style.configure("Card.TFrame", background=CARD)
        style.configure("Card.TLabel", background=CARD, foreground=TEXT)
        style.configure(
            "CardTitle.TLabel",
            background=CARD,
            foreground=TEXT,
            font=(family, 11, "bold"),
        )
        style.configure(
            "Hint.TLabel",
            background=CARD,
            foreground=MUTED,
            font=(family, 9),
        )
        self._configure_checkbutton_style(style, family)
        style.configure(
            "Accent.TButton",
            background=ACCENT,
            foreground="#ffffff",
            font=(family, 10, "bold"),
            padding=(20, 9),
            borderwidth=0,
        )
        style.map(
            "Accent.TButton",
            background=[("active", ACCENT_HOVER), ("disabled", "#93c5fd")],
            foreground=[("disabled", "#f8fafc")],
        )
        style.configure(
            "Secondary.TButton",
            background="#e2e8f0",
            foreground=TEXT,
            font=(family, 10),
            padding=(14, 9),
            borderwidth=0,
        )
        style.map(
            "Secondary.TButton",
            background=[("active", "#cbd5e1"), ("disabled", "#f1f5f9")],
            foreground=[("disabled", "#94a3b8")],
        )
        style.configure(
            "Chip.TButton",
            background="#e2e8f0",
            foreground=TEXT,
            font=(family, 9),
            padding=(10, 4),
            borderwidth=0,
        )
        style.map("Chip.TButton", background=[("active", "#cbd5e1")])
        style.configure(
            "Stop.TButton",
            background="#fee2e2",
            foreground=DANGER,
            font=(family, 10),
            padding=(14, 9),
            borderwidth=0,
        )
        style.map(
            "Stop.TButton",
            background=[("active", "#fecaca"), ("disabled", "#f8fafc")],
            foreground=[("disabled", "#fca5a5")],
        )
        style.configure(
            "Tiny.TButton",
            background=CARD,
            foreground=MUTED,
            font=(family, 9),
            padding=(8, 3),
            borderwidth=0,
        )
        style.map("Tiny.TButton", background=[("active", "#eef2f7")])
        style.configure(
            "Custom.Horizontal.TProgressbar",
            troughcolor="#e2e8f0",
            background=ACCENT,
            bordercolor="#e2e8f0",
            lightcolor=ACCENT,
            darkcolor=ACCENT,
            thickness=10,
        )
        style.configure(
            "TEntry",
            fieldbackground="#ffffff",
            foreground=TEXT,
            bordercolor="#cbd5e1",
            lightcolor="#cbd5e1",
            darkcolor="#cbd5e1",
            padding=6,
        )
        style.map(
            "TEntry",
            bordercolor=[("focus", ACCENT)],
            lightcolor=[("focus", ACCENT)],
            darkcolor=[("focus", ACCENT)],
            fieldbackground=[("disabled", "#f8fafc")],
        )
        style.configure(
            "TCombobox",
            fieldbackground="#ffffff",
            background="#ffffff",
            foreground=TEXT,
            arrowcolor=MUTED,
            bordercolor="#cbd5e1",
            lightcolor="#cbd5e1",
            darkcolor="#cbd5e1",
            padding=(9, 5),
            relief="flat",
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", "#ffffff"), ("disabled", "#f8fafc")],
            selectbackground=[("readonly", "#ffffff")],
            selectforeground=[("readonly", TEXT)],
            bordercolor=[("focus", ACCENT)],
            arrowcolor=[("active", ACCENT)],
            background=[("active", "#f1f5f9")],
        )
        # Slim flat scrollbars: drop the clam arrow buttons and use a light thumb.
        for orient, sticky in (("Vertical", "ns"), ("Horizontal", "we")):
            trough = f"{orient}.Scrollbar.trough"
            thumb = f"{orient}.Scrollbar.thumb"
            style.layout(
                f"{orient}.TScrollbar",
                [
                    (
                        trough,
                        {
                            "sticky": sticky,
                            "children": [(thumb, {"sticky": "nswe"})],
                        },
                    )
                ],
            )
            style.configure(
                f"{orient}.TScrollbar",
                gripcount=0,
                gripsize=0,
                relief="flat",
                borderwidth=0,
                background="#94a3b8",
                troughcolor="#f8fafc",
                bordercolor="#f8fafc",
                lightcolor="#94a3b8",
                darkcolor="#94a3b8",
                arrowsize="10p",
                width="9p",
            )
            style.map(
                f"{orient}.TScrollbar",
                background=[("active", "#64748b"), ("pressed", "#475569")],
            )
        # Flat treeview and softer headings.
        style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        style.configure(
            "Treeview",
            background=CARD,
            fieldbackground=CARD,
            foreground=TEXT,
            rowheight=28,
            borderwidth=0,
            relief="flat",
            font=(family, 9),
        )
        style.map(
            "Treeview",
            background=[("selected", "#dbeafe")],
            foreground=[("selected", TEXT)],
        )
        style.configure(
            "Treeview.Heading",
            background="#f8fafc",
            foreground="#475569",
            relief="flat",
            borderwidth=0,
            padding=(8, 7),
            font=(family, 9, "bold"),
        )
        style.map("Treeview.Heading", background=[("active", "#f1f5f9")])
        style.configure(
            "Tool.TButton",
            background=CARD,
            foreground="#475569",
            font=(family, 9),
            padding=(8, 4),
            borderwidth=0,
            relief="flat",
        )
        style.map(
            "Tool.TButton",
            background=[("active", "#eff6ff"), ("disabled", CARD)],
            foreground=[("active", ACCENT), ("disabled", "#cbd5e1")],
        )

    # --------------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        root = self.root
        root.grid_columnconfigure(0, weight=1)
        root.grid_rowconfigure(1, weight=1)

        header = tk.Frame(root, bg=HEADER, padx=26, pady=16)
        header.grid(row=0, column=0, sticky="ew")
        header.grid_columnconfigure(0, weight=1)
        tk.Label(
            header,
            text="TH06 New Classic 资源提取器",
            bg=HEADER,
            fg="#ffffff",
            font=(self.font_family, 20, "bold"),
        ).grid(row=0, column=0, sticky="w")
        tk.Label(
            header,
            text="选择游戏目录，一键完成 DAT 解包、MessagePack 解码、ECL 解析、BGM 解密与贴图转换",
            bg=HEADER,
            fg="#cbd5e1",
            font=(self.font_family, 10),
        ).grid(row=1, column=0, sticky="w", pady=(4, 0))
        tk.Label(
            header,
            text=f"v{__version__}",
            bg=HEADER,
            fg="#94a3b8",
            font=(self.font_family, 10, "bold"),
        ).grid(row=0, column=1, rowspan=2, sticky="e")

        # The middle section lives in a scrollable canvas so that the full
        # form remains reachable even on high-DPI displays or short screens.
        viewport = ttk.Frame(root, style="Root.TFrame")
        viewport.grid(row=1, column=0, sticky="nsew")
        viewport.grid_columnconfigure(0, weight=1)
        viewport.grid_rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(
            viewport,
            bg=BG,
            highlightthickness=0,
            borderwidth=0,
        )
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.scrollbar = ttk.Scrollbar(
            viewport, orient="vertical", command=self.canvas.yview
        )
        self.scrollbar.grid(row=0, column=1, sticky="ns")
        self.canvas.configure(yscrollcommand=self.scrollbar.set)

        content = ttk.Frame(self.canvas, style="Root.TFrame", padding=(22, 16, 22, 16))
        self._content_frame = content
        self._content_window = self.canvas.create_window(
            (0, 0), window=content, anchor="nw"
        )
        content.grid_columnconfigure(0, weight=1)
        content.bind("<Configure>", self._on_content_configure)
        self.canvas.bind("<Configure>", self._on_viewport_configure)
        self.root.bind_all("<MouseWheel>", self._on_mousewheel, add="+")

        self._build_paths_card(content).grid(row=0, column=0, sticky="ew")
        self._build_options_card(content).grid(
            row=1, column=0, sticky="ew", pady=(10, 0)
        )
        self._build_action_card(content).grid(
            row=2, column=0, sticky="ew", pady=(10, 0)
        )
        self._build_log_card(content).grid(
            row=3, column=0, sticky="nsew", pady=(10, 0)
        )

    def _on_content_configure(self, _event: tk.Event | None = None) -> None:
        bbox = self.canvas.bbox("all")
        if bbox is not None:
            self.canvas.configure(scrollregion=bbox)

    def _on_viewport_configure(self, event: tk.Event) -> None:
        self.canvas.itemconfigure(self._content_window, width=event.width)

    def _on_mousewheel(self, event: tk.Event) -> None:
        widget = event.widget
        if isinstance(widget, (tk.Text, tk.Listbox, ttk.Treeview)):
            return
        content_height = self._content_frame.winfo_reqheight()
        if content_height <= self.canvas.winfo_height():
            return
        if getattr(event, "num", None) == 4:
            steps = -1
        elif getattr(event, "num", None) == 5:
            steps = 1
        else:
            delta = getattr(event, "delta", 0)
            if not delta:
                return
            steps = -1 if delta > 0 else 1
            if abs(delta) >= 120:
                steps *= max(1, abs(delta) // 120)
        self.canvas.yview_scroll(steps, "units")

    def _new_card(self, parent: tk.Misc, title: str) -> tuple[tk.Frame, ttk.Frame]:
        card = tk.Frame(
            parent,
            bg=CARD,
            highlightthickness=1,
            highlightbackground=BORDER,
            padx=18,
            pady=12,
        )
        inner = ttk.Frame(card, style="Card.TFrame")
        inner.pack(fill="both", expand=True)
        if title:
            ttk.Label(inner, text=title, style="CardTitle.TLabel").pack(
                anchor="w", pady=(0, 8)
            )
        # The outer frame is pack-managed; grid-managed widgets live in body.
        body = ttk.Frame(inner, style="Card.TFrame")
        body.pack(fill="both", expand=True)
        return card, body

    def _build_paths_card(self, parent: tk.Misc) -> tk.Frame:
        card, inner = self._new_card(parent, "1  路径")
        inner.columnconfigure(1, weight=1)

        self.game_var = tk.StringVar()
        self.output_var = tk.StringVar()
        self.ffmpeg_var = tk.StringVar()
        self.thecl_var = tk.StringVar()

        ttk.Label(inner, text="游戏目录", style="Card.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 12)
        )
        self.game_entry = ttk.Entry(inner, textvariable=self.game_var)
        self.game_entry.grid(row=0, column=1, sticky="ew")
        self.game_browse_btn = ttk.Button(
            inner, text="浏览…", style="Secondary.TButton", command=self._browse_game
        )
        self.game_browse_btn.grid(row=0, column=2, padx=(10, 0))
        self.game_status = tk.Label(
            inner,
            text="",
            bg=CARD,
            fg=MUTED,
            font=(self.font_family, 9),
            anchor="w",
            justify="left",
        )
        self.game_status.grid(row=1, column=1, columnspan=2, sticky="w", pady=(4, 8))

        ttk.Label(inner, text="输出目录", style="Card.TLabel").grid(
            row=2, column=0, sticky="w", padx=(0, 12)
        )
        self.output_entry = ttk.Entry(inner, textvariable=self.output_var)
        self.output_entry.grid(row=2, column=1, sticky="ew")
        self.output_browse_btn = ttk.Button(
            inner, text="浏览…", style="Secondary.TButton", command=self._browse_output
        )
        self.output_browse_btn.grid(row=2, column=2, padx=(10, 0))
        self.output_hint = ttk.Label(inner, text="", style="Hint.TLabel")
        self.output_hint.grid(
            row=3, column=1, columnspan=2, sticky="w", pady=(4, 0)
        )
        diff_actions = ttk.Frame(inner, style="Card.TFrame")
        diff_actions.grid(row=4, column=1, columnspan=2, sticky="w", pady=(8, 0))
        self.diff_button = ttk.Button(
            diff_actions,
            text="版本对比（不解包）…",
            style="Secondary.TButton",
            command=self._open_diff_dialog,
        )
        self.diff_button.pack(side="left")
        self.dir_diff_button = ttk.Button(
            diff_actions,
            text="目录对比…",
            style="Secondary.TButton",
            command=self._open_dir_diff_dialog,
        )
        self.dir_diff_button.pack(side="left", padx=(10, 0))
        ttk.Label(
            inner,
            text="版本对比：在内存中比较两个游戏版本，点击资源查看逐行差异（本地化自动解码为 JSON，ECL 反汇编），并可只提取新增 / 变化的文件。\n"
            "目录对比：逐文件比较任意两个目录（如两版解包后的 CSV / JSON），点击就能逐行看差异；图片可预览并用系统默认应用打开。",
            style="Hint.TLabel",
            wraplength=720,
            justify="left",
        ).grid(row=5, column=1, columnspan=2, sticky="w", pady=(4, 0))

        self._lockable.extend(
            [
                (self.game_entry, "entry"),
                (self.output_entry, "entry"),
                (self.game_browse_btn, "button"),
                (self.output_browse_btn, "button"),
            ]
        )
        self.game_var.trace_add("write", self._on_game_changed)
        return card

    def _build_options_card(self, parent: tk.Misc) -> tk.Frame:
        card, inner = self._new_card(parent, "2  处理选项")
        inner.columnconfigure(0, weight=1)

        self.var_extract = tk.BooleanVar()
        self.var_exe = tk.BooleanVar()
        self.var_msgpack = tk.BooleanVar()
        self.var_localization = tk.BooleanVar()
        self.var_parse_ecl = tk.BooleanVar()
        self.var_use_thecl = tk.BooleanVar()
        self.var_bgm = tk.BooleanVar()
        self.var_loop = tk.BooleanVar()
        self.var_textures = tk.BooleanVar()
        self.var_skip_existing = tk.BooleanVar()
        self.var_clean = tk.BooleanVar()
        self.texture_workers_var = tk.StringVar()

        scope = ttk.Frame(inner, style="Card.TFrame")
        scope.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        scope.columnconfigure(1, weight=1)
        ttk.Label(scope, text="提取范围", style="Card.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 12)
        )
        self.scope_status = tk.Label(
            scope,
            text="",
            bg=CARD,
            fg=MUTED,
            font=(self.font_family, 9),
            anchor="w",
        )
        self.scope_status.grid(row=0, column=1, sticky="w")
        self.scope_reset_btn = ttk.Button(
            scope, text="全部内容", style="Tiny.TButton", command=self._reset_scope
        )
        self.scope_reset_btn.grid(row=0, column=2, padx=(8, 0))
        self.scope_select_btn = ttk.Button(
            scope,
            text="按需选择…",
            style="Secondary.TButton",
            command=self._open_scope_dialog,
        )
        self.scope_select_btn.grid(row=0, column=3, padx=(8, 0))
        self._lockable.extend(
            [(self.scope_reset_btn, "button"), (self.scope_select_btn, "button")]
        )

        checks = ttk.Frame(inner, style="Card.TFrame")
        checks.grid(row=1, column=0, sticky="ew")
        checks.columnconfigure(0, weight=1)
        checks.columnconfigure(1, weight=1)
        options = [
            (self.var_extract, "解包 DAT 资源包"),
            (self.var_exe, "提取 EXE 资源清单"),
            (self.var_msgpack, "解码 MessagePack"),
            (self.var_localization, "生成本地化对照表"),
            (self.var_parse_ecl, "解析 ECL 脚本（反汇编 + JSON）"),
            (self.var_use_thecl, "调用 thecl.exe 生成参考输出"),
            (self.var_bgm, "解密 BGM（.opus 转可播放 .ogg）"),
            (self.var_loop, "写入 BGM 循环点（.pos → Ogg 标签）"),
            (self.var_textures, "DDS 贴图转换为 PNG"),
            (self.var_skip_existing, "跳过已存在的 PNG"),
            (self.var_clean, "运行前清空输出目录（本工具创建的）"),
        ]
        self._checkbuttons: list[ttk.Checkbutton] = []
        for index, (variable, label) in enumerate(options):
            widget = ttk.Checkbutton(
                checks,
                text=label,
                variable=variable,
                style="Card.TCheckbutton",
            )
            widget.grid(
                row=index // 2,
                column=index % 2,
                sticky="w",
                padx=(0, 18),
                pady=(0, 3),
            )
            self._checkbuttons.append(widget)
            self._lockable.append((widget, "check"))

        form = ttk.Frame(inner, style="Card.TFrame")
        form.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        form.columnconfigure(1, weight=1)
        form.columnconfigure(3, weight=1)

        ttk.Label(form, text="资源布局", style="Card.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 10)
        )
        self.layout_var = tk.StringVar()
        self.layout_combo = ttk.Combobox(
            form,
            textvariable=self.layout_var,
            values=list(LAYOUT_LABELS.values()),
            state="readonly",
            width=21,
        )
        self.layout_combo.grid(row=0, column=1, sticky="w")
        self._lockable.append((self.layout_combo, "combo"))

        ttk.Label(form, text="FFmpeg", style="Card.TLabel").grid(
            row=0, column=2, sticky="e", padx=(16, 8)
        )
        self.ffmpeg_entry = ttk.Entry(form, textvariable=self.ffmpeg_var)
        self.ffmpeg_entry.grid(row=0, column=3, sticky="ew")
        self.ffmpeg_browse_btn = ttk.Button(
            form,
            text="选择…",
            style="Secondary.TButton",
            command=self._browse_ffmpeg,
        )
        self.ffmpeg_browse_btn.grid(row=0, column=4, padx=(8, 0))
        self._lockable.extend(
            [(self.ffmpeg_entry, "entry"), (self.ffmpeg_browse_btn, "button")]
        )

        ttk.Label(form, text="thecl.exe", style="Card.TLabel").grid(
            row=1, column=0, sticky="w", padx=(0, 10), pady=(6, 0)
        )
        self.thecl_entry = ttk.Entry(form, textvariable=self.thecl_var)
        self.thecl_entry.grid(
            row=1, column=1, columnspan=3, sticky="ew", pady=(6, 0)
        )
        self.thecl_browse_btn = ttk.Button(
            form,
            text="选择…",
            style="Secondary.TButton",
            command=self._browse_thecl,
        )
        self.thecl_browse_btn.grid(row=1, column=4, padx=(8, 0), pady=(6, 0))
        self._lockable.extend(
            [(self.thecl_entry, "entry"), (self.thecl_browse_btn, "button")]
        )
        ttk.Label(form, text="贴图线程", style="Card.TLabel").grid(
            row=2, column=0, sticky="w", padx=(0, 10), pady=(6, 0)
        )
        self.texture_workers_combo = ttk.Combobox(
            form,
            textvariable=self.texture_workers_var,
            values=list(TEXTURE_WORKER_LABELS.values()),
            state="readonly",
            width=21,
        )
        self.texture_workers_combo.grid(row=2, column=1, sticky="w", pady=(6, 0))
        self._lockable.append((self.texture_workers_combo, "combo"))
        ttk.Label(
            form,
            text="外部工具留空自动检测（随包 thecl / PATH / THECL_PATH / FFMPEG_BINARY）；thecl 只面向原版红魔乡，NC 扩展指令以内置 ECL 解析为准。",
            style="Hint.TLabel",
        ).grid(row=3, column=0, columnspan=5, sticky="w", pady=(5, 0))
        return card

    def _build_action_card(self, parent: tk.Misc) -> tk.Frame:
        card, inner = self._new_card(parent, "")
        inner.columnconfigure(0, weight=1)

        top = ttk.Frame(inner, style="Card.TFrame")
        top.grid(row=0, column=0, sticky="ew")
        top.columnconfigure(0, weight=1)
        self.progress_status = ttk.Label(
            top, text="就绪，请选择游戏目录后开始", style="Card.TLabel"
        )
        self.progress_status.grid(row=0, column=0, sticky="w")
        self.progress_percent = ttk.Label(top, text="0%", style="Card.TLabel")
        self.progress_percent.grid(row=0, column=1, sticky="e")

        self.progress = ttk.Progressbar(
            inner,
            style="Custom.Horizontal.TProgressbar",
            mode="determinate",
            maximum=100,
            value=0,
        )
        self.progress.grid(row=1, column=0, sticky="ew", pady=(6, 10))

        buttons = ttk.Frame(inner, style="Card.TFrame")
        buttons.grid(row=2, column=0, sticky="ew")
        self.start_button = ttk.Button(
            buttons, text="开始处理", style="Accent.TButton", command=self._start
        )
        self.start_button.pack(side="left")
        self.stop_button = ttk.Button(
            buttons, text="停止", style="Stop.TButton", command=self._stop
        )
        self.stop_button.pack(side="left", padx=(10, 0))
        self.stop_button.state(["disabled"])
        self.open_button = ttk.Button(
            buttons,
            text="打开输出目录",
            style="Secondary.TButton",
            command=self._open_output,
        )
        self.open_button.pack(side="left", padx=(10, 0))
        ttk.Label(
            buttons,
            text="设置会在开始处理或关闭窗口时自动保存",
            style="Hint.TLabel",
        ).pack(side="right")
        return card

    def _build_log_card(self, parent: tk.Misc) -> tk.Frame:
        card, inner = self._new_card(parent, "")
        inner.columnconfigure(0, weight=1)
        inner.rowconfigure(1, weight=1)

        head = ttk.Frame(inner, style="Card.TFrame")
        head.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        head.columnconfigure(0, weight=1)
        ttk.Label(head, text="运行日志", style="CardTitle.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        ttk.Button(
            head, text="清空日志", style="Tiny.TButton", command=self._clear_log
        ).grid(row=0, column=1, sticky="e")

        log_body = tk.Frame(inner, bg="#0f172a")
        log_body.grid(row=1, column=0, sticky="nsew")
        log_body.columnconfigure(0, weight=1)
        log_body.rowconfigure(0, weight=1)
        self.log_text = tk.Text(
            log_body,
            height=8,
            wrap="word",
            bg="#0f172a",
            fg="#dbeafe",
            insertbackground="#ffffff",
            selectbackground="#1e40af",
            relief="flat",
            borderwidth=0,
            padx=12,
            pady=10,
            font=(self.mono_family, 9),
            state="disabled",
        )
        self.log_text.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(
            log_body, orient="vertical", command=self.log_text.yview
        )
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.log_text.configure(yscrollcommand=scrollbar.set)

        ttk.Label(
            inner,
            text=f"配置文件：{self.config_path}",
            style="Hint.TLabel",
        ).grid(row=2, column=0, sticky="w", pady=(6, 0))
        return card

    # --------------------------------------------------------------- config/ui
    def _load_config(self) -> None:
        config = self.config
        self.game_var.set(config.game_dir)
        self.output_var.set(config.output_dir)
        self.layout_var.set(LAYOUT_LABELS.get(config.layout, LAYOUT_LABELS["category"]))
        self.ffmpeg_var.set(config.ffmpeg_path)
        self.thecl_var.set(config.thecl_path)
        self.var_extract.set(config.extract_packages)
        self.var_exe.set(config.collect_exe_resources)
        self.var_msgpack.set(config.decode_msgpack)
        self.var_localization.set(config.localization_tables)
        self.var_parse_ecl.set(config.parse_ecl)
        self.var_use_thecl.set(config.use_thecl)
        self.var_bgm.set(config.convert_bgm)
        self.var_loop.set(config.embed_bgm_loop_points)
        self.var_textures.set(config.convert_textures)
        self.var_skip_existing.set(config.skip_existing_textures)
        self.var_clean.set(config.clean_output)
        self.texture_workers_var.set(
            TEXTURE_WORKER_LABELS.get(
                config.texture_workers, str(config.texture_workers)
            )
        )
        self._update_scope_status()

    def _collect_config(self) -> AppConfig:
        config = copy.deepcopy(self.config)
        config.game_dir = self.game_var.get().strip()
        config.output_dir = self.output_var.get().strip()
        config.layout = LAYOUT_BY_LABEL.get(self.layout_var.get(), "category")
        config.ffmpeg_path = self.ffmpeg_var.get().strip()
        config.thecl_path = self.thecl_var.get().strip()
        config.packages = list(self._scope_packages)
        config.include_patterns = list(self._scope_patterns)
        config.extract_packages = bool(self.var_extract.get())
        config.collect_exe_resources = bool(self.var_exe.get())
        config.decode_msgpack = bool(self.var_msgpack.get())
        config.localization_tables = bool(self.var_localization.get())
        config.parse_ecl = bool(self.var_parse_ecl.get())
        config.use_thecl = bool(self.var_use_thecl.get())
        config.convert_bgm = bool(self.var_bgm.get())
        config.embed_bgm_loop_points = bool(self.var_loop.get())
        config.convert_textures = bool(self.var_textures.get())
        config.skip_existing_textures = bool(self.var_skip_existing.get())
        config.clean_output = bool(self.var_clean.get())
        config.texture_workers = _texture_workers_value(
            self.texture_workers_var.get()
        )
        return config.validate()

    def _save_current_config_silently(self) -> None:
        with contextlib.suppress(OSError, ConfigError):
            save_config(self._collect_config(), self.config_path)

    # ------------------------------------------------------------------ events
    def _on_game_changed(self, *_args: object) -> None:
        self._update_output_hint()
        if self._status_after is not None:
            try:
                self.root.after_cancel(self._status_after)
            except tk.TclError:
                pass
        self._status_after = self.root.after(250, self._refresh_game_status)

    def _refresh_game_status(self) -> None:
        self._status_after = None
        raw = self.game_var.get().strip()
        if not raw:
            self.game_status.configure(
                text="请选择新典目录（th06nc.exe + data）或原典目录（th06c.exe + 根目录 PKGL 资源包）",
                foreground=MUTED,
            )
            return
        files = discover_game(
            raw,
            executable=self.config.executable,
            data_subdir=self.config.data_dir,
            package_filter=self.config.packages,
        )
        if not files.game_dir.is_dir():
            self.game_status.configure(
                text=f"找不到游戏目录：{files.game_dir}", foreground=DANGER
            )
        elif files.packages and files.exe_path:
            self.game_status.configure(
                text=(
                    f"已识别为{edition_label(files.edition)}："
                    f"{files.exe_path.name} + {len(files.packages)} 个 PKGL 资源包："
                    + "、".join(package.stem for package in files.packages)
                ),
                foreground=SUCCESS,
            )
        elif files.packages:
            expected_exe = (
                "th06c.exe" if files.edition == EDITION_CLASSIC else self.config.executable
            )
            self.game_status.configure(
                text=(
                    f"已找到 {len(files.packages)} 个资源包，但未找到 {expected_exe}；"
                    "可关闭“提取 EXE 资源清单”后继续"
                ),
                foreground=WARNING,
            )
        else:
            message = "；".join(files.warnings) or "未找到可处理的游戏资源"
            self.game_status.configure(text=message, foreground=DANGER)

    def _update_output_hint(self) -> None:
        if self.output_var.get().strip():
            self.output_hint.configure(
                text="将直接写入该目录；建议选择空目录或由本工具创建的目录。"
            )
            return
        raw = self.game_var.get().strip()
        if raw:
            try:
                normalized = normalize_game_dir(raw, self.config.data_dir)
                default = normalized.parent / f"{normalized.name}-extracted"
                self.output_hint.configure(text=f"留空将输出到游戏目录旁：{default}")
                return
            except OSError:
                pass
        self.output_hint.configure(text="留空将输出到游戏目录旁的 <游戏目录名>-extracted")

    def _browse_game(self) -> None:
        initial = self.game_var.get().strip()
        initial_dir = str(Path(initial).parent) if initial and Path(initial).parent.exists() else str(Path.home())
        selected = filedialog.askdirectory(
            parent=self.root, title="选择游戏目录（新典 th06nc 或原典 th06c）", initialdir=initial_dir
        )
        if selected:
            self.game_var.set(str(Path(selected)))
            self._refresh_game_status()

    def _browse_output(self) -> None:
        current = self.output_var.get().strip()
        if current:
            initial = current if Path(current).exists() else str(Path(current).parent)
        else:
            raw = self.game_var.get().strip()
            if raw:
                normalized = normalize_game_dir(raw, self.config.data_dir)
                initial = str(normalized.parent)
            else:
                initial = str(Path.home())
        selected = filedialog.askdirectory(
            parent=self.root, title="选择输出目录", initialdir=initial, mustexist=False
        )
        if selected:
            self.output_var.set(str(Path(selected)))
            self._update_output_hint()

    def _browse_ffmpeg(self) -> None:
        selected = filedialog.askopenfilename(
            parent=self.root,
            title="选择 ffmpeg 可执行文件",
            filetypes=[("FFmpeg", "ffmpeg*.exe"), ("可执行文件", "*.exe"), ("所有文件", "*.*")],
        )
        if selected:
            self.ffmpeg_var.set(str(Path(selected)))

    def _browse_thecl(self) -> None:
        selected = filedialog.askopenfilename(
            parent=self.root,
            title="选择 thecl 可执行文件",
            filetypes=[("thecl", "thecl*.exe"), ("可执行文件", "*.exe"), ("所有文件", "*.*")],
        )
        if selected:
            self.thecl_var.set(str(Path(selected)))

    # ------------------------------------------------------------------ scope
    def _update_scope_status(self) -> None:
        parts: list[str] = []
        if self._scope_packages:
            parts.append(f"{len(self._scope_packages)} 个资源包（{'、'.join(self._scope_packages)}）")
        else:
            parts.append("全部资源包")
        if self._scope_patterns:
            parts.append("资源筛选：" + ", ".join(self._scope_patterns))
        else:
            parts.append("全部资源")
        custom = bool(self._scope_packages or self._scope_patterns)
        prefix = "按需提取" if custom else "全部内容"
        self.scope_status.configure(
            text=f"{prefix} · {'；'.join(parts)}",
            fg=ACCENT if custom else MUTED,
        )

    def _reset_scope(self) -> None:
        self._scope_packages = []
        self._scope_patterns = []
        self._update_scope_status()

    def _open_diff_dialog(self) -> None:
        dialog = DiffDialog(
            self.root,
            initial_old=self.game_var.get().strip(),
        )
        dialog.show()

    def _open_dir_diff_dialog(self) -> None:
        initial_old = self.output_var.get().strip() or self.game_var.get().strip()
        dialog = DirectoryDiffDialog(
            self.root,
            initial_old=initial_old,
        )
        dialog.show()

    def _open_scope_dialog(self) -> None:
        raw = self.game_var.get().strip()
        if not raw or not normalize_game_dir(raw, self.config.data_dir).is_dir():
            messagebox.showwarning(
                "请先选择游戏目录",
                "需要先选择有效的游戏目录，才能读取资源包中的资源列表。",
                parent=self.root,
            )
            return
        dialog = ResourceSelectionDialog(
            self.root,
            game_dir=raw,
            executable=self.config.executable,
            data_dir=self.config.data_dir,
            selected_packages=self._scope_packages,
            initial_patterns=self._scope_patterns,
        )
        result = dialog.show()
        if result is not None:
            self._scope_packages, self._scope_patterns = result
            self._update_scope_status()

    # ------------------------------------------------------------------- log
    def _append_log(self, message: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        lines = str(message).splitlines() or [""]
        text = f"[{stamp}] {lines[0]}\n" + "".join(f"           {line}\n" for line in lines[1:])
        self.log_text.configure(state="normal")
        self.log_text.insert("end", text)
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _clear_log(self) -> None:
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    # ---------------------------------------------------------------- running
    def _set_busy(self, busy: bool) -> None:
        for widget, kind in self._lockable:
            if busy:
                widget.state(["disabled"])
            elif kind == "combo":
                widget.state(["!disabled", "readonly"])
            else:
                widget.state(["!disabled"])
        self.start_button.state(["disabled"] if busy else ["!disabled"])
        self.stop_button.state(["!disabled"] if busy else ["disabled"])

    def _set_progress(self, fraction: float, status: str | None = None) -> None:
        percent = max(0.0, min(1.0, fraction)) * 100
        self.progress.configure(value=percent)
        self.progress_percent.configure(text=f"{percent:.0f}%")
        if status is not None:
            self.progress_status.configure(text=status)

    def _start(self) -> None:
        if self._running:
            return
        try:
            config = self._collect_config()
        except ConfigError as error:
            messagebox.showerror("配置有误", str(error), parent=self.root)
            return
        if not config.game_dir:
            messagebox.showwarning("缺少游戏目录", "请先选择游戏目录。", parent=self.root)
            return
        files = discover_game(
            config.game_dir,
            executable=config.executable,
            data_subdir=config.data_dir,
            package_filter=config.packages,
        )
        if not files.game_dir.is_dir():
            messagebox.showerror("游戏目录无效", f"找不到游戏目录：\n{files.game_dir}", parent=self.root)
            return
        if config.extract_packages and not files.packages:
            messagebox.showerror(
                "未找到资源包",
                "游戏目录中没有可解包的 PKGL 资源包：\n" + "\n".join(files.warnings),
                parent=self.root,
            )
            return
        if config.collect_exe_resources and files.exe_path is None:
            expected_exe = (
                "th06c.exe" if files.edition == EDITION_CLASSIC else config.executable
            )
            messagebox.showerror(
                "未找到可执行文件",
                f"未在游戏目录中找到 {expected_exe}。\n"
                "请确认选择的是游戏根目录，或在配置中修改 executable，"
                "或关闭“提取 EXE 资源清单”。",
                parent=self.root,
            )
            return
        if config.clean_output:
            output_dir = resolve_output_dir(config, files.game_dir)
            confirmed = messagebox.askyesno(
                "确认清空输出目录",
                f"开始前将清空以下目录的全部内容：\n\n{output_dir}\n\n"
                "仅当该目录由本工具创建时才允许清空。是否继续？",
                icon="warning",
                default=messagebox.NO,
                parent=self.root,
            )
            if not confirmed:
                return
        try:
            save_config(config, self.config_path)
            self.config = config
        except ConfigError as error:
            messagebox.showerror("配置有误", str(error), parent=self.root)
            return

        self._clear_log()
        self._append_log(f"开始处理：{files.game_dir}")
        self._cancel_event.clear()
        self._running = True
        self._set_busy(True)
        self._set_progress(0.0, "正在准备…")
        self._last_output_dir = str(resolve_output_dir(config, files.game_dir))
        pause_cyclic_gc()
        self._gc_paused = True
        self._worker = threading.Thread(
            target=self._worker_main, args=(config,), daemon=True
        )
        self._worker.start()
        self.root.after(60, self._poll_queue)

    def _resume_gc(self) -> None:
        if self._gc_paused:
            self._gc_paused = False
            resume_cyclic_gc()

    def _worker_main(self, config: AppConfig) -> None:
        def on_progress(event: ProgressEvent) -> None:
            self._queue.put(("progress", event))

        try:
            summary = run_pipeline(
                config,
                progress=on_progress,
                cancel_event=self._cancel_event,
            )
            self._queue.put(("done", summary))
        except Exception as error:  # noqa: BLE001 - forwarded to the UI; includes cancellation
            from .errors import PipelineCancelled

            if isinstance(error, PipelineCancelled):
                self._queue.put(("cancelled", None))
            else:
                self._queue.put(
                    ("error", (f"{type(error).__name__}: {error}", traceback.format_exc()))
                )

    def _stop(self) -> None:
        if self._running:
            self._cancel_event.set()
            self.stop_button.state(["disabled"])
            self.progress_status.configure(text="正在停止，等待当前文件完成…")
            self._append_log("已请求停止，等待当前操作结束…")

    def _poll_queue(self) -> None:
        handled_done = False
        processed = 0
        while processed < 300:
            try:
                kind, payload = self._queue.get_nowait()
            except queue.Empty:
                break
            processed += 1
            if kind == "progress":
                event: ProgressEvent = payload
                self._set_progress(event.fraction, event.message)
                if event.log:
                    self._append_log(event.message)
            elif kind == "done":
                self._on_done(payload)
                handled_done = True
            elif kind == "cancelled":
                self._on_cancelled()
                handled_done = True
            elif kind == "error":
                self._on_error(payload[0], payload[1])
                handled_done = True
        if self._running and not handled_done:
            self.root.after(60, self._poll_queue)

    def _on_done(self, summary: dict[str, Any]) -> None:
        self._resume_gc()
        self._running = False
        self._set_busy(False)
        issues = list(summary.get("issues", []))
        warnings = list(summary.get("warnings", []))
        output_dir = str(summary.get("output_dir", ""))
        self._last_output_dir = output_dir
        if summary.get("status") == "ok":
            self._set_progress(1.0, "全部完成")
            steps = summary.get("steps", {})
            audio = steps.get("audio", {})
            textures = steps.get("textures", {})
            packages = steps.get("packages", [])
            self._append_log(
                "处理完成："
                f"资源包 {len(packages)} 个，"
                f"BGM 成功 {audio.get('converted', 0)} / 跳过 {audio.get('skipped', 0)}，"
                f"PNG 成功 {textures.get('converted', 0)} / 跳过 {textures.get('skipped', 0)}，"
                f"输出目录 {output_dir}"
            )
            messagebox.showinfo(
                "处理完成",
                f"全部步骤已完成，完整性校验通过。\n\n输出目录：\n{output_dir}",
                parent=self.root,
            )
        else:
            self._set_progress(1.0, f"完成，但有 {len(issues)} 个问题")
            for issue in issues:
                self._append_log(f"问题：{issue}")
            for warning in warnings:
                self._append_log(f"提示：{warning}")
            self._append_log(f"处理完成，但存在问题；详见：{Path(output_dir) / 'reports' / 'audit.json'}")
            preview = "\n".join(f"• {item}" for item in issues[:6])
            if len(issues) > 6:
                preview += f"\n… 另有 {len(issues) - 6} 项"
            messagebox.showwarning(
                "处理完成（存在问题）",
                f"资源已尽量处理，但发现 {len(issues)} 个问题：\n\n{preview}\n\n"
                f"详细报告：\n{Path(output_dir) / 'reports' / 'audit.json'}",
                parent=self.root,
            )

    def _on_cancelled(self) -> None:
        self._resume_gc()
        self._running = False
        self._set_busy(False)
        self._append_log("已取消。已生成的部分文件会保留，重新运行时默认跳过已有 PNG。")
        self.progress_status.configure(text="已取消")

    def _on_error(self, message: str, detail: str) -> None:
        self._resume_gc()
        self._running = False
        self._set_busy(False)
        self._append_log(f"处理失败：{message}")
        self._append_log(detail)
        self.progress_status.configure(text="处理失败")
        messagebox.showerror(
            "处理失败",
            f"{message}\n\n详细信息已写入运行日志。",
            parent=self.root,
        )

    def _open_output(self) -> None:
        target: Path | None = None
        raw = self.output_var.get().strip()
        if raw:
            target = Path(raw).expanduser()
        elif self._last_output_dir:
            target = Path(self._last_output_dir)
        elif self.game_var.get().strip():
            try:
                config = self._collect_config()
                target = resolve_output_dir(
                    config, normalize_game_dir(config.game_dir, config.data_dir)
                )
            except (ConfigError, Th06Error):
                target = None
        if target is None or not target.exists():
            messagebox.showinfo(
                "输出目录尚未生成",
                "输出目录尚不存在，请先点击“开始处理”。",
                parent=self.root,
            )
            return
        try:
            _open_in_file_manager(target)
        except OSError as error:
            messagebox.showerror("无法打开目录", str(error), parent=self.root)

    def _on_close(self) -> None:
        if self._running:
            confirmed = messagebox.askyesno(
                "任务正在运行",
                "资源处理仍在进行。确定要停止并退出吗？",
                icon="warning",
                default=messagebox.NO,
                parent=self.root,
            )
            if not confirmed:
                return
            self._cancel_event.set()
        self._save_current_config_silently()
        self.root.destroy()


def launch_gui(
    *,
    config_path: Path | str | None = None,
    game_dir: str | Path | None = None,
    smoke_test: bool = False,
) -> int:
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]
        except (AttributeError, OSError):
            pass
    try:
        root = tk.Tk()
    except tk.TclError as error:
        print(f"无法启动图形界面：{error}", file=sys.stderr)
        return 1
    # Keep the app instance alive for the whole mainloop.
    _app = ExtractorApp(root, config_path=Path(config_path) if config_path else None, game_dir=game_dir)
    if smoke_test:
        root.update_idletasks()
        root.update()
        root.destroy()
        return 0
    root.mainloop()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="TH06NC-Extractor", description="TH06 New Classic 资源提取器图形界面"
    )
    parser.add_argument("--config", type=Path, help="TOML 配置文件路径")
    parser.add_argument("--game", type=Path, help="启动时预填游戏目录")
    parser.add_argument("--smoke-test", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    return launch_gui(
        config_path=args.config, game_dir=args.game, smoke_test=args.smoke_test
    )


if __name__ == "__main__":
    raise SystemExit(main())
