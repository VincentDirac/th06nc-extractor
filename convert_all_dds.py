from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from convert_dds_to_png import convert


def convert_tree(source: Path, destination: Path, ffmpeg: Path) -> dict[str, int]:
    files = sorted(source.rglob("*.dds"))
    results = []
    for source_file in files:
        output = destination / source_file.relative_to(source).with_suffix(".png")
        results.append(convert(source_file, output, ffmpeg))
    report = {
        "source": str(source),
        "destination": str(destination),
        "total": len(results),
        "succeeded": sum(bool(item["ok"]) for item in results),
        "failed": sum(not bool(item["ok"]) for item in results),
        "results": results,
    }
    destination.mkdir(parents=True, exist_ok=True)
    (destination / "manifest.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return {key: int(report[key]) for key in ("total", "succeeded", "failed")}


def main() -> None:
    parser = argparse.ArgumentParser(description="Convert DDS files in both extracted trees")
    parser.add_argument("--ffmpeg", type=Path, default=Path("D:/ffmpeg/bin/ffmpeg.exe"))
    parser.add_argument("--workspace", type=Path, default=Path("."))
    args = parser.parse_args()
    sys.path.insert(0, str(args.workspace / ".venv/Lib/site-packages"))
    jobs = [
        (args.workspace / "extracted", args.workspace / "extracted-png"),
        (
            args.workspace / "extracted-organized/textures",
            args.workspace / "extracted-organized/textures-png",
        ),
    ]
    for source, destination in jobs:
        print(source, convert_tree(source, destination, args.ffmpeg))


if __name__ == "__main__":
    main()