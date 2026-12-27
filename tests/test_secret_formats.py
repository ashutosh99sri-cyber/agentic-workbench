"""Business table: common credential formats are hidden, ordinary text stays readable."""

from __future__ import annotations

import pytest

from agentic_workbench.errors import WorkbenchError
from agentic_workbench.policy import WorkspacePolicy
from agentic_workbench.secrets import SecretRedactor

A = "Ab3" * 30
UPPER = "AB3D" * 10
# (case, line of code, the part nobody may see). Every value is invented.
HIDDEN = [
    ("AWS temporary key", 'boto("{}")', "ASIA" + UPPER[:16]),
    ("Stripe secret key", 'pay("{}")', "sk_" + "live_" + A[:24]),
    ("Stripe webhook secret", 'verify(body, "{}")', "whsec_" + A[:32]),
    ("Google API key", 'maps("{}")', "AIza" + A[:35]),
    (
        "Slack webhook",
        'HOOK = "https://hooks.slack.com/services/{}"',
        "T0AB12CD3/B0AB12CD3/" + A[:24],
    ),
    ("GitLab token", 'login("{}")', "glpat-" + A[:20]),
    ("npm token", 'publish("{}")', "npm_" + A[:36]),
    ("PyPI token", 'upload("{}")', "pypi-" + A[:60]),
    ("SendGrid key", 'mail("{}")', "SG." + A[:22] + "." + A[:43]),
    ("Hugging Face token", 'hub("{}")', "hf_" + A[:34]),
    ("Telegram bot token", 'bot("{}")', "1234567890:AA" + A[:33]),
    ("PostgreSQL address", 'DATABASE_URL = "postgresql://app:{}@db.example.com/shop"', A[:18]),
    ("MongoDB address", 'uri = "mongodb+srv://app:{}@db.example.com/shop"', A[:18]),
    ("Redis address without a user", 'broker = "redis://:{}@cache.example.com:6379/0"', A[:18]),
    ("HTTPS address", 'url = "https://app:{}@api.example.com/v1"', A[:18]),
    ("Basic authorization", 'h = {{"Authorization": "Basic {}"}}', A[:28] + "=="),
    ("Azure storage key", 'c = "AccountName=shop;AccountKey={};X=1"', A[:86] + "=="),
    ("Short setting name", 'db_pwd = "{}"', A[:18]),
    ("German setting name", 'passwort = "{}"', A[:18]),
    ("GitHub token", 'login("{}")', "ghp_" + A[:36]),
]
READABLE = [
    'url = "postgresql://db.example.com:5432/shop"',
    'url = "https://api.example.com:8443/v1/users"',
    "Basic understanding of internationalization is enough.",
    "See https://hooks.slack.com/ for the documentation.",
    "pip install pypi-attestations",
    "PWD=/home/user/project",
    "ratio = 1234567890:12",
    "ssh://git@example.com/team/repo.git",
]


@pytest.mark.parametrize(("case", "line", "value"), HIDDEN, ids=[row[0] for row in HIDDEN])
def test_common_credential_formats_are_hidden(case: str, line: str, value: str) -> None:
    redactor = SecretRedactor()
    text = line.format(value)
    assert value not in redactor.redact(text)
    assert redactor.contains_secret(text)


@pytest.mark.parametrize("text", READABLE)
def test_ordinary_text_stays_readable(text: str) -> None:
    assert SecretRedactor().redact(text) == text


@pytest.mark.parametrize("name", ["id_rsa", "id_ed25519", "id_ecdsa", "authorized_keys"])
def test_key_files_are_never_source(tmp_path, name: str) -> None:  # type: ignore[no-untyped-def]
    (tmp_path / name).write_text("invented")
    with pytest.raises(WorkbenchError) as error:
        WorkspacePolicy(tmp_path).read_source(name)
    assert error.value.code == "POLICY_DENIED"


@pytest.mark.parametrize("path", [".aws/config", ".ssh/config"])
def test_key_folders_are_never_source(tmp_path, path: str) -> None:  # type: ignore[no-untyped-def]
    (tmp_path / path).parent.mkdir()
    (tmp_path / path).write_text("invented")
    with pytest.raises(WorkbenchError) as error:
        WorkspacePolicy(tmp_path).read_source(path)
    assert error.value.code == "POLICY_DENIED"
