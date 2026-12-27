"""Saved history belongs to a folder, not to the volume number it happens to be mounted with."""

import os
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from agentic_workbench.changes import ChangeWorkflow
from agentic_workbench.errors import WorkbenchError
from agentic_workbench.models import Grant, canonical_hash, text_hash
from agentic_workbench.policy import WorkspacePolicy
from agentic_workbench.state import StateStore

pytestmark = pytest.mark.skipif(os.name != "posix", reason="volume numbers are POSIX-only")


def other_device(path: Path, step: int = 1) -> int:
    device = path.stat().st_dev
    return os.makedev(os.major(device), (os.minor(device) + step) % 4096)


def former_id(root: Path, device: int, inode: int | None = None) -> str:
    """The ID format of 0.1.0 and 0.1.1."""
    inode = root.stat().st_ino if inode is None else inode
    return canonical_hash({"root": str(root), "identity": (device, inode)})


def move_history(store: StateStore, workspace: str) -> None:
    """Rewrite saved rows as an earlier version would have stored them."""
    current = store.policy.workspace_id
    store.close()
    with closing(sqlite3.connect(store.path)) as connection, connection:
        for table in ("tasks", "memory", "records"):
            connection.execute(
                f"UPDATE {table} SET workspace = ? WHERE workspace = ?",  # noqa: S608
                (workspace, current),
            )


def rows(store: StateStore, table: str) -> dict[str, int]:
    with closing(sqlite3.connect(store.path)) as connection:
        query = f"SELECT workspace, COUNT(*) FROM {table} GROUP BY workspace"  # noqa: S608
        return dict(connection.execute(query).fetchall())


def test_workspace_id_ignores_the_volume_number(tmp_path, monkeypatch):
    before = WorkspacePolicy(tmp_path)
    device, real = other_device(tmp_path), Path.stat

    def renumbered(self, **options):
        info = real(self, **options)
        if self == tmp_path:
            values = list(info)
            values[2] = device
            return os.stat_result(values)
        return info

    monkeypatch.setattr(Path, "stat", renumbered)
    after = WorkspacePolicy(tmp_path)
    assert after.device == device != before.device
    assert after.workspace_id == before.workspace_id
    monkeypatch.undo()
    # A live policy still notices that the root itself was swapped or remounted.
    with pytest.raises(WorkbenchError, match="Workspace identity changed"):
        after._check_root()


@pytest.mark.parametrize("step", [0, 1, 7])
def test_history_saved_by_an_earlier_version_is_available_again(tmp_path, step):
    store = StateStore(WorkspacePolicy(tmp_path))
    tasks = {store.create_task("discovery", f"Look {n}", {}) for n in range(11)}
    store.put_memory("episodic", "note", "kept")
    store.save("proposal", "saved", {"value": 1})
    move_history(store, former_id(tmp_path, other_device(tmp_path, step)))

    with StateStore(WorkspacePolicy(tmp_path)) as reopened:
        assert {task["id"] for task in reopened.export()["tasks"]} == tasks
        assert reopened.get_memory("episodic", "note") == "kept"
        assert reopened.load("proposal", "saved") == {"value": 1}
    assert rows(store, "tasks") == {store.policy.workspace_id: 11}


def test_an_adopted_paused_task_still_refuses_to_resume(tmp_path):
    old = former_id(tmp_path, other_device(tmp_path))
    policy = WorkspacePolicy(tmp_path)
    policy.workspace_id = old
    with StateStore(policy) as store:
        task = store.create_task("discovery", "Look", {})
        store.claim(task, "worker")
        store.transition(task, "running", "awaiting_approval")
    with StateStore(WorkspacePolicy(tmp_path)) as store:
        assert store.get_task(task)["state"] == "awaiting_approval"
        with pytest.raises(WorkbenchError, match="CONFLICT"):
            store.resume(task, {})


def test_history_of_another_folder_is_never_adopted(tmp_path):
    original, copy = tmp_path / "original", tmp_path / "copy"
    original.mkdir()
    store = StateStore(WorkspacePolicy(original))
    task = store.create_task("discovery", "Private", {})
    inode = original.stat().st_ino
    move_history(store, former_id(original, other_device(original)))
    shutil.copytree(original, copy)
    with StateStore(WorkspacePolicy(copy)) as copied:
        assert copied.export()["tasks"] == []
        with pytest.raises(WorkbenchError, match="unavailable in this workspace"):
            copied.get_task(task)
        assert copied.policy.workspace_id not in rows(copied, "tasks")
    # The same path with a different inode is a different folder too.
    replaced = former_id(original, original.stat().st_dev, inode + 1)
    move_history(StateStore(WorkspacePolicy(original)), replaced)
    with StateStore(WorkspacePolicy(original)) as store:
        assert store.export()["tasks"] == []
        assert rows(store, "tasks") == {replaced: 1}


