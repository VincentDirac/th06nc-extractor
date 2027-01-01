from __future__ import annotations

import json

from helpers import (
    RESOURCE_CONTENTS,
    make_ecl_bytes,
    make_localization_msgpack,
)

from th06nc_extractor.diff import load_package_resource
from th06nc_extractor.filediff import (
    canonical_json_text,
    change_block_starts,
    compare_directories,
    decode_resource_text,
    decode_text,
    diff_stats,
    first_difference_offset,
    format_byte_size,
    inline_diff_spans,
    localization_map,
    text_diff_rows,
)


def test_compare_directories_content_metadata_and_filters(tmp_path):
    left = tmp_path / "left"
    right = tmp_path / "right"
    (left / "loc").mkdir(parents=True)
    (right / "loc").mkdir(parents=True)
    (left / "loc" / "zh.json").write_text('{"a": "旧"}\n', encoding="utf-8")
    (right / "loc" / "zh.json").write_text('{"a": "新内容"}\n', encoding="utf-8")
    (left / "same.txt").write_text("same\n", encoding="utf-8")
    (right / "same.txt").write_text("same\n", encoding="utf-8")
    (left / "gone.txt").write_text("gone\n", encoding="utf-8")
    (right / "new.txt").write_text("new\n", encoding="utf-8")
    (left / "samesize.bin").write_bytes(b"\x00\x01")
    (right / "samesize.bin").write_bytes(b"\x00\x02")
    (left / ".git").mkdir()
    (left / ".git" / "config").write_text("ignored\n", encoding="utf-8")
    (right / ".git").mkdir()
    (right / ".git" / "config").write_text("ignored2\n", encoding="utf-8")

    report = compare_directories(left, right)
    assert report["format"] == "th06nc-dir-diff-v1"
    items = {item["path"]: item for item in report["files"]}
    assert ".git/config" not in items
    assert items["loc/zh.json"]["status"] == "changed"
    assert items["loc/zh.json"]["old_sha256"] != items["loc/zh.json"]["new_sha256"]
    assert items["same.txt"]["status"] == "same"
    assert items["gone.txt"]["status"] == "removed"
    assert items["new.txt"]["status"] == "added"
    assert items["samesize.bin"]["status"] == "changed"
    summary = report["summary"]
    assert summary["files_added"] == 1
    assert summary["files_removed"] == 1
    assert summary["files_changed"] == 2
    assert summary["files_same"] == 1

    metadata = compare_directories(left, right, metadata_only=True)
    meta_items = {item["path"]: item for item in metadata["files"]}
    assert meta_items["loc/zh.json"]["status"] == "changed"
    assert meta_items["loc/zh.json"]["old_sha256"] is None
    assert meta_items["same.txt"]["status"] == "same_size"
    assert meta_items["samesize.bin"]["status"] == "same_size"
    assert metadata["summary"]["files_same_size"] == 2

    filtered = compare_directories(left, right, include_patterns=["*.json"])
    assert [item["path"] for item in filtered["files"]] == ["loc/zh.json"]
    excluded = compare_directories(left, right, include_patterns=["!*.bin"])
    assert "samesize.bin" not in {item["path"] for item in excluded["files"]}
    assert len(excluded["files"]) == 4


def test_compare_directories_missing_raises(tmp_path):
    import pytest

    from th06nc_extractor.errors import Th06Error

    with pytest.raises(Th06Error):
        compare_directories(tmp_path / "missing", tmp_path)


def test_decode_text_encodings_and_binary():
    assert decode_text(b"hello\r\n") == ("hello\r\n", "utf-8")
    assert decode_text(b"\xef\xbb\xbfhello") == ("hello", "utf-8-sig")
    assert decode_text("日本語".encode("cp932")) == ("日本語", "cp932")
    assert decode_text(b"\xff\xfeh\x00i\x00") == ("hi", "utf-16")
    assert decode_text(b"") == ("", "empty")
    text, reason = decode_text(b"\x00\x01\x02binary")
    assert text is None and "二进制" in reason


def test_text_diff_rows_alignment_and_navigation():
    old = "a\nb\nc\n"
    new = "a\nB\nc\nd\ne\n"
    rows = text_diff_rows(old, new)
    assert [(row.tag, row.old_no, row.new_no, row.old_text, row.new_text) for row in rows] == [
        ("equal", 1, 1, "a", "a"),
        ("replace", 2, 2, "b", "B"),
        ("equal", 3, 3, "c", "c"),
        ("insert", None, 4, "", "d"),
        ("insert", None, 5, "", "e"),
    ]
    assert change_block_starts(rows) == [2, 4]
    assert diff_stats(rows) == {"equal": 2, "insert": 2, "delete": 0, "replace": 1}

    deleted = text_diff_rows("x\na\nb\n", "a\n")
    assert [(row.tag, row.old_no, row.new_no) for row in deleted] == [
        ("delete", 1, None),
        ("equal", 2, 1),
        ("delete", 3, None),
    ]
    assert change_block_starts(deleted) == [1, 3]
    assert text_diff_rows("same\n", "same\n")[0].tag == "equal"
    assert change_block_starts(text_diff_rows("same\n", "same\n")) == []
    assert text_diff_rows("", "") == []


