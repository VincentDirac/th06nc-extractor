"""Directory comparison and line-level diff helpers.

The game-version comparison in :mod:`th06nc_extractor.diff` works directly on
PKGL archives.  This module is the complementary tool for comparing two
already-extracted / decoded directories (for example two output trees with
``localization_ja_zh-CN.csv`` or ``localization_zh-CN.json``) and for turning
binary resources such as MessagePack and ECL into comparable text.
"""

from __future__ import annotations

import difflib
import hashlib
import json
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .diff import _localization_map
from .ecl import format_ecl, parse_ecl
from .errors import Th06Error
from .msgpack_codec import decode_bytes as decode_msgpack_bytes
from .resources import resource_selected

ProgressCallback = Callable[[str], None]

IGNORED_DIRECTORY_NAMES = frozenset({".git", ".svn", ".hg", "__pycache__"})
TEXT_PREVIEW_LIMIT = 8 * 1024 * 1024


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def compare_directories(
    old_directory: Path | str,
    new_directory: Path | str,
    *,
    include_patterns: Iterable[str] = (),
    ignore_directory_names: Iterable[str] = IGNORED_DIRECTORY_NAMES,
    metadata_only: bool = False,
    progress: ProgressCallback | None = None,
) -> dict[str, Any]:
    """Compare two directories recursively without unpacking anything.

    Files are matched by relative POSIX path.  In content mode files are
    compared by SHA-256 (after a quick size check); in metadata mode only the
    size is checked and equal-sized pairs are reported as ``same_size``.
    """
    old_root = Path(old_directory).expanduser()
    new_root = Path(new_directory).expanduser()
    if not old_root.is_dir():
        raise Th06Error(f"左侧目录不存在：{old_root}")
    if not new_root.is_dir():
        raise Th06Error(f"右侧目录不存在：{new_root}")
    old_root = old_root.resolve()
    new_root = new_root.resolve()

    patterns = [item.strip() for item in include_patterns if item.strip()]
    ignored = {item.casefold() for item in ignore_directory_names if item}

    def scan(root: Path) -> dict[str, Path]:
        found: dict[str, Path] = {}
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            relative = path.relative_to(root)
            if any(part.casefold() in ignored for part in relative.parts[:-1]):
                continue
            name = relative.as_posix()
            if patterns and not resource_selected(name, patterns):
                continue
            found[name] = path
        return found

    if progress is not None:
        progress(f"扫描目录：{old_root}")
    old_files = scan(old_root)
    if progress is not None:
        progress(f"扫描目录：{new_root}")
    new_files = scan(new_root)

    all_names = sorted(set(old_files) | set(new_files), key=str.casefold)
    results: list[dict[str, Any]] = []
    for index, name in enumerate(all_names, start=1):
        if progress is not None and (index == 1 or index % 20 == 0 or index == len(all_names)):
            progress(f"比较文件 [{index}/{len(all_names)}] {name}")
        old_path = old_files.get(name)
        new_path = new_files.get(name)
        old_size = old_path.stat().st_size if old_path else None
        new_size = new_path.stat().st_size if new_path else None
        item: dict[str, Any] = {
            "path": name,
            "old_size": old_size,
            "new_size": new_size,
            "old_sha256": None,
            "new_sha256": None,
        }
        if old_path is None:
            item["status"] = "added"
        elif new_path is None:
            item["status"] = "removed"
        else:
            assert old_size is not None and new_size is not None
            if metadata_only:
                item["status"] = "same_size" if old_size == new_size else "changed"
            else:
                old_hash = _sha256_file(old_path)
                new_hash = _sha256_file(new_path)
                item["old_sha256"] = old_hash
                item["new_sha256"] = new_hash
                item["status"] = "same" if old_hash == new_hash else "changed"
        results.append(item)

    counts = {
        "added": 0,
        "removed": 0,
        "changed": 0,
        "same": 0,
        "same_size": 0,
    }
    for item in results:
        counts[str(item["status"])] = counts.get(str(item["status"]), 0) + 1

    return {
        "format": "th06nc-dir-diff-v1",
        "mode": "metadata" if metadata_only else "content",
        "old": {"directory": str(old_root)},
        "new": {"directory": str(new_root)},
        "summary": {
            "files_added": counts["added"],
            "files_removed": counts["removed"],
            "files_changed": counts["changed"],
            "files_same": counts["same"],
            "files_same_size": counts["same_size"],
            "total_files": len(results),
        },
        "files": results,
    }


def decode_text(data: bytes) -> tuple[str | None, str]:
    """Try to decode *data* as text.

    Returns ``(text, encoding)`` or ``(None, reason)`` when the bytes look
    binary.  UTF-8 (with or without BOM), UTF-16 with BOM, CP932 and GB18030
    are recognised; control-character noise is rejected as binary.
    """
    if not data:
        return "", "empty"
    if data.startswith(b"\xef\xbb\xbf"):
        try:
            return data.decode("utf-8-sig"), "utf-8-sig"
        except UnicodeDecodeError:
            return None, "无效的 UTF-8 BOM 文本"
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return data.decode("utf-16"), "utf-16"
        except UnicodeDecodeError:
            return None, "无效的 UTF-16 文本"
    sample = data[:65536]
    if b"\x00" in sample:
        return None, "二进制数据（包含 NUL 字节）"

    for encoding in ("utf-8", "cp932", "gb18030"):
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        head = text[:4096]
        noisy = sum(
            1
            for character in head
            if ord(character) < 32 and character not in "\t\r\n\f\b"
        )
        if head and noisy / len(head) > 0.01:
            continue
        return text, encoding
    return None, "无法识别的文本编码"