def test_merging_former_ids_keeps_the_newest_value_and_deletes_nothing(tmp_path):
    older, newer = (former_id(tmp_path, other_device(tmp_path, step)) for step in (1, 2))
    StateStore(WorkspacePolicy(tmp_path)).close()
    # One write for both rows: opening the store in between would adopt the first alone.
    with closing(sqlite3.connect(tmp_path / ".agentic/state.sqlite3")) as connection, connection:
        connection.executemany(
            "INSERT INTO memory VALUES (?, 'episodic', 'note', ?, ?)",
            [(newer, '"newer"', "2026-11-01"), (older, '"older"', "2026-10-01")],
        )
    with StateStore(WorkspacePolicy(tmp_path)) as store:
        assert store.get_memory("episodic", "note") == "newer"
        assert rows(store, "memory") == {store.policy.workspace_id: 1, older: 1}
        store.put_memory("episodic", "note", "current")
    with StateStore(WorkspacePolicy(tmp_path)) as store:
        assert store.get_memory("episodic", "note") == "current"


def renumber(value, device):
    """Give every recorded owner in a journal the volume number of an earlier mount."""
    if isinstance(value, dict):
        return {
            key: [device, item[1]]
            if key in {"identity", "parent_identity"} and item is not None
            else renumber(item, device)
            for key, item in value.items()
        }
    return [renumber(item, device) for item in value] if isinstance(value, list) else value


@pytest.mark.parametrize("replaced", [False, True])
def test_rollback_after_renumbering_removes_only_its_own_directory(tmp_path, replaced):
    policy = WorkspacePolicy(tmp_path, grants=Grant(write=True))
    device = other_device(tmp_path)
    with StateStore(policy) as store:
        workflow = ChangeWorkflow(policy, store)
        review = workflow.propose(
            [{"path": "new/app.py", "base_hash": None, "content": "x = 1\n", "delete": False}],
            rationale="Create",
        )
        change = workflow.apply(review["proposal_id"], approval=review["digest"])["change_id"]
        store.update("journal", change, renumber(store.load("journal", change), device))
    move_history(store, former_id(tmp_path, device))
    if replaced:
        # Keep the original alive so its inode cannot be reused by the replacement.
        (tmp_path / "new").rename(tmp_path / "moved")
        (tmp_path / "new").mkdir()
        (tmp_path / "new/app.py").write_text("x = 1\n")
    policy = WorkspacePolicy(tmp_path, grants=Grant(write=True))
    with StateStore(policy) as store:
        workflow = ChangeWorkflow(policy, store)
        digest = workflow.review_rollback(change)["digest"]
        result = workflow.rollback(change, approval=digest)
    assert not (tmp_path / "new/app.py").exists()
    assert (tmp_path / "new").exists() is replaced
    assert result["state"] == ("recovery_required" if replaced else "rolled_back")


def test_adopted_interrupted_change_blocks_a_new_apply_until_recovered(tmp_path):
    (tmp_path / "app.py").write_text("x = 1\n")
    policy = WorkspacePolicy(tmp_path, grants=Grant(write=True))
    edit = {"path": "app.py", "base_hash": text_hash("x = 1\n"), "delete": False}
    with StateStore(policy) as store:
        workflow = ChangeWorkflow(policy, store)
        review = workflow.propose([{**edit, "content": "x = 2\n"}], rationale="Edit")
        change = workflow.apply(review["proposal_id"], approval=review["digest"])["change_id"]
        store.update("journal", change, {**store.load("journal", change), "state": "applying"})
    move_history(store, former_id(tmp_path, other_device(tmp_path)))
    with StateStore(policy) as store:
        workflow = ChangeWorkflow(policy, store)
        edit["base_hash"] = text_hash("x = 2\n")
        review = workflow.propose([{**edit, "content": "x = 3\n"}], rationale="Edit")
        with pytest.raises(WorkbenchError, match="Recover the interrupted"):
            workflow.apply(review["proposal_id"], approval=review["digest"])
        workflow.rollback(change, approval=workflow.review_rollback(change)["digest"])
        assert (tmp_path / "app.py").read_text() == "x = 1\n"