def test_resource_text_decoding_and_localization_helpers():
    data = make_localization_msgpack()
    mapping = localization_map(json.loads(json.dumps(
        {"greeting": {"ja": "こんにちは", "zh-CN": "你好"}}
    )))
    assert mapping == {"greeting": {"ja": "こんにちは", "zh-CN": "你好"}}
    assert localization_map({"a": "not-a-map"}) is None
    assert localization_map({}) is None

    text, label = decode_resource_text("localization.msgpack", data)
    assert label == "本地化表（解码为规范 JSON）"
    assert text is not None
    parsed = json.loads(text)
    assert list(parsed) == ["greeting", "only_ja"]
    assert parsed["greeting"]["zh-CN"] == "你好"
    assert text == canonical_json_text(parsed)

    non_loc_text, non_loc_label = decode_resource_text(
        "other.msgpack", __import__("msgpack").packb({"b": 1, "a": 2})
    )
    assert non_loc_label == "MessagePack（解码为规范 JSON）"
    assert non_loc_text is not None
    assert non_loc_text.index('"a"') < non_loc_text.index('"b"')
    assert '"a": 2' in non_loc_text

    asm, ecl_label = decode_resource_text("ecldata.ecl", make_ecl_bytes())
    assert ecl_label == "ECL（内置反汇编）"
    assert asm is not None
    assert "set_int" in asm and "Sub0" in asm

    plain, plain_label = decode_resource_text("readme.txt", b"hello\n")
    assert plain == "hello\n" and plain_label == "文本"
    binary, binary_reason = decode_resource_text("raw.bin", b"\x00\xff\x01")
    assert binary is None and "二进制" in binary_reason


def test_load_package_resource(synthetic_game):
    loaded = load_package_resource(
        synthetic_game.game_dir,
        "th06CM.dat",
        "localization.msgpack",
    )
    assert loaded == RESOURCE_CONTENTS["localization.msgpack"]
    assert (
        load_package_resource(
            synthetic_game.game_dir,
            "th06CM.dat",
            "not-found.bin",
        )
        is None
    )
    assert load_package_resource(synthetic_game.game_dir, None, "x") is None
    assert (
        load_package_resource(
            synthetic_game.game_dir,
            "th06NOPE.dat",
            "x",
        )
        is None
    )


def test_first_difference_and_size_formatting():
    assert first_difference_offset(b"abc", b"abc") is None
    assert first_difference_offset(b"abc", b"abd") == 2
    assert first_difference_offset(b"abc", b"ab") == 2
    assert first_difference_offset(b"", b"x") == 0
    assert format_byte_size(None) == "-"
    assert format_byte_size(512) == "512 B"
    assert format_byte_size(2048) == "2.0 KiB"
    assert format_byte_size(2 * 1024 * 1024) == "2.00 MiB"


def test_inline_diff_spans_highlight_only_changed_characters():
    old = '"zh-CN": "但不是良药",'
    new = '"zh-CN": "不过是不是良药",'
    old_spans, new_spans = inline_diff_spans(old, new)
    assert ["".join(old[a:b]) for a, b in old_spans] == ["但"]
    # The extra 是 is genuinely inserted before the shared suffix 不是良药.
    assert ["".join(new[a:b]) for a, b in new_spans] == ["不过是"]

    assert inline_diff_spans("same", "same") == ([], [])
    assert inline_diff_spans("abc", "abXYZc") == ([], [(2, 5)])
    assert inline_diff_spans("abXYZc", "abc") == ([(2, 5)], [])

    old_multi = "alpha = 1; beta = 2;"
    new_multi = "alpha = 9; beta = 3;"
    old_spans, new_spans = inline_diff_spans(old_multi, new_multi)
    assert ["".join(old_multi[a:b]) for a, b in old_spans] == ["1", "2"]
    assert ["".join(new_multi[a:b]) for a, b in new_spans] == ["9", "3"]

    # Long residual middles skip the character matcher and mark the middle only.
    long_old = "x" * 1500 + "a" * 1200
    long_new = "x" * 1500 + "b" * 1200
    assert inline_diff_spans(long_old, long_new) == ([(1500, 2700)], [(1500, 2700)])


def test_text_diff_rows_trims_common_prefix_and_suffix():
    old_lines = [f"line {i}" for i in range(5000)]
    new_lines = list(old_lines)
    new_lines[2500] = "changed in the middle"
    new_lines.insert(2600, "inserted line")
    rows = text_diff_rows("\n".join(old_lines), "\n".join(new_lines))
    assert len(rows) == len(new_lines)
    changed = [row for row in rows if row.tag != "equal"]
    assert [row.tag for row in changed] == ["replace", "insert"]
    assert changed[0].old_text == "line 2500"
    assert changed[0].new_text == "changed in the middle"
    assert changed[1].new_text == "inserted line"


def test_text_diff_rows_large_repetitive_middle_uses_autojunk():
    old_lines = ["mov eax, 0"] * 3000
    new_lines = list(old_lines)
    new_lines[0] = "mov eax, 1"
    new_lines[-1] = "mov eax, 2"
    rows = text_diff_rows("\n".join(old_lines), "\n".join(new_lines))
    assert len(rows) == 3000
    assert rows[0].tag == "replace" and rows[0].old_text == "mov eax, 0"
    assert rows[-1].tag == "replace" and rows[-1].new_text == "mov eax, 2"
    assert all(row.tag == "equal" for row in rows[1:-1])
