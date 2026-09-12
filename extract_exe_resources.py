from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

RESOURCE_PATH = re.compile(
    rb"data[\\/][A-Za-z0-9_./\\-]+\.[A-Za-z0-9]+"
)
PACKAGE_PATH = re.compile(rb"data[\\/]th06[A-Z]{2}\.dat")


def extract_paths(exe: Path) -> list[str]:
    data = exe.read_bytes()
    paths = {
        match.group().decode("ascii").replace("\\", "/")
        for match in RESOURCE_PATH.finditer(data)
    }
    return sorted(paths, key=lambda value: (value.rsplit(".", 1)[-1], value))


def build_report(exe: Path) -> dict[str, object]:
    paths = extract_paths(exe)
    packages = sorted(
        {
            match.group().decode("ascii").replace("\\", "/")
            for match in PACKAGE_PATH.finditer(exe.read_bytes())
        }
    )
    extensions = Counter(path.rsplit(".", 1)[-1] for path in paths)
    return {
        "executable": exe.name,
        "resource_count": len(paths),
        "extensions": dict(sorted(extensions.items())),
        "packages": packages,
        "resources": paths,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract resource paths embedded in th06nc.exe")
    parser.add_argument("exe", type=Path, nargs="?", default=Path("th06nc.exe"))
    parser.add_argument("--json", type=Path, default=Path("resource-manifest.json"))
    args = parser.parse_args()
    report = build_report(args.exe)
    args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
