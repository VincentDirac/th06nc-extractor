"""Diff widgets shared by the game-version and directory comparison dialogs."""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter import font as tkfont
from typing import Any

from PIL import Image, ImageDraw, ImageTk

from .errors import Th06Error
from .filediff import (
    TEXT_PREVIEW_LIMIT,
    DiffRow,
    change_block_starts,
    compare_directories,
    decode_text,
    diff_stats,
    first_difference_offset,
    format_byte_size,
    inline_diff_spans,
    text_diff_rows,
)
from .textures import decode_image_bytes
from .worker import pause_cyclic_gc, resume_cyclic_gc

BG = "#f1f5f9"
CARD = "#ffffff"
BORDER = "#dbe3ee"
TEXT = "#0f172a"
MUTED = "#64748b"
ACCENT = "#2563eb"
SUCCESS = "#15803d"
WARNING = "#b45309"
DANGER = "#b91c1c"

STATUS_LABELS = {
    "added": "新增",
    "removed": "移除",
    "changed": "变化",
    "same": "相同",
    "same_size": "大小相同",
    "error": "错误",
}

IMAGE_SUFFIXES = frozenset(
    {".dds", ".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".tif", ".tiff"}
)



def _sha256_bytes(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()


def _open_with_default_app(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def _open_folder(path: Path) -> None:
    target = path if path.is_dir() else path.parent
    _open_with_default_app(target)


def _looks_like_image(data: bytes) -> bool:
    if data[:4] == b"DDS ":
        return True
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return True
    if data.startswith(b"\xff\xd8\xff"):
        return True
    if data.startswith((b"GIF87a", b"GIF89a")):
        return True
    if data.startswith(b"BM"):
        return True
    return data[:4] == b"RIFF" and data[8:12] == b"WEBP"


def _make_compare_icon(size: int = 64) -> Image.Image:
    """Draw a small, modern-looking "compare two files" illustration."""
    scale = 4
    canvas = size * scale
    image = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse(
        [2 * scale, 2 * scale, canvas - 2 * scale, canvas - 2 * scale],
        fill="#eff6ff",
    )
    left = [15 * scale, 13 * scale, 35 * scale, 45 * scale]
    right = [27 * scale, 19 * scale, 47 * scale, 51 * scale]
    draw.rounded_rectangle(left, radius=4 * scale, fill="#ffffff", outline="#93c5fd", width=scale)
    draw.rounded_rectangle(right, radius=4 * scale, fill="#ffffff", outline="#2563eb", width=scale)
    for row in range(3):
        y = (21 + row * 6) * scale
        draw.line([20 * scale, y, 30 * scale, y], fill="#bfdbfe", width=scale * 2)
    for row in range(3):
        y = (28 + row * 6) * scale
        draw.line([32 * scale, y, 42 * scale, y], fill="#93c5fd", width=scale * 2)
    return image.resize((size, size), Image.Resampling.LANCZOS)


def _make_folder_icon(open_: bool, size: int = 16) -> Image.Image:
    """Draw a compact folder icon for directory-tree rows."""
    scale = 4
    canvas = size * scale
    image = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    s = scale
    draw.rounded_rectangle(
        [2 * s, 3 * s, 8 * s, 7 * s], radius=s, fill="#d97706"
    )
    draw.rounded_rectangle(
        [2 * s, 5 * s, 14 * s, 14 * s], radius=int(1.5 * s), fill="#d97706"
    )
    if open_:
        draw.rounded_rectangle(
            [3 * s, 6 * s, 13 * s, 12 * s], radius=s, fill="#fde68a"
        )
        draw.polygon(
            [(4.5 * s, 8 * s), (14.5 * s, 8 * s), (13 * s, 14 * s), (2.5 * s, 14 * s)],
            fill="#fbbf24",
        )
        draw.line(
            [(4.5 * s, 8 * s), (14.5 * s, 8 * s), (13 * s, 14 * s), (2.5 * s, 14 * s), (4.5 * s, 8 * s)],
            fill="#d97706",
            width=s,
        )
    else:
        draw.rounded_rectangle(
            [3 * s, 6 * s, 13 * s, 13 * s], radius=s, fill="#fbbf24"
        )
        draw.line([(3 * s, 8 * s), (13 * s, 8 * s)], fill="#f59e0b", width=s)
    return image.resize((size, size), Image.Resampling.LANCZOS)


def _make_file_icon(size: int = 16) -> Image.Image:
    """Draw a small document icon for file rows."""
    scale = 4
    canvas = size * scale
    image = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    s = scale
    draw.polygon(
        [(3 * s, 1.5 * s), (9.5 * s, 1.5 * s), (13 * s, 5 * s), (13 * s, 14.5 * s), (3 * s, 14.5 * s)],
        fill="#ffffff",
        outline="#94a3b8",
    )
    draw.polygon(
        [(9.5 * s, 1.5 * s), (9.5 * s, 5 * s), (13 * s, 5 * s)],
        fill="#e2e8f0",
        outline="#94a3b8",
    )
    for y in (8 * s, 11 * s):
        draw.line([(5 * s, y), (11 * s, y)], fill="#cbd5e1", width=s)
    return image.resize((size, size), Image.Resampling.LANCZOS)


class FileDiffWindow(tk.Toplevel):
    """Dedicated, maximizable window for inspecting one file/resource diff."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        title: str,
        font_family: str,
        mono_family: str,
    ) -> None:
        super().__init__(parent)
        self.title(f"文件对比 - {title}")
        self.configure(bg=BG)
        screen_width = self.winfo_screenwidth()
        screen_height = self.winfo_screenheight()
        width = min(1300, max(900, screen_width - 60))
        height = min(880, max(560, screen_height - 80))
        self.geometry(f"{width}x{height}")
        self.minsize(min(820, width), min(520, height))
        self.resizable(True, True)
        outer = tk.Frame(self, bg=BG)
        outer.pack(fill="both", expand=True, padx=10, pady=8)
        outer.grid_columnconfigure(0, weight=1)
        outer.grid_rowconfigure(0, weight=1)
        self.detail = DiffDetailPanel(
            outer, font_family=font_family, mono_family=mono_family
        )
        self.detail.grid(row=0, column=0, sticky="nsew")

    def show(self) -> None:
        self.update_idletasks()
        self.lift()
        self.focus_set()


class EmptyState(tk.Frame):
    """Centered empty/placeholder card used before any comparison result."""

    def __init__(self, parent: tk.Misc, *, font_family: str) -> None:
        super().__init__(parent, bg=CARD)
        self.font_family = font_family
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        self._icon_photo = ImageTk.PhotoImage(_make_compare_icon(64))
        content = tk.Frame(self, bg=CARD)
        content.grid(row=1, column=0)
        tk.Label(content, image=self._icon_photo, bg=CARD).pack()
        self.title_var = tk.StringVar()
        self.body_var = tk.StringVar()
        tk.Label(
            content,
            textvariable=self.title_var,
            bg=CARD,
            fg=TEXT,
            font=(font_family, 12, "bold"),
        ).pack(pady=(10, 4))
        tk.Label(
            content,
            textvariable=self.body_var,
            bg=CARD,
            fg=MUTED,
            font=(font_family, 9),
            justify="center",
            wraplength=520,
        ).pack()

    def set_state(self, title: str, body: str) -> None:
        self.title_var.set(title)
        self.body_var.set(body)


class SideBySideTextDiff(tk.Frame):
    """Two synchronised text panes with line numbers and change colours."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        font_family: str,
        mono_family: str,
        old_title: str = "左侧 / 旧",
        new_title: str = "右侧 / 新",
        old_meta: str = "",
        new_meta: str = "",
    ) -> None:
        super().__init__(parent, bg=CARD)
        self.font_family = font_family
        self.mono = tkfont.Font(family=mono_family, size=9)
        self.rows: list[DiffRow] = []
        self.change_starts: list[int] = []
        self.summary_text = ""
        self._change_index = -1
        self._sash_ratio = 0.5
        self._paned_width = 0
        self._sash_after: str | None = None

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self.paned = tk.PanedWindow(
            self,
            orient="horizontal",
            bg=BORDER,
            bd=0,
            sashwidth=4,
            sashrelief="flat",
            showhandle=False,
        )
        self.paned.grid(row=0, column=0, sticky="nsew")

        self._vbar = ttk.Scrollbar(self, orient="vertical", command=self._yview)
        self._vbar.grid(row=0, column=1, sticky="ns")

        (
            left_pane,
            self.old_title_label,
            self.old_meta_label,
            self.left_gutter,
            self.left_content,
        ) = self._make_pane(self.paned)
        (
            right_pane,
            self.new_title_label,
            self.new_meta_label,
            self.right_gutter,
            self.right_content,
        ) = self._make_pane(self.paned)
        self.paned.add(left_pane, minsize=220, stretch="always")
        self.paned.add(right_pane, minsize=220, stretch="always")
        # tk.PanedWindow does not reliably grow both panes to fill the widget
        # after the window is enlarged/maximized on every Tk/DPI combination,
        # which leaves an empty strip on the right.  Place the sash ourselves
        # whenever the paned width changes and keep the 50/50 split.
        self.paned.bind("<Configure>", self._on_paned_configure)
        self.paned.bind("<ButtonRelease-1>", self._on_sash_released)
        self.old_title_label.configure(text=old_title)
        self.old_meta_label.configure(text=old_meta)
        self.new_title_label.configure(text=new_title)
        self.new_meta_label.configure(text=new_meta)

        self._texts = (
            self.left_gutter,
            self.left_content,
            self.right_gutter,
            self.right_content,
        )
        for widget in self._texts:
            widget.configure(yscrollcommand=self._on_yscroll)
            widget.bind("<MouseWheel>", self._on_mousewheel)
            widget.bind("<Button-4>", self._on_mousewheel)
            widget.bind("<Button-5>", self._on_mousewheel)
            widget.bind("<Shift-MouseWheel>", self._on_shift_mousewheel)

        self.left_content.tag_configure("del", background="#fee2e2")
        self.right_content.tag_configure("add", background="#dcfce7")
        self.left_content.tag_configure(
            "del-inline", background="#fca5a5", foreground="#7f1d1d"
        )
        self.right_content.tag_configure(
            "add-inline", background="#86efac", foreground="#14532d"
        )
        self.left_content.tag_configure("gap", background="#f1f5f9")
        self.right_content.tag_configure("gap", background="#f1f5f9")
        self.left_content.tag_raise("del-inline")
        self.right_content.tag_raise("add-inline")
        self.left_gutter.tag_configure("current", background="#fde68a")
        self.right_gutter.tag_configure("current", background="#fde68a")

    def _on_paned_configure(self, event: tk.Event) -> None:
        width = int(getattr(event, "width", 0) or 0)
        if width <= 0 or width == self._paned_width:
            return
        if self._paned_width > 0:
            try:
                sash = self.paned.sash_coord(0)[0]
                self._sash_ratio = min(0.85, max(0.15, sash / self._paned_width))
            except tk.TclError:
                pass
        self._paned_width = width
        if self._sash_after is not None:
            try:
                self.after_cancel(self._sash_after)
            except tk.TclError:
                pass
        self._sash_after = self.after_idle(self._apply_sash)

    def _on_sash_released(self, _event: tk.Event) -> None:
        try:
            width = self.paned.winfo_width()
            if width > 0:
                sash = self.paned.sash_coord(0)[0]
                self._sash_ratio = min(0.85, max(0.15, sash / width))
        except tk.TclError:
            pass

    def _apply_sash(self) -> None:
        self._sash_after = None
        try:
            if not self.paned.winfo_exists():
                return
            width = self.paned.winfo_width()
            if width <= 0:
                return
            position = int(width * self._sash_ratio)
            position = max(140, min(width - 140, position))
            self.paned.sash_place(0, position, 0)
        except tk.TclError:
            pass

    def _make_pane(self, parent: tk.Misc):
        pane = tk.Frame(parent, bg=CARD)
        pane.grid_columnconfigure(1, weight=1)
        pane.grid_rowconfigure(1, weight=1)

        header = tk.Frame(pane, bg="#f8fafc", padx=8, pady=4)
        header.grid(row=0, column=0, columnspan=2, sticky="ew")
        title_label = tk.Label(
            header,
            bg="#f8fafc",
            fg=TEXT,
            font=(self.font_family, 9, "bold"),
            anchor="w",
        )
        title_label.pack(side="left")
        meta_label = tk.Label(
            header,
            bg="#f8fafc",
            fg=MUTED,
            font=(self.font_family, 8),
            anchor="w",
        )
        meta_label.pack(side="left", padx=(8, 0))

        tab_width = max(8, self.mono.measure("    "))
        gutter = tk.Text(
            pane,
            width=6,
            padx=4,
            pady=4,
            wrap="none",
            bg="#f8fafc",
            fg="#94a3b8",
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
            font=self.mono,
            state="disabled",
            cursor="arrow",
            takefocus=0,
        )
        gutter.grid(row=1, column=0, sticky="ns")
        content = tk.Text(
            pane,
            width=36,
            height=18,
            padx=6,
            pady=4,
            wrap="none",
            bg="#ffffff",
            fg=TEXT,
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
            font=self.mono,
            tabs=(tab_width,),
            state="disabled",
        )
        content.grid(row=1, column=1, sticky="nsew")
        hbar = ttk.Scrollbar(pane, orient="horizontal", command=content.xview)
        hbar.grid(row=2, column=1, sticky="ew")
        content.configure(xscrollcommand=hbar.set)
        return pane, title_label, meta_label, gutter, content

    # ------------------------------------------------------------------ layout
    @staticmethod
    def _fill(widget: tk.Text, lines: list[str]) -> None:
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        if lines:
            widget.insert("1.0", "\n".join(lines))
        widget.configure(state="disabled")

    @staticmethod
    def _apply_tag_runs(
        widget: tk.Text, rows: list[DiffRow], chooser: Callable[[DiffRow], str | None]
    ) -> None:
        run_tag: str | None = None
        run_start = 0
        total = len(rows)
        for index, row in enumerate(rows, start=1):
            tag = chooser(row)
            if tag != run_tag:
                if run_tag is not None:
                    widget.tag_add(run_tag, f"{run_start}.0", f"{index - 1}.end")
                run_tag = tag
                run_start = index
        if run_tag is not None and total:
            widget.tag_add(run_tag, f"{run_start}.0", f"{total}.end")

    def set_texts(
        self,
        old_text: str,
        new_text: str,
        *,
        rows: list[DiffRow] | None = None,
        change_starts: list[int] | None = None,
    ) -> None:
        self.rows = rows if rows is not None else text_diff_rows(old_text, new_text)
        self.change_starts = (
            change_starts if change_starts is not None else change_block_starts(self.rows)
        )
        self._change_index = -1

        old_numbers = [
            str(row.old_no) if row.old_no is not None else "" for row in self.rows
        ]
        new_numbers = [
            str(row.new_no) if row.new_no is not None else "" for row in self.rows
        ]
        old_lines = [row.old_text for row in self.rows]
        new_lines = [row.new_text for row in self.rows]

        self._fill(self.left_gutter, old_numbers)
        self._fill(self.left_content, old_lines)
        self._fill(self.right_gutter, new_numbers)
        self._fill(self.right_content, new_lines)

        self._apply_tag_runs(
            self.left_content,
            self.rows,
            lambda row: "del" if row.tag in {"delete", "replace"} else ("gap" if row.tag == "insert" else None),
        )
        self._apply_tag_runs(
            self.right_content,
            self.rows,
            lambda row: "add" if row.tag in {"insert", "replace"} else ("gap" if row.tag == "delete" else None),
        )
        self._apply_inline_highlights()

        stats = diff_stats(self.rows)
        blocks = len(self.change_starts)
        if blocks:
            self.summary_text = (
                f"{len(self.rows)} 行 · {blocks} 处差异"
                f"（+{stats['insert']} 行 / -{stats['delete']} 行 / ±{stats['replace']} 行）"
            )
        else:
            self.summary_text = f"{len(self.rows)} 行 · 内容一致"

    def _apply_inline_highlights(self) -> None:
        """Highlight the changed character runs inside replaced lines."""
        for line_number, row in enumerate(self.rows, start=1):
            if row.tag != "replace":
                continue
            old_spans, new_spans = inline_diff_spans(row.old_text, row.new_text)
            for start, end in old_spans:
                self.left_content.tag_add(
                    "del-inline", f"{line_number}.{start}", f"{line_number}.{end}"
                )
            for start, end in new_spans:
                self.right_content.tag_add(
                    "add-inline", f"{line_number}.{start}", f"{line_number}.{end}"
                )

    # --------------------------------------------------------------- scrolling
    def _yview(self, *args: object) -> None:
        for widget in self._texts:
            widget.yview(*args)

    def _on_yscroll(self, first: float, last: float) -> None:
        self._vbar.set(first, last)

    def _scroll_units(self, units: int) -> None:
        for widget in self._texts:
            widget.yview_scroll(units, "units")

    def _scroll_x(self, units: int) -> None:
        for widget in (self.left_content, self.right_content):
            widget.xview_scroll(units, "units")

    def _on_mousewheel(self, event: tk.Event) -> str:
        if getattr(event, "num", None) == 4:
            units = -3
        elif getattr(event, "num", None) == 5:
            units = 3
        else:
            delta = int(getattr(event, "delta", 0) or 0)
            if delta == 0:
                return "break"
            units = -int(delta / 120) * 3
            if units == 0:
                units = -3 if delta > 0 else 3
        self._scroll_units(units)
        return "break"

    def _on_shift_mousewheel(self, event: tk.Event) -> str:
        delta = int(getattr(event, "delta", 0) or 0)
        if delta:
            self._scroll_x(-int(delta / 120) * 4)
        return "break"

    # -------------------------------------------------------------- navigation
    def jump_next(self) -> int | None:
        if not self.change_starts:
            return None
        self._change_index = (self._change_index + 1) % len(self.change_starts)
        return self._jump()

    def jump_prev(self) -> int | None:
        if not self.change_starts:
            return None
        if self._change_index < 0:
            self._change_index = len(self.change_starts) - 1
        else:
            self._change_index = (self._change_index - 1) % len(self.change_starts)
        return self._jump()

    def _jump(self) -> int:
        line = self.change_starts[self._change_index]
        for gutter in (self.left_gutter, self.right_gutter):
            gutter.tag_remove("current", "1.0", "end")
            gutter.tag_add("current", f"{line}.0", f"{line}.end")
        self.left_content.see(f"{line}.0")
        top = self.left_content.yview()[0]
        for widget in self._texts:
            widget.yview_moveto(top)
        return line


class DiffDetailPanel(tk.Frame):
    """Detail pane showing text diff, image preview, or metadata for one item."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        font_family: str,
        mono_family: str,
    ) -> None:
        super().__init__(parent, bg=CARD)
        self.font_family = font_family
        self.mono_family = mono_family
        self._images: list[ImageTk.PhotoImage] = []
        self._text_diff: SideBySideTextDiff | None = None
        self._generation = 0
        self._handlers: dict[str, Callable[[], None] | None] = {
            "left": None,
            "right": None,
            "location": None,
        }
        self._popout_handler: Callable[[], None] | None = None

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        header = tk.Frame(self, bg=CARD, padx=10, pady=6)
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(0, weight=1)
        self.title_var = tk.StringVar(value="请选择一个文件查看差异")
        self.meta_var = tk.StringVar(value="")
        tk.Label(
            header,
            textvariable=self.title_var,
            bg=CARD,
            fg=TEXT,
            font=(font_family, 11, "bold"),
            anchor="w",
            justify="left",
        ).grid(row=0, column=0, sticky="w")
        tk.Label(
            header,
            textvariable=self.meta_var,
            bg=CARD,
            fg=MUTED,
            font=(font_family, 8),
            anchor="w",
            justify="left",
            wraplength=760,
        ).grid(row=1, column=0, sticky="w", pady=(2, 0))

        toolbar = tk.Frame(self, bg=CARD, padx=10, pady=4)
        toolbar.grid(row=1, column=0, sticky="ew")
        toolbar.columnconfigure(2, weight=1)
        self.prev_button = ttk.Button(
            toolbar, text="上一处", style="Tool.TButton", command=self._prev
        )
        self.prev_button.grid(row=0, column=0)
        self.next_button = ttk.Button(
            toolbar, text="下一处", style="Tool.TButton", command=self._next
        )
        self.next_button.grid(row=0, column=1, padx=(2, 0))
        self.open_left_button = ttk.Button(
            toolbar,
            text="用默认应用打开左侧",
            style="Tool.TButton",
            command=self._open_left,
        )
        self.open_left_button.grid(row=0, column=3)
        self.open_right_button = ttk.Button(
            toolbar,
            text="用默认应用打开右侧",
            style="Tool.TButton",
            command=self._open_right,
        )
        self.open_right_button.grid(row=0, column=4, padx=(2, 0))
        self.open_location_button = ttk.Button(
            toolbar,
            text="打开所在位置",
            style="Tool.TButton",
            command=self._open_location,
        )
        self.open_location_button.grid(row=0, column=5, padx=(2, 0))
        self.popout_button = ttk.Button(
            toolbar,
            text="独立窗口",
            style="Tool.TButton",
            command=self._popout,
        )
        self.popout_button.grid(row=0, column=6, padx=(2, 0))
        self.popout_button.state(["disabled"])

        self.body = tk.Frame(self, bg=CARD)
        self.body.grid(row=2, column=0, sticky="nsew", padx=8, pady=(0, 8))
        self.body.grid_columnconfigure(0, weight=1)
        self.body.grid_rowconfigure(0, weight=1)
        self._set_handlers(None, None, None)
        self._disable_nav()

    # -------------------------------------------------------------- primitives
    def _clear_body(self) -> None:
        # Invalidates any background diff whose result has not been shown yet.
        self._generation += 1
        for child in self.body.winfo_children():
            child.destroy()
        # show_image_pair enables a second column; reset it so single-column
        # views (text diff, messages) don't leave an empty weighted column.
        self.body.grid_columnconfigure(0, weight=1)
        self.body.grid_columnconfigure(1, weight=0)
        self._text_diff = None
        self._images = []

    def _set_handlers(
        self,
        left: Callable[[], None] | None,
        right: Callable[[], None] | None,
        location: Callable[[], None] | None,
    ) -> None:
        self._handlers = {"left": left, "right": right, "location": location}
        for key, button in (
            ("left", self.open_left_button),
            ("right", self.open_right_button),
            ("location", self.open_location_button),
        ):
            callback = self._handlers[key]
            if callback is None:
                button.configure(command="")
                button.state(["disabled"])
            else:
                button.configure(command=callback)
                button.state(["!disabled"])

    def _disable_nav(self) -> None:
        for button in (self.prev_button, self.next_button):
            button.configure(command="")
            button.state(["disabled"])

    def _enable_nav(self) -> None:
        if self._text_diff is not None and self._text_diff.change_starts:
            self.prev_button.configure(command=self._prev)
            self.next_button.configure(command=self._next)
            self.prev_button.state(["!disabled"])
            self.next_button.state(["!disabled"])
        else:
            self._disable_nav()

    def _prev(self) -> None:
        if self._text_diff is not None:
            self._text_diff.jump_prev()

    def _next(self) -> None:
        if self._text_diff is not None:
            self._text_diff.jump_next()

    def _open_left(self) -> None:
        callback = self._handlers.get("left")
        if callback is not None:
            callback()

    def _open_right(self) -> None:
        callback = self._handlers.get("right")
        if callback is not None:
            callback()

    def _open_location(self) -> None:
        callback = self._handlers.get("location")
        if callback is not None:
            callback()

    def set_popout(self, callback: Callable[[], None] | None) -> None:
        self._popout_handler = callback
        if callback is None:
            self.popout_button.configure(command="")
            self.popout_button.state(["disabled"])
        else:
            self.popout_button.configure(command=self._popout)
            self.popout_button.state(["!disabled"])

    def _popout(self) -> None:
        if self._popout_handler is not None:
            self._popout_handler()

    # ------------------------------------------------------------------ public
    def show_message(
        self,
        title: str,
        message: str,
        *,
        meta: str = "",
        open_left: Callable[[], None] | None = None,
        open_right: Callable[[], None] | None = None,
        open_location: Callable[[], None] | None = None,
    ) -> None:
        self._clear_body()
        self._disable_nav()
        self._set_handlers(open_left, open_right, open_location)
        self.title_var.set(title)
        self.meta_var.set(meta)
        frame = tk.Frame(self.body, bg="#f8fafc")
        frame.grid(row=0, column=0, sticky="nsew")
        frame.grid_columnconfigure(0, weight=1)
        frame.grid_rowconfigure(0, weight=1)
        text = tk.Text(
            frame,
            wrap="word",
            bg="#f8fafc",
            fg=TEXT,
            relief="flat",
            borderwidth=0,
            padx=10,
            pady=8,
            font=(self.mono_family, 9),
            state="normal",
        )
        text.insert("1.0", message)
        text.configure(state="disabled")
        text.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=text.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        text.configure(yscrollcommand=scrollbar.set)
        self._message_text = text

    def show_text_diff(
        self,
        title: str,
        old_text: str | None,
        new_text: str | None,
        *,
        old_title: str = "左侧 / 旧",
        new_title: str = "右侧 / 新",
        old_meta: str = "",
        new_meta: str = "",
        meta: str = "",
        open_left: Callable[[], None] | None = None,
        open_right: Callable[[], None] | None = None,
        open_location: Callable[[], None] | None = None,
    ) -> SideBySideTextDiff:
        old_value = old_text or ""
        new_value = new_text or ""
        rows = text_diff_rows(old_value, new_value)
        return self._display_text_diff(
            title,
            old_value,
            new_value,
            rows,
            change_block_starts(rows),
            old_title=old_title,
            new_title=new_title,
            old_meta=old_meta,
            new_meta=new_meta,
            meta=meta,
            open_left=open_left,
            open_right=open_right,
            open_location=open_location,
        )

    def _display_text_diff(
        self,
        title: str,
        old_text: str,
        new_text: str,
        rows: list[DiffRow],
        change_starts: list[int] | None,
        *,
        old_title: str,
        new_title: str,
        old_meta: str,
        new_meta: str,
        meta: str,
        open_left: Callable[[], None] | None,
        open_right: Callable[[], None] | None,
        open_location: Callable[[], None] | None,
    ) -> SideBySideTextDiff:
        self._clear_body()
        self._set_handlers(open_left, open_right, open_location)
        widget = SideBySideTextDiff(
            self.body,
            font_family=self.font_family,
            mono_family=self.mono_family,
            old_title=old_title,
            new_title=new_title,
            old_meta=old_meta,
            new_meta=new_meta,
        )
        widget.grid(row=0, column=0, sticky="nsew")
        widget.set_texts(
            old_text, new_text, rows=rows, change_starts=change_starts
        )
        self._text_diff = widget
        self.title_var.set(title)
        self.meta_var.set("\n".join(part for part in (meta, widget.summary_text) if part))
        self._enable_nav()
        if widget.change_starts:
            widget.jump_next()
            self.after_idle(
                lambda w=widget: w._jump()
                if w.winfo_exists() and w.change_starts
                else None
            )
        return widget

    def show_image_pair(
        self,
        title: str,
        old_image: Image.Image | None,
        new_image: Image.Image | None,
        *,
        old_title: str = "左侧 / 旧",
        new_title: str = "右侧 / 新",
        old_meta: str = "",
        new_meta: str = "",
        meta: str = "",
        open_left: Callable[[], None] | None = None,
        open_right: Callable[[], None] | None = None,
        open_location: Callable[[], None] | None = None,
    ) -> None:
        self._clear_body()
        self._disable_nav()
        self._set_handlers(open_left, open_right, open_location)
        self.title_var.set(title)
        self.meta_var.set(meta)

        self.body.grid_columnconfigure(0, weight=1)
        self.body.grid_columnconfigure(1, weight=1)
        for column, (side_title, image, side_meta) in enumerate(
            (
                (old_title, old_image, old_meta),
                (new_title, new_image, new_meta),
            )
        ):
            panel = tk.Frame(self.body, bg=CARD)
            panel.grid(row=0, column=column, sticky="nsew", padx=(0, 4) if column == 0 else (4, 0))
            panel.grid_columnconfigure(0, weight=1)
            header = tk.Frame(panel, bg="#f8fafc", padx=8, pady=4)
            header.grid(row=0, column=0, sticky="ew")
            tk.Label(
                header,
                text=side_title,
                bg="#f8fafc",
                fg=TEXT,
                font=(self.font_family, 9, "bold"),
                anchor="w",
            ).pack(side="left")
            if side_meta:
                tk.Label(
                    header,
                    text=side_meta,
                    bg="#f8fafc",
                    fg=MUTED,
                    font=(self.font_family, 8),
                    anchor="w",
                ).pack(side="left", padx=(8, 0))
            area = tk.Label(
                panel,
                bg="#f8fafc",
                fg=MUTED,
                font=(self.font_family, 9),
                anchor="center",
                justify="center",
                padx=8,
                pady=8,
            )
            area.grid(row=1, column=0, sticky="nsew")
            panel.grid_rowconfigure(1, weight=1)
            if image is None:
                area.configure(text="（该版本没有此文件）", width=30, height=12)
            else:
                preview = image.copy()
                preview.thumbnail((420, 320), Image.Resampling.LANCZOS)
                photo = ImageTk.PhotoImage(preview)
                self._images.append(photo)
                area.configure(image=photo, text="")


class DirectoryDiffDialog(tk.Toplevel):
    """Compare two directories and inspect one file at a time line by line."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        initial_old: str = "",
        initial_new: str = "",
    ) -> None:
        super().__init__(parent)
        self.title("目录对比")
        self.configure(bg=BG)
        screen_width = self.winfo_screenwidth()
        screen_height = self.winfo_screenheight()
        width = min(1380, max(960, screen_width - 60))
        height = min(900, max(620, screen_height - 80))
        self.geometry(f"{width}x{height}")
        self.minsize(min(900, width), min(600, height))
        self.resizable(True, True)

        self.font_family = _pick_font_family(self)
        self.mono_family = _pick_mono_family(self)
        self._queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._running = False
        self._report: dict[str, Any] | None = None
        self._all_rows: list[dict[str, Any]] = []
        self._rows_by_iid: dict[str, dict[str, Any]] = {}
        self._folder_paths: dict[str, str] = {}
        self._folder_summaries: dict[str, dict[str, int]] = {}
        self._folder_iids: list[str] = []
        self._folder_open: dict[str, bool] = {}
        self._shown_iid: str | None = None
        self._select_after: str | None = None
        self._gc_paused = False
        self._current_row: dict[str, Any] | None = None
        self._folder_icon_closed = ImageTk.PhotoImage(_make_folder_icon(False))
        self._folder_icon_open = ImageTk.PhotoImage(_make_folder_icon(True))
        self._file_icon = ImageTk.PhotoImage(_make_file_icon())

        self.old_var = tk.StringVar(value=initial_old)
        self.new_var = tk.StringVar(value=initial_new)
        self.include_var = tk.StringVar()
        self.status_var = tk.StringVar(value="选择两个目录后点击“开始对比”")
        self.metadata_only_var = tk.BooleanVar(value=False)
        self.show_same_var = tk.BooleanVar(value=False)

        self._form_entries: list[tuple[ttk.Widget, str]] = []
        self._build()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build(self) -> None:
        outer = ttk.Frame(self, style="Root.TFrame", padding=(14, 10, 14, 12))
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(3, weight=1)

        heading = ttk.Frame(outer, style="Root.TFrame")
        heading.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        heading.columnconfigure(0, weight=1)
        tk.Label(
            heading,
            text="目录对比",
            bg=BG,
            fg=TEXT,
            font=(self.font_family, 13, "bold"),
        ).grid(row=0, column=0, sticky="w")
        self.collapse_button = ttk.Button(
            heading,
            text="收起设置",
            style="Tool.TButton",
            command=self._toggle_settings,
        )
        self.collapse_button.grid(row=0, column=1, sticky="e")
        self._settings_collapsed = False
        tk.Label(
            heading,
            text="逐文件比较两个目录（例如两个版本解包 / 解码后的输出）。结果按文件夹树展开，点击文件即可并排逐行查看文本差异并高亮具体改动的字符；图片可预览并用系统默认应用打开。",
            bg=BG,
            fg=MUTED,
            font=(self.font_family, 9),
            justify="left",
            wraplength=1120,
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 0))

        self.form_card = ttk.Frame(outer, style="Card.TFrame", padding=(12, 8))
        self.form_card.grid(row=1, column=0, sticky="ew")
        form = self.form_card
        form.columnconfigure(1, weight=1)

        def add_dir_row(row: int, label: str, var: tk.StringVar, browse) -> None:
            ttk.Label(form, text=label, style="Card.TLabel").grid(
                row=row, column=0, sticky="w", padx=(0, 10), pady=2
            )
            entry = ttk.Entry(form, textvariable=var)
            entry.grid(row=row, column=1, sticky="ew", pady=2)
            button = ttk.Button(
                form, text="浏览…", style="Secondary.TButton", command=browse
            )
            button.grid(row=row, column=2, sticky="e", padx=(8, 0), pady=2)
            self._form_entries.extend([(entry, "entry"), (button, "button")])

        add_dir_row(0, "左侧目录（旧）", self.old_var, self._browse_old)
        add_dir_row(1, "右侧目录（新）", self.new_var, self._browse_new)

        ttk.Label(form, text="筛选", style="Card.TLabel").grid(
            row=2, column=0, sticky="w", padx=(0, 10), pady=2
        )
        include_entry = ttk.Entry(form, textvariable=self.include_var)
        include_entry.grid(row=2, column=1, columnspan=2, sticky="ew", pady=2)
        self._form_entries.append((include_entry, "entry"))
        ttk.Label(
            form,
            text="留空比较全部；支持 *.json,*.csv、localization_*、!*.dds 等通配符。",
            style="Hint.TLabel",
            justify="left",
        ).grid(row=3, column=0, columnspan=3, sticky="w", pady=(1, 0))

        self.metadata_check = ttk.Checkbutton(
            form,
            text="仅比较名称和大小（更快）",
            variable=self.metadata_only_var,
            style="Card.TCheckbutton",
        )
        self.metadata_check.grid(row=4, column=0, columnspan=2, sticky="w", pady=(4, 0))

        actions = ttk.Frame(outer, style="Root.TFrame")
        actions.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        actions.columnconfigure(0, weight=1)
        tk.Label(
            actions,
            textvariable=self.status_var,
            bg=BG,
            fg=MUTED,
            font=(self.font_family, 9),
            wraplength=700,
            justify="left",
        ).grid(row=0, column=0, sticky="w")
        self.save_button = ttk.Button(
            actions,
            text="保存报告…",
            style="Secondary.TButton",
            command=self._save_report,
        )
        self.save_button.grid(row=0, column=1, padx=(8, 0))
        self.save_button.state(["disabled"])
        self.start_button = ttk.Button(
            actions,
            text="开始对比",
            style="Accent.TButton",
            command=self._start_compare,
        )
        self.start_button.grid(row=0, column=2, padx=(8, 0))

        self.result_host = tk.Frame(outer, bg=BG)
        self.result_host.grid(row=3, column=0, sticky="nsew", pady=(6, 0))
        self.result_host.grid_columnconfigure(0, weight=1)
        self.result_host.grid_rowconfigure(0, weight=1)

        self.empty_card = ttk.Frame(
            self.result_host, style="Card.TFrame", padding=(12, 12)
        )
        self.empty_card.grid(row=0, column=0, sticky="nsew")
        self.empty_state = EmptyState(self.empty_card, font_family=self.font_family)
        self.empty_state.pack(fill="both", expand=True)

        self.result_card = ttk.Frame(self.result_host, style="Card.TFrame", padding=8)
        self.result_card.grid(row=0, column=0, sticky="nsew")
        self.result_card.grid_remove()
        self.result_card.columnconfigure(0, weight=1)
        self.result_card.rowconfigure(1, weight=1)

        summary_bar = tk.Frame(self.result_card, bg=CARD)
        summary_bar.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        summary_bar.columnconfigure(0, weight=1)
        self.summary_var = tk.StringVar(value="尚未对比")
        tk.Label(
            summary_bar,
            textvariable=self.summary_var,
            bg=CARD,
            fg=TEXT,
            font=(self.font_family, 9, "bold"),
            anchor="w",
            justify="left",
        ).grid(row=0, column=0, sticky="w")
        self.expand_all_button = ttk.Button(
            summary_bar,
            text="全部展开",
            style="Tool.TButton",
            command=self._expand_all,
        )
        self.expand_all_button.grid(row=0, column=1, padx=(8, 0))
        self.collapse_all_button = ttk.Button(
            summary_bar,
            text="全部收起",
            style="Tool.TButton",
            command=self._collapse_all,
        )
        self.collapse_all_button.grid(row=0, column=2, padx=(2, 0))
        self.show_same_check = ttk.Checkbutton(
            summary_bar,
            text="显示相同文件",
            variable=self.show_same_var,
            style="Card.TCheckbutton",
            command=self._on_toggle_same,
        )
        self.show_same_check.grid(row=0, column=3, sticky="e", padx=(10, 0))

        paned = tk.PanedWindow(
            self.result_card,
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
            columns=("status", "old", "new"),
            show="tree headings",
            selectmode="browse",
        )
        self.tree.heading("#0", text="名称 / 文件夹树", anchor="w")
        self.tree.heading("status", text="状态")
        self.tree.heading("old", text="旧大小")
        self.tree.heading("new", text="新大小")
        self.tree.column("#0", width=200, minwidth=130, stretch=True)
        self.tree.column("status", width=56, minwidth=50, stretch=False, anchor="center")
        self.tree.column("old", width=68, minwidth=56, stretch=False, anchor="e")
        self.tree.column("new", width=68, minwidth=56, stretch=False, anchor="e")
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
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Double-1>", self._on_tree_double_click)
        self.tree.bind("<<TreeviewOpen>>", self._on_treeview_open)
        self.tree.bind("<<TreeviewClose>>", self._on_treeview_close)

        self.detail = DiffDetailPanel(
            paned, font_family=self.font_family, mono_family=self.mono_family
        )
        self.detail.set_popout(self._open_current_in_window)
        paned.add(list_frame, minsize=340, stretch="never", width=440)
        paned.add(self.detail, minsize=480, stretch="always")
        self._set_empty(
            "还没有对比内容",
            "选择左右两个目录后点击“开始对比”。\n\n"
            "结果会按文件夹树列在左侧，点击 CSV / JSON / 代码文件可并排逐行查看差异，\n"
            "行内具体改动的字符会进一步高亮；图片（含 DDS）可预览并用系统默认应用打开。",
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

    # ----------------------------------------------------------------- browse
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

    def _browse_old(self) -> None:
        self._browse_dir(self.old_var, "选择左侧（旧）目录")

    def _browse_new(self) -> None:
        self._browse_dir(self.new_var, "选择右侧（新）目录")

    # -------------------------------------------------------------- execution
    def _set_busy(self, busy: bool) -> None:
        self._running = busy
        for widget, _kind in self._form_entries:
            if busy:
                widget.state(["disabled"])
            else:
                widget.state(["!disabled"])
        for widget in (self.metadata_check, self.show_same_check):
            if busy:
                widget.state(["disabled"])
            else:
                widget.state(["!disabled"])
        if busy:
            self.start_button.state(["disabled"])
        else:
            self.start_button.state(["!disabled"])

    def _start_compare(self) -> None:
        if self._running:
            return
        old_raw = self.old_var.get().strip()
        new_raw = self.new_var.get().strip()
        for label, raw in (("左侧目录", old_raw), ("右侧目录", new_raw)):
            if not raw:
                messagebox.showwarning("缺少目录", f"请选择{label}。", parent=self)
                return
            if not Path(raw).expanduser().is_dir():
                messagebox.showwarning(
                    "目录不存在", f"{label}不存在：\n{raw}", parent=self
                )
                return
        patterns = [
            item.strip()
            for item in self.include_var.get().replace(";", ",").split(",")
            if item.strip()
        ]
        metadata_only = bool(self.metadata_only_var.get())
        self._report = None
        self._shown_iid = None
        self.save_button.state(["disabled"])
        self._set_empty(
            "正在对比…",
            "正在读取两侧目录并比较文件，请稍候。\n进度会显示在窗口上方状态栏中。",
        )
        self.status_var.set("准备对比…")
        self._set_busy(True)
        self._queue = queue.Queue()

        def worker() -> None:
            try:
                report = compare_directories(
                    old_raw,
                    new_raw,
                    include_patterns=patterns,
                    metadata_only=metadata_only,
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

    def _finish_error(self, message: str) -> None:
        self._resume_gc()
        self._set_busy(False)
        self.status_var.set("对比失败")
        self._set_empty(
            "对比失败",
            message
            + "\n\n请检查目录路径与访问权限后重试。",
        )
        messagebox.showerror("对比失败", message, parent=self)

    def _render_report(self, report: dict[str, Any]) -> None:
        self._finish(report)

    def _finish(self, report: dict[str, Any]) -> None:
        self._resume_gc()
        self._report = report
        self._shown_iid = None
        summary = report.get("summary", {})
        mode = "仅元数据" if report.get("mode") == "metadata" else "内容哈希"
        total = summary.get("total_files", 0)
        self.summary_var.set(
            f"{mode}：新增 {summary.get('files_added', 0)} / 移除 {summary.get('files_removed', 0)} / "
            f"变化 {summary.get('files_changed', 0)} / 相同 {summary.get('files_same', 0)}"
            + (
                f"（同大小待确认 {summary.get('files_same_size', 0)}）"
                if report.get("mode") == "metadata"
                else ""
            )
            + f" · 共 {total} 个文件"
        )
        self.status_var.set("对比完成")
        self.empty_card.grid_remove()
        self.result_card.grid()
        self._all_rows = []
        old_root = Path(report["old"]["directory"])
        new_root = Path(report["new"]["directory"])
        for item in report.get("files", []):
            row = dict(item)
            relative = str(item.get("path", ""))
            old_path = old_root / relative
            new_path = new_root / relative
            row["_old_path"] = str(old_path) if old_path.is_file() else None
            row["_new_path"] = str(new_path) if new_path.is_file() else None
            self._all_rows.append(row)
        self._populate_tree(select_first=True)
        self._set_busy(False)
        self.save_button.state(["!disabled"])

    def _visible_rows(self) -> list[dict[str, Any]]:
        if self.show_same_var.get():
            return list(self._all_rows)
        return [
            row
            for row in self._all_rows
            if row.get("status") not in {"same", "same_size"}
        ]

    @staticmethod
    def _new_tree_node() -> dict[str, Any]:
        return {"dirs": {}, "files": [], "statuses": set(), "counts": {}}

    @staticmethod
    def _folder_status(statuses: set[str]) -> str:
        if not statuses or statuses <= {"same", "same_size"}:
            return "same"
        if statuses <= {"added"}:
            return "added"
        if statuses <= {"removed"}:
            return "removed"
        return "changed"

    @staticmethod
    def _count_status(counts: dict[str, int], status: str) -> None:
        counts["total"] += 1
        if status == "added":
            counts["added"] += 1
        elif status == "removed":
            counts["removed"] += 1
        elif status in {"same", "same_size"}:
            counts["same"] += 1
        else:
            counts["changed"] += 1

    def _populate_tree(self, *, select_first: bool) -> None:
        previous_path: str | None = None
        if self.tree.selection():
            old_iid = self.tree.selection()[0]
            previous_path = self._rows_by_iid.get(old_iid, {}).get(
                "path"
            ) or self._folder_paths.get(old_iid)
        existing = self.tree.get_children()
        if existing:
            self.tree.delete(*existing)
        self._rows_by_iid = {}
        self._folder_paths = {}
        self._folder_summaries = {}
        self._folder_iids = []
        visible = self._visible_rows()
        if not visible:
            self._shown_iid = None
            self._current_row = None
            self.detail.set_popout(None)
            if self._report is not None:
                if self._all_rows:
                    self.detail.show_message(
                        "没有需要显示的文件",
                        "当前筛选下没有新增 / 移除 / 变化的文件。\n"
                        "勾选“显示相同文件”可以查看全部文件。",
                    )
                else:
                    self.detail.show_message(
                        "没有匹配的文件", "两个目录中都没有符合筛选条件的文件。"
                    )
            return

        root = self._new_tree_node()
        for row in visible:
            relative = str(row.get("path", ""))
            parts = [part for part in relative.split("/") if part]
            if not parts:
                continue
            node = root
            for part in parts[:-1]:
                child = node["dirs"].get(part)
                if child is None:
                    child = self._new_tree_node()
                    node["dirs"][part] = child
                node = child
            node["files"].append(row)

        def rollup(node: dict[str, Any]) -> tuple[set[str], dict[str, int]]:
            statuses = {
                str(row.get("status", "error")) for row in node["files"]
            }
            counts = {"total": 0, "added": 0, "removed": 0, "changed": 0, "same": 0}
            for row in node["files"]:
                self._count_status(counts, str(row.get("status", "error")))
            for child in node["dirs"].values():
                child_statuses, child_counts = rollup(child)
                statuses |= child_statuses
                for key in counts:
                    counts[key] += child_counts[key]
            node["statuses"] = statuses
            node["counts"] = counts
            return statuses, counts

        rollup(root)
        show_same = bool(self.show_same_var.get())
        first_file_iid: str | None = None
        first_changed_iid: str | None = None

        def insert_children(
            node: dict[str, Any], parent_iid: str, prefix: str
        ) -> None:
            nonlocal first_file_iid, first_changed_iid
            for name in sorted(node["dirs"], key=str.casefold):
                child = node["dirs"][name]
                relative = f"{prefix}/{name}" if prefix else name
                iid = f"d:{relative}"
                status = self._folder_status(child["statuses"])
                default_open = True if not show_same else any(
                    item not in {"same", "same_size"}
                    for item in child["statuses"]
                )
                is_open = self._folder_open.get(relative, default_open)
                self._folder_open[relative] = is_open
                self.tree.insert(
                    parent_iid,
                    "end",
                    iid=iid,
                    text=name,
                    values=(STATUS_LABELS.get(status, status), "", ""),
                    tags=(status,),
                    image=(
                        self._folder_icon_open if is_open else self._folder_icon_closed
                    ),
                    open=is_open,
                )
                self._folder_iids.append(iid)
                self._folder_paths[iid] = relative
                self._folder_summaries[iid] = dict(child["counts"])
                insert_children(child, iid, relative)

            files = sorted(
                node["files"],
                key=lambda item: str(item.get("path", "")).rsplit("/", 1)[-1].casefold(),
            )
            for row in files:
                relative = str(row.get("path", ""))
                name = relative.rsplit("/", 1)[-1]
                iid = f"f:{relative}"
                status = str(row.get("status", "error"))
                self._rows_by_iid[iid] = row
                self.tree.insert(
                    parent_iid,
                    "end",
                    iid=iid,
                    text=name,
                    values=(
                        STATUS_LABELS.get(status, status),
                        format_byte_size(row.get("old_size")),
                        format_byte_size(row.get("new_size")),
                    ),
                    tags=(status,),
                    image=self._file_icon,
                )
                if first_file_iid is None:
                    first_file_iid = iid
                if first_changed_iid is None and status not in {"same", "same_size"}:
                    first_changed_iid = iid

        insert_children(root, "", "")

        target_iid: str | None = None
        if previous_path is not None:
            file_iid = f"f:{previous_path}"
            folder_iid = f"d:{previous_path}"
            if file_iid in self._rows_by_iid:
                target_iid = file_iid
            elif folder_iid in self._folder_paths:
                target_iid = folder_iid
        if target_iid is None and select_first:
            target_iid = first_changed_iid or first_file_iid
        if target_iid is not None:
            self._reveal_iid(target_iid)
            self.tree.selection_set(target_iid)
            self.tree.focus(target_iid)
            if target_iid in self._rows_by_iid:
                self._show_iid(target_iid)
            else:
                self._show_folder(target_iid)
            self.tree.see(target_iid)

    def _set_folder_open(self, iid: str, is_open: bool) -> None:
        path = self._folder_paths.get(iid)
        if path is None:
            return
        self._folder_open[path] = is_open
        self.tree.item(
            iid,
            open=is_open,
            image=self._folder_icon_open if is_open else self._folder_icon_closed,
        )

    def _toggle_folder(self, iid: str) -> None:
        path = self._folder_paths.get(iid)
        if path is None:
            return
        self._set_folder_open(iid, not self._folder_open.get(path, False))

    def _on_treeview_open(self, _event: tk.Event) -> None:
        self._sync_folder_event(True)

    def _on_treeview_close(self, _event: tk.Event) -> None:
        self._sync_folder_event(False)

    def _sync_folder_event(self, is_open: bool) -> None:
        iid = self.tree.focus()
        path = self._folder_paths.get(iid)
        if path is None:
            return
        self._folder_open[path] = is_open
        self.tree.item(
            iid,
            image=self._folder_icon_open if is_open else self._folder_icon_closed,
        )

    def _expand_all(self) -> None:
        for iid in list(self._folder_iids):
            if self.tree.exists(iid):
                self._set_folder_open(iid, True)

    def _collapse_all(self) -> None:
        for iid in list(self._folder_iids):
            if self.tree.exists(iid):
                self._set_folder_open(iid, False)

    def _reveal_iid(self, iid: str) -> None:
        parent = self.tree.parent(iid)
        while parent:
            if parent in self._folder_paths:
                self._set_folder_open(parent, True)
            parent = self.tree.parent(parent)

    def _on_toggle_same(self) -> None:
        if self._report is None:
            return
        self._populate_tree(select_first=True)

    def _on_select(self, _event: tk.Event | None = None) -> None:
        selection = self.tree.selection()
        if not selection:
            return
        iid = selection[0]
        if iid == self._shown_iid:
            return
        # Debounce rapid selection changes so only the final file is loaded.
        if self._select_after is not None:
            try:
                self.after_cancel(self._select_after)
            except tk.TclError:
                pass
            self._select_after = None
        if iid in self._folder_paths:
            self._show_folder(iid)
            return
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

    def _show_folder(self, iid: str) -> None:
        path = self._folder_paths.get(iid)
        if path is None:
            return
        self._shown_iid = iid
        self._current_row = None
        self.detail.set_popout(None)
        counts = self._folder_summaries.get(iid, {})
        lines = [
            f"文件夹：{path}/",
            "",
            f"当前列表中可见文件 {counts.get('total', 0)} 个：",
            (
                f"变化 {counts.get('changed', 0)} · 新增 {counts.get('added', 0)} · "
                f"移除 {counts.get('removed', 0)} · 相同 {counts.get('same', 0)}"
            ),
            "",
            "双击文件夹可以展开 / 收起；点击其中的文件查看逐行差异。",
        ]
        self.detail.show_message(f"{path}/", "\n".join(lines) + "\n")

    def _show_iid(self, iid: str) -> None:
        row = self._rows_by_iid.get(iid)
        if row is None:
            return
        self._shown_iid = iid
        self._current_row = row
        self.detail.set_popout(self._open_current_in_window)
        self._render_detail(row)

    def _on_tree_double_click(self, event: tk.Event) -> str | None:
        iid = self.tree.identify_row(event.y)
        if not iid:
            return None
        if iid in self._folder_paths:
            self.tree.selection_set(iid)
            self._show_folder(iid)
            self._toggle_folder(iid)
            return "break"
        row = self._rows_by_iid.get(iid)
        if row is None:
            return None
        self.tree.selection_set(iid)
        self._show_iid(iid)
        self._open_file_diff_window(row)
        return "break"

    def _open_current_in_window(self) -> None:
        if self._current_row is not None:
            self._open_file_diff_window(self._current_row)

    def _open_file_diff_window(self, row: dict[str, Any]) -> None:
        window = FileDiffWindow(
            self,
            title=str(row.get("path", "")),
            font_family=self.font_family,
            mono_family=self.mono_family,
        )
        self._render_detail(row, panel=window.detail)
        window.show()

    # ------------------------------------------------------------- detail view
    def _open_external(self, path: Path) -> None:
        try:
            if path.suffix.lower() == ".dds":
                data = path.read_bytes()
                image = decode_image_bytes(data)
                temp_dir = Path(tempfile.gettempdir()) / "th06nc-diff-preview"
                temp_dir.mkdir(parents=True, exist_ok=True)
                target = temp_dir / (path.stem + ".png")
                image.save(target, "PNG")
                _open_with_default_app(target)
            else:
                _open_with_default_app(path)
        except Exception as error:  # noqa: BLE001 - reported in a dialog
            messagebox.showerror("无法打开文件", f"{path}\n\n{error}", parent=self)

    def _open_location(self, path: Path) -> None:
        try:
            _open_folder(path)
        except Exception as error:  # noqa: BLE001
            messagebox.showerror("无法打开位置", f"{path}\n\n{error}", parent=self)

    def _render_detail(
        self, row: dict[str, Any], panel: DiffDetailPanel | None = None
    ) -> None:
        detail = panel or self.detail
        relative = str(row.get("path", ""))
        status = str(row.get("status", "error"))
        old_path = Path(row["_old_path"]) if row.get("_old_path") else None
        new_path = Path(row["_new_path"]) if row.get("_new_path") else None
        old_exists = old_path is not None and old_path.is_file()
        new_exists = new_path is not None and new_path.is_file()

        open_left: Callable[[], None] | None = None
        if old_path is not None and old_exists:
            open_left = lambda p=old_path: self._open_external(p)
        open_right: Callable[[], None] | None = None
        if new_path is not None and new_exists:
            open_right = lambda p=new_path: self._open_external(p)
        open_location: Callable[[], None] | None = None
        if new_path is not None and new_exists:
            open_location = lambda p=new_path: self._open_location(p)
        elif old_path is not None and old_exists:
            open_location = lambda p=old_path: self._open_location(p)

        old_bytes = self._read_file(old_path) if old_exists else None
        new_bytes = self._read_file(new_path) if new_exists else None
        size_meta = (
            f"{STATUS_LABELS.get(status, status)} · 旧 {format_byte_size(row.get('old_size'))}"
            f" → 新 {format_byte_size(row.get('new_size'))}"
        )

        # 1) Text-like files: original formatting is preserved (CSV/JSON/code).
        old_text: str | None = None
        new_text: str | None = None
        texts_ok = True
        for data in (old_bytes, new_bytes):
            if data is None:
                continue
            text, _encoding = decode_text(data)
            if text is None:
                texts_ok = False
                break
        if texts_ok:
            if old_bytes is not None:
                old_text, _ = decode_text(old_bytes)
            if new_bytes is not None:
                new_text, _ = decode_text(new_bytes)
            if (old_bytes is not None and len(old_bytes) > TEXT_PREVIEW_LIMIT) or (
                new_bytes is not None and len(new_bytes) > TEXT_PREVIEW_LIMIT
            ):
                detail.show_message(
                    relative,
                    "文件超过内嵌逐行对比的大小限制（8 MiB）。\n"
                    "可以使用“用默认应用打开”查看，或使用“筛选”只比较需要的文件。",
                    meta=size_meta,
                    open_left=open_left,
                    open_right=open_right,
                    open_location=open_location,
                )
                return
            old_meta = self._text_side_meta(old_bytes, old_exists)
            new_meta = self._text_side_meta(new_bytes, new_exists)
            detail.show_text_diff(
                relative,
                old_text,
                new_text,
                old_title="左侧 / 旧",
                new_title="右侧 / 新",
                old_meta=old_meta,
                new_meta=new_meta,
                meta=size_meta,
                open_left=open_left,
                open_right=open_right,
                open_location=open_location,
            )
            return

        # 2) Image previews (including DDS decoded natively).
        suffix = Path(relative).suffix.lower()
        image_candidate = suffix in IMAGE_SUFFIXES or any(
            _looks_like_image(data) for data in (old_bytes, new_bytes) if data
        )
        if image_candidate:
            old_image = None
            new_image = None
            old_error = ""
            new_error = ""
            if old_bytes is not None:
                try:
                    old_image = decode_image_bytes(old_bytes, suffix)
                except Exception as error:  # noqa: BLE001
                    old_error = str(error)
            if new_bytes is not None:
                try:
                    new_image = decode_image_bytes(new_bytes, suffix)
                except Exception as error:  # noqa: BLE001
                    new_error = str(error)
            if old_image is not None or new_image is not None:
                old_meta = self._image_side_meta(old_image, old_bytes, old_exists, old_error)
                new_meta = self._image_side_meta(new_image, new_bytes, new_exists, new_error)
                detail.show_image_pair(
                    relative,
                    old_image,
                    new_image,
                    old_title="左侧 / 旧",
                    new_title="右侧 / 新",
                    old_meta=old_meta,
                    new_meta=new_meta,
                    meta=size_meta,
                    open_left=open_left,
                    open_right=open_right,
                    open_location=open_location,
                )
                return

        # 3) Binary metadata.
        lines = [f"路径：{relative}", f"状态：{STATUS_LABELS.get(status, status)}"]
        if old_bytes is not None:
            lines.append(
                f"左侧：{format_byte_size(len(old_bytes))}  SHA-256 {_sha256_bytes(old_bytes)}"
            )
        else:
            lines.append("左侧：不存在")
        if new_bytes is not None:
            lines.append(
                f"右侧：{format_byte_size(len(new_bytes))}  SHA-256 {_sha256_bytes(new_bytes)}"
            )
        else:
            lines.append("右侧：不存在")
        if old_bytes is not None and new_bytes is not None:
            offset = first_difference_offset(old_bytes, new_bytes)
            if offset is None:
                lines.append("内容：完全相同")
            else:
                lines.append(f"首个不同字节偏移：{offset} (0x{offset:X})")
        detail.show_message(
            relative,
            "\n".join(lines) + "\n",
            meta=size_meta + " · 二进制或非文本文件",
            open_left=open_left,
            open_right=open_right,
            open_location=open_location,
        )

    @staticmethod
    def _read_file(path: Path | None) -> bytes | None:
        if path is None:
            return None
        try:
            return path.read_bytes()
        except OSError:
            return None

    @staticmethod
    def _text_side_meta(data: bytes | None, exists: bool) -> str:
        if not exists or data is None:
            return "（该版本没有此文件）"
        return f"{format_byte_size(len(data))} · {decode_text(data)[1]}"

    @staticmethod
    def _image_side_meta(
        image: Image.Image | None,
        data: bytes | None,
        exists: bool,
        error: str = "",
    ) -> str:
        if not exists or data is None:
            return "（该版本没有此文件）"
        if image is None:
            return f"无法预览：{error}" if error else "无法预览"
        return f"{image.width}×{image.height} · {format_byte_size(len(data))}"

    # ------------------------------------------------------------------ report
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
            title="保存目录对比报告",
            defaultextension=".json",
            initialfile="th06nc-dir-diff.json",
            filetypes=[("JSON 报告", "*.json"), ("所有文件", "*.*")],
        )
        if not selected:
            return
        try:
            self._write_report(Path(selected))
        except Exception as error:  # noqa: BLE001
            messagebox.showerror("保存失败", str(error), parent=self)
        else:
            self.status_var.set(f"报告已保存：{selected}")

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
