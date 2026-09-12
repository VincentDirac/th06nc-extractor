from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path


def split_localization(source: Path) -> dict[str, int]:
    data = json.loads(source.read_text(encoding="utf-8"))
    translations: dict[str, dict[str, str]] = defaultdict(dict)
    for key, languages in data.items():
        if not isinstance(languages, dict):
            continue
        for language, text in languages.items():
            if isinstance(text, str):
                translations[language][key] = text

    counts: dict[str, int] = {}
    for language, values in sorted(translations.items()):
        destination = source.with_name(f"localization_{language}.json")
        destination.write_text(
            json.dumps(values, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        counts[language] = len(values)
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description="Split localization JSON into one file per language")
    parser.add_argument(
        "source",
        type=Path,
        nargs="?",
        default=Path("extracted/th06IN/localization.msgpack.json"),
    )
    args = parser.parse_args()
    for language, count in split_localization(args.source).items():
        print(f"{language}: {count}")


if __name__ == "__main__":
    main()