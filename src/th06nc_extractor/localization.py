"""Localization table helpers: split by language and build ja/zh-CN tables."""

from __future__ import annotations

import csv
import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_LANGUAGE_SAFE = re.compile(r"[^A-Za-z0-9_.-]+")

TABLE_LANGUAGES = ("ja", "zh-CN")


def split_languages(data: Any) -> dict[str, dict[str, str]]:
    translations: dict[str, dict[str, str]] = defaultdict(dict)
    if not isinstance(data, dict):
        return {}
    for key, languages in data.items():
        if not isinstance(languages, dict):
            continue
        for language, text in languages.items():
            if isinstance(text, str):
                translations[str(language)][str(key)] = text
    return {language: dict(values) for language, values in sorted(translations.items())}


def _language_file_suffix(language: str) -> str:
    safe = _LANGUAGE_SAFE.sub("_", language).strip(".")
    return safe or "unknown"


def write_language_files(data: Any, source: Path) -> dict[str, int]:
    counts: dict[str, int] = {}
    for language, values in split_languages(data).items():
        destination = source.with_name(
            f"localization_{_language_file_suffix(language)}.json"
        )
        destination.write_text(
            json.dumps(values, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        counts[language] = len(values)
    return counts


def load_table_entries(
    data: Any, japanese: str = "ja", simplified: str = "zh-CN"
) -> tuple[list[dict[str, str]], int, int]:
    rows: list[dict[str, str]] = []
    missing_ja = 0
    missing_zh_cn = 0
    if not isinstance(data, dict):
        return rows, missing_ja, missing_zh_cn
    for key, value in data.items():
        if not isinstance(value, dict):
            continue
        ja_text = value.get(japanese)
        zh_text = value.get(simplified)
        if not isinstance(ja_text, str) or not ja_text:
            missing_ja += 1
        if not isinstance(zh_text, str) or not zh_text:
            missing_zh_cn += 1
        if isinstance(ja_text, str) and isinstance(zh_text, str):
            rows.append({"key": str(key), "ja": ja_text, "zh-CN": zh_text})
    return rows, missing_ja, missing_zh_cn


def write_table_csv(rows: list[dict[str, str]], destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=["key", "ja", "zh-CN"])
        writer.writeheader()
        writer.writerows(rows)


def _markdown_cell(value: str) -> str:
    normalized = value.replace("\r\n", "\n").replace("\r", "\n")
    return normalized.replace("|", "\\|").replace("\n", "<br>")


def write_table_markdown(rows: list[dict[str, str]], destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# 日文与简体中文对照表",
        "",
        "| Key | 日文（ja） | 简体中文（zh-CN） |",
        "| --- | --- | --- |",
    ]
    for row in rows:
        lines.append(
            f"| {_markdown_cell(row['key'])} | {_markdown_cell(row['ja'])} "
            f"| {_markdown_cell(row['zh-CN'])} |"
        )
    destination.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


@dataclass
class LocalizationResult:
    source: str
    languages: dict[str, int] = field(default_factory=dict)
    table_rows: int = 0
    missing_ja: int = 0
    missing_zh_cn: int = 0
    files: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return {
            "source": self.source,
            "languages": self.languages,
            "table_rows": self.table_rows,
            "missing_ja": self.missing_ja,
            "missing_zh_cn": self.missing_zh_cn,
            "files": self.files,
        }


def process_localization(source: Path) -> LocalizationResult:
    """Read a decoded localization JSON and write language files + tables."""
    data = json.loads(source.read_text(encoding="utf-8"))
    languages = split_languages(data)
    if not languages:
        raise ValueError(f"{source.name} 不是多语言对照 JSON")
    counts = write_language_files(data, source)
    rows, missing_ja, missing_zh_cn = load_table_entries(data)
    csv_path = source.with_name("localization_ja_zh-CN.csv")
    markdown_path = source.with_name("localization_ja_zh-CN.md")
    write_table_csv(rows, csv_path)
    write_table_markdown(rows, markdown_path)
    result = LocalizationResult(
        source=str(source),
        languages=counts,
        table_rows=len(rows),
        missing_ja=missing_ja,
        missing_zh_cn=missing_zh_cn,
    )
    result.files = sorted(
        str(path) for path in source.parent.glob("localization_*")
    )
    return result
