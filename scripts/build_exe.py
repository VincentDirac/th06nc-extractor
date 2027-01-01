#!/usr/bin/env python3
"""Build standalone th06nc / th06nc-gui executables with PyInstaller.

Run from the repository root with the uv build group::

    uv run --group build python scripts/build_exe.py

Outputs are written to ``dist/`` (``th06nc-extractor.exe`` and
``th06nc-extractor-gui.exe`` on Windows; extension-less binaries on other
platforms).  PyInstaller's intermediate files stay under
``build/pyinstaller/``.  The names deliberately avoid ``th06nc.exe``, which is
the game's own executable.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
DIST = ROOT / "dist"
WORK = ROOT / "build" / "pyinstaller"
VENDOR = SRC / "th06nc_extractor" / "vendor"

ENTRIES: dict[str, tuple[str, bool, str]] = {
    "cli": (
        "th06nc-extractor",
        False,
        (
            "from th06nc_extractor.cli import main\n\n"
            'if __name__ == "__main__":\n'
            "    raise SystemExit(main())\n"
        ),
    ),
    "gui": (
        "th06nc-extractor-gui",
        True,
        (
            "from th06nc_extractor.gui import main\n\n"
            'if __name__ == "__main__":\n'
            "    raise SystemExit(main())\n"
        ),
    ),
}


def _write_entry(target: str, name: str, source: str) -> Path:
    entry_dir = WORK / "entries"
    entry_dir.mkdir(parents=True, exist_ok=True)
    entry = entry_dir / f"entry_{target}.py"
    entry.write_text(source, encoding="utf-8", newline="\n")
    return entry


def build_target(target: str, *, clean: bool) -> Path:
    from PyInstaller.__main__ import run as pyinstaller_run

    name, windowed, source = ENTRIES[target]
    entry = _write_entry(target, name, source)
    # Build into a staging directory so a running dist executable does not block
    # PyInstaller's --noconfirm cleanup.
    staging = WORK / "dist" / target
    if staging.exists():
        shutil.rmtree(staging)
    arguments = [
        str(entry),
        "--name",
        name,
        "--onefile",
        "--noconfirm",
        "--distpath",
        str(staging),
        "--workpath",
        str(WORK / target),
        "--specpath",
        str(WORK / target),
        "--paths",
        str(SRC),
        "--collect-submodules",
        "th06nc_extractor",
        # Keep `th06nc gui` usable from the CLI build as well.
        "--hidden-import",
        "th06nc_extractor.gui",
        "--console" if not windowed else "--windowed",
    ]
    if clean:
        arguments.append("--clean")
    if VENDOR.is_dir():
        arguments.extend(
            [
                "--add-data",
                f"{VENDOR}{os.pathsep}th06nc_extractor/vendor",
            ]
        )
    print(f"[build] {name} ({'windowed' if windowed else 'console'})")
    pyinstaller_run(arguments)
    suffix = ".exe" if sys.platform == "win32" else ""
    built = staging / f"{name}{suffix}"
    if not built.is_file():
        raise SystemExit(f"构建失败，未找到输出文件: {built}")
    DIST.mkdir(parents=True, exist_ok=True)
    output = DIST / built.name
    temporary = output.with_name(output.name + ".tmp")
    shutil.copy2(built, temporary)
    try:
        os.replace(temporary, output)
    except PermissionError:
        # The previous build is still running (common while testing the GUI).
        output = DIST / f"{Path(name).stem}-new{suffix}"
        os.replace(temporary, output)
        print(
            f"[warn] {DIST / built.name} 正被占用（可能仍在运行），"
            f"新构建已写入 {output}"
        )
    return output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--target",
        choices=("all", "cli", "gui"),
        default="all",
        help="要构建的目标（默认全部）",
    )
    parser.add_argument("--clean", action="store_true", help="清理 PyInstaller 缓存后再构建")
    args = parser.parse_args(argv)

    targets = ("cli", "gui") if args.target == "all" else (args.target,)
    outputs = [build_target(target, clean=args.clean) for target in targets]
    for output in outputs:
        print(f"[done] {output} ({output.stat().st_size / (1024 * 1024):.1f} MiB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
