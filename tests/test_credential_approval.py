"""A project may name a credential variable; only the host can approve sending it."""

from __future__ import annotations

import getpass
import json
import os
from pathlib import Path
from typing import Any

import pytest

from agentic_workbench import cli
from agentic_workbench.config import Config, ProviderConfig
from agentic_workbench.errors import WorkbenchError
from agentic_workbench.models import Grant
from agentic_workbench.policy import WorkspacePolicy
from agentic_workbench.providers_openai import OpenAIProvider
from agentic_workbench.sdk import Workbench

# Invented values; no request leaves the test process.
OTHER = "invented-other-service-value-0001"
NAME = "OTHER_SERVICE_AUTH"


@pytest.fixture
def sent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    pytest.importorskip("openai")
    httpx = pytest.importorskip("httpx2")
    (tmp_path / "app.py").write_text("def total():\n    return 1\n")
    state = tmp_path / ".agentic"
    state.mkdir(mode=0o700)
    (state / "config.toml").write_text(
        f'[provider]\nname = "openai"\nmodel = "fixture-model"\ncredential_env = "{NAME}"\n'
    )
    monkeypatch.setenv(NAME, OTHER)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    headers: list[str] = []

    def handle(request: Any) -> Any:
        headers.append(request.headers["authorization"])
        return httpx.Response(401, json={"error": {"message": "fixture"}})

    original = OpenAIProvider.__init__

    def init(self: OpenAIProvider, policy: WorkspacePolicy, **options: Any) -> None:
        original(self, policy, **{**options, "transport": httpx.MockTransport(handle)})

    monkeypatch.setattr(OpenAIProvider, "__init__", init)
    return headers


def test_project_configuration_cannot_select_another_credential(
    tmp_path: Path, sent: list[str]
) -> None:
    with (
        Workbench(tmp_path, grants=Grant(network=True)) as workbench,
        pytest.raises(WorkbenchError) as error,
    ):
        workbench.run_agent("intelligence", "Review total")
    assert error.value.code == "POLICY_DENIED" and NAME in str(error.value)
    assert sent == []


def test_host_grant_approves_the_exact_name(tmp_path: Path, sent: list[str]) -> None:
    grants = Grant(network=True, credential_envs=(NAME,))
    with Workbench(tmp_path, grants=grants) as workbench, pytest.raises(WorkbenchError):
        workbench.run_agent("intelligence", "Review total")
    assert sent == [f"Bearer {OTHER}"]


def _explain(root: Path, *extra: str) -> list[str]:
    return ["explain", "app.py", "--root", str(root), "--allow-network", *extra]


def test_cli_refuses_and_explains_the_approval(
    tmp_path: Path, sent: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(_explain(tmp_path)) != 0
    error = json.loads(capsys.readouterr().out)["error"]
    assert error["code"] == "POLICY_DENIED" and f"--credential-env {NAME}" in error["message"]
    assert sent == []


def test_cli_option_approves_and_redacts(
    tmp_path: Path, sent: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    cli.main(_explain(tmp_path, "--credential-env", NAME))
    captured = capsys.readouterr()
    assert sent == [f"Bearer {OTHER}"]
    assert OTHER not in captured.out + captured.err


def test_cli_option_replaces_the_project_choice(
    tmp_path: Path, sent: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    value = "invented-host-choice-value-0002"
    monkeypatch.setenv("HOST_CHOICE", value)
    seen: list[str] = []
    run = Workbench.explain

    def explain(self: Workbench, target: str) -> dict[str, Any]:
        seen.append(self.policy.redactor.redact(value))
        return run(self, target)

    monkeypatch.setattr(Workbench, "explain", explain)
    cli.main(_explain(tmp_path, "--credential-env", "HOST_CHOICE"))
    assert sent == [f"Bearer {value}"]
    assert seen == ["[REDACTED]"]


def test_prompted_key_never_fills_an_unapproved_variable(
    tmp_path: Path, sent: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr(getpass, "getpass", lambda prompt: pytest.fail("must refuse first"))
    assert cli.main(_explain(tmp_path, "--prompt-key")) != 0
    assert os.environ[NAME] == OTHER and sent == []


def test_default_grant_keeps_existing_policy_fingerprints(tmp_path: Path) -> None:
    config = Config(provider=ProviderConfig())
    default = WorkspacePolicy(tmp_path, config, grants=Grant())
    custom = WorkspacePolicy(tmp_path, config, grants=Grant(credential_envs=(NAME,)))
    from dataclasses import asdict

    from agentic_workbench.models import canonical_hash

    # The value stored in tasks that were paused before this field existed.
    grants = {key: value for key, value in asdict(Grant()).items() if key != "credential_envs"}
    earlier = {
        "workspace": default.workspace_id,
        "config": config.fingerprint,
        "grants": grants,
    }
    assert default.fingerprint == canonical_hash(earlier)
    assert custom.fingerprint != default.fingerprint


@pytest.mark.parametrize("names", [["A"], ("bad name",), ("",), (1,)])
def test_grant_rejects_invalid_names(names: Any) -> None:
    with pytest.raises(WorkbenchError):
        Grant(credential_envs=names)
