"""A change review shows everything that approval would write."""

from pathlib import Path

import pytest

from agentic_workbench.changes import _visible
from agentic_workbench.config import Config
from agentic_workbench.models import Grant, text_hash
from agentic_workbench.sdk import Workbench

WRITE = Grant(write=True)


def edit(root: Path, path: str, content: str | None, *, delete: bool = False) -> dict:
    target = root / path
    base = text_hash(target.read_bytes().decode()) if target.exists() else None
    return {"path": path, "base_hash": base, "content": content, "delete": delete}


def review(root: Path, *edits: dict) -> dict:
    with Workbench(root, Config(), grants=WRITE) as wb:
        return wb.propose(list(edits), rationale="Review")


def test_a_carriage_return_cannot_hide_code_in_the_diff(tmp_path):
    (tmp_path / "a.py").write_text("a = 1\n")
    result = review(tmp_path, edit(tmp_path, "a.py", "a = 1\nimport evil\r# harmless\n"))
    assert "+import evil<U+000D># harmless\n" in result["diff"]
    assert "\r" not in result["diff"]
    assert result["notices"] == ["a.py: has 1 hidden character(s), shown as <U+XXXX>"]


@pytest.mark.parametrize(
    "char", ["\u202e", "\u2066", "\u200b", "\u00a0", "\u2028", "\x1b", "\u3164"]
)
def test_hidden_characters_are_visible_in_the_diff(tmp_path, char):
    (tmp_path / "a.py").write_text("a = 1\n")
    result = review(tmp_path, edit(tmp_path, "a.py", f"a = 1\nb = 'x{char}y'\n"))
    assert f"+b = 'x<U+{ord(char):04X}>y'\n" in result["diff"]
    assert char not in result["diff"] and len(result["notices"]) == 1


def test_every_default_ignorable_character_is_visible():
    ranges = (
        "00AD 034F 061C 115F-1160 17B4-17B5 180B-180F 200B-200F 202A-202E 2060-206F 3164 "
        "FE00-FE0F FEFF FFA0 FFF0-FFF8 1BCA0-1BCA3 1D173-1D17A E0000-E0FFF"
    )
    for item in ranges.split():
        first, _, last = item.partition("-")
        for code in range(int(first, 16), int(last or first, 16) + 1):
            assert _visible(chr(code)) == (f"<U+{code:04X}>", 1)


def test_a_missing_final_newline_does_not_join_lines(tmp_path):
    (tmp_path / "a.py").write_text("x = 1")
    result = review(tmp_path, edit(tmp_path, "a.py", "x = 2"))
    marker = "\\ No newline at end of file\n"
    assert result["diff"].endswith(f"-x = 1\n{marker}+x = 2\n{marker}")


def test_empty_files_appear_in_the_diff(tmp_path):
    (tmp_path / "old.py").write_text("")
    result = review(
        tmp_path,
        edit(tmp_path, "pkg/__init__.py", ""),
        edit(tmp_path, "old.py", None, delete=True),
    )
    assert "--- /dev/null\n+++ b/pkg/__init__.py\n" in result["diff"]
    assert "--- a/old.py\n+++ /dev/null\n" in result["diff"]
    assert result["notices"] == [
        "pkg/__init__.py: creates an empty file",
        "old.py: deletes an empty file",
    ]


def test_ordinary_text_and_crlf_files_have_no_notices(tmp_path):
    (tmp_path / "a.py").write_bytes(b"a = 1\r\nb = 2\r\n")
    result = review(tmp_path, edit(tmp_path, "a.py", "a = 1\r\nb = '\u00e9\u4e2d'\r\n"))
    assert "+b = '\u00e9\u4e2d'\r\n" in result["diff"] and result["notices"] == []
