from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path


def load_entries(source: Path) -> tuple[list[dict[str, str]], int, int]:
    data = json.loads(source.read_text(encoding="utf-8"))
    rows: list[dict[str, str]] = []
    missing_ja = 0
    missing_zh_cn = 0
    for key, value in data.items():
        if not isinstance(value, dict):
            continue
        japanese = value.get("ja")
        simplified = value.get("zh-CN")
        if not isinstance(japanese, str) or not japanese:
            missing_ja += 1
        if not isinstance(simplified, str) or not simplified:
            missing_zh_cn += 1
        if isinstance(japanese, str) and isinstance(simplified, str):
            rows.append({"key": key, "ja": japanese, "zh-CN": simplified})
    return rows, missing_ja, missing_zh_cn


def write_csv(rows: list[dict[str, str]], destination: Path) -> None:
    with destination.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=["key", "ja", "zh-CN"])
        writer.writeheader()
        writer.writerows(rows)


def write_markdown(rows: list[dict[str, str]], destination: Path) -> None:
    lines = [
        "# 日文与简体中文对照表",
        "",
        "| Key | 日文（ja） | 简体中文（zh-CN） |",
        "| --- | --- | --- |",
    ]
    for row in rows:
        key = row["key"].replace("|", "\\|")
        japanese = row["ja"].replace("|", "\\|").replace("\n", "<br>")
        simplified = row["zh-CN"].replace("|", "\\|").replace("\n", "<br>")
        lines.append(f"| {key} | {japanese} | {simplified} |")
    destination.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Create a Japanese/Simplified Chinese comparison table")
    parser.add_argument(
        "source",
        type=Path,
        nargs="?",
        default=Path("extracted/th06IN/localization.msgpack.json"),
    )
    args = parser.parse_args()
    rows, missing_ja, missing_zh_cn = load_entries(args.source)
    csv_path = args.source.with_name("localization_ja_zh-CN.csv")
    markdown_path = args.source.with_name("localization_ja_zh-CN.md")
    write_csv(rows, csv_path)
    write_markdown(rows, markdown_path)
    print(f"rows={len(rows)} missing_ja={missing_ja} missing_zh-CN={missing_zh_cn}")
    print(csv_path)
    print(markdown_path)


if __name__ == "__main__":
    main()