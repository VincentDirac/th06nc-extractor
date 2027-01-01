"""Collect resource paths embedded in the game executable."""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

RESOURCE_PATH = re.compile(rb"data[\\/][A-Za-z0-9_./\\-]+\.[A-Za-z0-9]+")
PACKAGE_PATH = re.compile(rb"data[\\/]th06[A-Z]{2}\.dat")


def extract_paths(data: bytes) -> list[str]:
    paths = {
        match.group().decode("ascii").replace("\\", "/")
        for match in RESOURCE_PATH.finditer(data)
    }
    return sorted(paths, key=lambda value: (value.rsplit(".", 1)[-1], value))


def build_exe_report(exe: Path) -> dict[str, Any]:
    data = exe.read_bytes()
    paths = extract_paths(data)
    packages = sorted(
        {
            match.group().decode("ascii").replace("\\", "/")
            for match in PACKAGE_PATH.finditer(data)
        }
    )
    extensions = Counter(path.rsplit(".", 1)[-1] for path in paths)
    return {
        "executable": exe.name,
        "executable_path": str(exe.resolve()),
        "resource_count": len(paths),
        "extensions": dict(sorted(extensions.items())),
        "packages": packages,
        "resources": paths,
    }


def write_exe_report(report: dict[str, Any], destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
