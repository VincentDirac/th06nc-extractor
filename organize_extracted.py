from __future__ import annotations

import argparse
import json
import shutil
from collections import Counter
from pathlib import Path


CATEGORIES = {
    ".anm": "animation",
    ".ecl": "scripts",
    ".end": "scripts",
    ".std": "scripts",
    ".json": "localization",
    ".msgpack": "localization",
    ".txt": "text",
    ".dds": "textures",
    ".png": "textures",
    ".wav": "audio",
    ".opus": "audio",
    ".pos": "metadata",
    ".dat": "metadata",
}


def category_for(path: Path) -> str:
    return CATEGORIES.get(path.suffix.lower(), "other")


def organize(source: Path, destination: Path) -> dict[str, int]:
    if destination.exists():
        shutil.rmtree(destination)
    counts: Counter[str] = Counter()
    for package_dir in sorted(path for path in source.iterdir() if path.is_dir()):
        package_name = package_dir.name
        for path in package_dir.rglob("*"):
            if not path.is_file() or path.name == "manifest.json":
                continue
            category = category_for(path)
            relative = path.relative_to(package_dir)
            target = destination / category / package_name / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
            counts[category] += 1

        manifest = package_dir / "manifest.json"
        if manifest.is_file():
            manifest_target = destination / "manifests" / f"{package_name}.json"
            manifest_target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(manifest, manifest_target)

    summary = {
        "source": str(source),
        "destination": str(destination),
        "categories": dict(sorted(counts.items())),
        "total_files": sum(counts.values()),
    }
    destination.mkdir(parents=True, exist_ok=True)
    (destination / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return dict(sorted(counts.items()))


def main() -> None:
    parser = argparse.ArgumentParser(description="Organize extracted game resources by type")
    parser.add_argument("source", type=Path, nargs="?", default=Path("extracted"))
    parser.add_argument("destination", type=Path, nargs="?", default=Path("extracted-organized"))
    args = parser.parse_args()
    counts = organize(args.source, args.destination)
    for category, count in counts.items():
        print(f"{category}: {count}")
    print(f"total: {sum(counts.values())}")


if __name__ == "__main__":
    main()