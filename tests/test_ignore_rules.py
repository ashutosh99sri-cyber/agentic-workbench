"""Private files stay out of a scan."""

import pytest

from agentic_workbench.config import Config
from agentic_workbench.sdk import Workbench


@pytest.mark.parametrize("rules", [b"#" + b"x" * 600_000 + b"\nprivate/\n", b"private/\n\0"])
def test_a_folder_with_an_unreadable_gitignore_is_skipped_and_reported(tmp_path, rules):
    (tmp_path / "app.py").write_text("x = 1\n")
    (tmp_path / "pkg/private").mkdir(parents=True)
    (tmp_path / "pkg/private/customers.py").write_text("names = []\n")
    (tmp_path / "pkg/.gitignore").write_bytes(rules)
    with Workbench(tmp_path, Config()) as wb:
        report = wb.scan()
        assert set(wb._index.files) == {"app.py"}
    assert report["coverage"]["unreadable_ignores"] == 1
    assert any(".gitignore could not be read" in line for line in report["result"]["limitations"])


def test_gitignore_rules_that_are_not_utf8_still_apply(tmp_path):
    (tmp_path / "private").mkdir()
    (tmp_path / "private/customers.py").write_text("names = []\n")
    (tmp_path / "app.py").write_text("x = 1\n")
    (tmp_path / ".gitignore").write_bytes(b"caf\xe9/\nprivate/\n")
    with Workbench(tmp_path, Config()) as wb:
        report = wb.scan()
        assert "app.py" in wb._index.files
        assert "private/customers.py" not in wb._index.files
    assert report["coverage"]["unreadable_ignores"] == 0


def test_gitignore_rules_apply_when_the_file_itself_is_excluded(tmp_path):
    (tmp_path / "private").mkdir()
    (tmp_path / "private/customers.py").write_text("names = []\n")
    (tmp_path / "app.py").write_text("x = 1\n")
    (tmp_path / ".gitignore").write_text("private/\n")
    config = Config(policy=type(Config().policy)(excludes=(".gitignore",)))
    with Workbench(tmp_path, config) as wb:
        wb.scan()
        assert set(wb._index.files) == {"app.py"}
