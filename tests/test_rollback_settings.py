"""A settings edit must not strand an applied or interrupted change."""

from dataclasses import replace
from pathlib import Path

import pytest

from agentic_workbench.changes import ChangeWorkflow
from agentic_workbench.config import Config
from agentic_workbench.errors import WorkbenchError
from agentic_workbench.models import Grant, text_hash
from agentic_workbench.policy import WorkspacePolicy
from agentic_workbench.state import StateStore

SKILLS = [{"name": "one", "hash": "a" * 64}]


@pytest.fixture
def opened(tmp_path):
    (tmp_path / "app.py").write_text("x = 1\n")
    stores = []

    def build(config=None, *, write=True, skills=()):
        policy = WorkspacePolicy(tmp_path, config, grants=Grant(write=write))
        stores.append(StateStore(policy))
        return ChangeWorkflow(policy, stores[-1], skill_pins=lambda: list(skills))

    yield build
    for store in stores:
        store.close()


def retention(days: int) -> Config:
    config = Config()
    return replace(config, state=replace(config.state, retention_days=days))


def propose(workflow, before, after):
    return workflow.propose(
        [{"path": "app.py", "base_hash": text_hash(before), "content": after, "delete": False}],
        rationale="Edit",
    )


def applied(workflow) -> str:
    review = propose(workflow, "x = 1\n", "x = 2\n")
    return workflow.apply(review["proposal_id"], approval=review["digest"])["change_id"]


@pytest.mark.parametrize("changed", [{"config": retention(31)}, {"skills": SKILLS}])
def test_change_can_be_rolled_back_after_a_settings_or_skill_edit(opened, tmp_path: Path, changed):
    change = applied(opened())
    workflow = opened(**changed)
    with pytest.raises(WorkbenchError, match="APPROVAL_REQUIRED"):
        workflow.rollback(change)
    workflow.rollback(change, approval=workflow.review_rollback(change)["digest"])
    assert (tmp_path / "app.py").read_text() == "x = 1\n"
    with pytest.raises(WorkbenchError, match="no longer eligible"):
        workflow.review_rollback(change)


def test_interrupted_change_can_be_recovered_after_a_settings_edit(opened, tmp_path):
    workflow = opened()
    change = applied(workflow)
    journal = workflow.store.load("journal", change)
    workflow.store.update("journal", change, {**journal, "state": "applying"})
    workflow = opened(retention(31))
    review = propose(workflow, "x = 2\n", "x = 3\n")
    with pytest.raises(WorkbenchError, match="Recover the interrupted"):
        workflow.apply(review["proposal_id"], approval=review["digest"])
    workflow.rollback(change, approval=workflow.review_rollback(change)["digest"])
    review = propose(workflow, "x = 1\n", "x = 3\n")
    workflow.apply(review["proposal_id"], approval=review["digest"])
    assert (tmp_path / "app.py").read_text() == "x = 3\n"


@pytest.mark.parametrize("changed", [{"config": retention(31)}, {"skills": SKILLS}])
def test_rollback_approval_is_bound_to_the_settings_it_was_reviewed_under(
    opened, tmp_path, changed
):
    workflow = opened()
    change = applied(workflow)
    digest = workflow.review_rollback(change)["digest"]
    with pytest.raises(WorkbenchError, match="APPROVAL_REQUIRED"):
        opened(**changed).rollback(change, approval=digest)
    assert (tmp_path / "app.py").read_text() == "x = 2\n"


def test_rollback_obeys_current_exclusions_and_write_grant(opened, tmp_path):
    change = applied(opened())
    config = Config()
    excluded = opened(replace(config, policy=replace(config.policy, excludes=("app.py",))))
    with pytest.raises(WorkbenchError, match="POLICY_DENIED"):
        excluded.review_rollback(change)
    reader = opened(write=False)
    with pytest.raises(WorkbenchError, match="POLICY_DENIED"):
        reader.rollback(change, approval=reader.review_rollback(change)["digest"])
    assert (tmp_path / "app.py").read_text() == "x = 2\n"


def test_proposal_stays_bound_to_the_settings_it_was_reviewed_under(opened):
    review = propose(opened(), "x = 1\n", "x = 2\n")
    with pytest.raises(WorkbenchError, match="STALE"):
        opened(retention(31)).apply(review["proposal_id"], approval=review["digest"])