@dataclass(frozen=True)
class DiffRow:
    """One aligned row of a side-by-side line diff."""

    tag: str  # equal | insert | delete | replace
    old_no: int | None
    new_no: int | None
    old_text: str
    new_text: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _normalized_lines(text: str) -> list[str]:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if not normalized:
        return []
    return normalized.splitlines()


def text_diff_rows(old_text: str, new_text: str) -> list[DiffRow]:
    """Build aligned side-by-side rows for a line-level diff."""
    old_lines = _normalized_lines(old_text)
    new_lines = _normalized_lines(new_text)
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    rows: list[DiffRow] = []
    for tag, old_start, old_end, new_start, new_end in matcher.get_opcodes():
        if tag == "equal":
            for offset in range(old_end - old_start):
                rows.append(
                    DiffRow(
                        "equal",
                        old_start + offset + 1,
                        new_start + offset + 1,
                        old_lines[old_start + offset],
                        new_lines[new_start + offset],
                    )
                )
            continue
        old_block = old_lines[old_start:old_end]
        new_block = new_lines[new_start:new_end]
        if tag == "replace":
            paired = min(len(old_block), len(new_block))
            for offset in range(paired):
                rows.append(
                    DiffRow(
                        "replace",
                        old_start + offset + 1,
                        new_start + offset + 1,
                        old_block[offset],
                        new_block[offset],
                    )
                )
            for offset in range(paired, len(old_block)):
                rows.append(
                    DiffRow(
                        "delete",
                        old_start + offset + 1,
                        None,
                        old_block[offset],
                        "",
                    )
                )
            for offset in range(paired, len(new_block)):
                rows.append(
                    DiffRow(
                        "insert",
                        None,
                        new_start + offset + 1,
                        "",
                        new_block[offset],
                    )
                )
        elif tag == "delete":
            for offset, line in enumerate(old_block):
                rows.append(
                    DiffRow("delete", old_start + offset + 1, None, line, "")
                )
        elif tag == "insert":
            for offset, line in enumerate(new_block):
                rows.append(
                    DiffRow("insert", None, new_start + offset + 1, "", line)
                )
    return rows


def change_block_starts(rows: list[DiffRow]) -> list[int]:
    """Return 1-based line numbers where each contiguous change block starts."""
    starts: list[int] = []
    in_change = False
    for index, row in enumerate(rows, start=1):
        changed = row.tag != "equal"
        if changed and not in_change:
            starts.append(index)
        in_change = changed
    return starts


def diff_stats(rows: list[DiffRow]) -> dict[str, int]:
    counts = {"equal": 0, "insert": 0, "delete": 0, "replace": 0}
    for row in rows:
        counts[row.tag] = counts.get(row.tag, 0) + 1
    return counts


def canonical_json_text(value: Any) -> str:
    """Stable pretty-printed JSON suitable for line-by-line comparison."""
    return (
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    )


def localization_map(value: Any) -> dict[str, dict[str, str]] | None:
    """Public alias for the localization-shape detector in ``diff``."""
    return _localization_map(value)


def decode_resource_text(name: str, data: bytes) -> tuple[str | None, str]:
    """Decode text-like binary resources to canonical comparable text.

    Handles MessagePack (pretty JSON with sorted keys) and ECL (built-in
    disassembly).  Plain text resources are decoded as-is so their original
    formatting is preserved.
    """
    suffix = Path(name).suffix.lower()
    if suffix == ".msgpack":
        try:
            value = decode_msgpack_bytes(data, name)
        except Exception:  # noqa: BLE001, S110 - fall back to plain text/binary checks
            pass
        else:
            if localization_map(value) is not None:
                return canonical_json_text(value), "本地化表（解码为规范 JSON）"
            return canonical_json_text(value), "MessagePack（解码为规范 JSON）"
    if suffix == ".ecl":
        try:
            eclipse = parse_ecl(data)
        except Exception:  # noqa: BLE001, S110 - invalid ECL will be treated as binary
            pass
        else:
            return format_ecl(eclipse, name), "ECL（内置反汇编）"
    text, encoding = decode_text(data)
    if text is not None:
        label = "文本" if encoding in {"utf-8", "utf-8-sig"} else f"文本（{encoding}）"
        return text, label
    return None, encoding


def first_difference_offset(old_data: bytes, new_data: bytes) -> int | None:
    """Return the first differing byte offset, or ``None`` when identical."""
    if old_data == new_data:
        return None
    limit = min(len(old_data), len(new_data))
    for index in range(limit):
        if old_data[index] != new_data[index]:
            return index
    return limit


def format_byte_size(value: object) -> str:
    if not isinstance(value, int):
        return "-"
    if value < 1024:
        return f"{value} B"
    if value < 1024 * 1024:
        return f"{value / 1024:.1f} KiB"
    return f"{value / (1024 * 1024):.2f} MiB"
