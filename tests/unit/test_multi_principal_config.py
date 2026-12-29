from __future__ import annotations

import json
from typing import Any

import pytest

from kontomierz_mcp.config import ConfigurationError, HttpPrincipalPolicy, Settings


def multi_principal_env(**extra: str) -> dict[str, str]:
    principals = {
        "shared-diagnostic": {"token": "d" * 32, "allowed_capabilities": ["read"]},
        "shared-operator": {
            "token": "o" * 32,
            "allowed_capabilities": ["read", "write"],
        },
    }
    return {
        "MCP_TRANSPORT": "streamable-http",
        "MCP_HTTP_PRINCIPALS": json.dumps(principals),
        "KONTOMIERZ_MOCK_DATA": "1",
        **extra,
    }


def test_multi_principal_settings_parse_and_bind_policies() -> None:
    settings = Settings.from_env(multi_principal_env(), env_file=None)
    assert settings.http_principals is not None
    assert len(settings.http_principals) == 2
    diagnostic = settings.http_policy_for("shared-diagnostic")
    operator = settings.http_policy_for("shared-operator")
    assert diagnostic is not None and diagnostic.allowed_capabilities == ("read",)
    assert operator is not None and operator.allowed_capabilities == ("read", "write")
    assert settings.http_policy_for("unknown-principal") is None


def test_default_capabilities_are_read_only() -> None:
    env = multi_principal_env()
    env["MCP_HTTP_PRINCIPALS"] = json.dumps({"solo": {"token": "s" * 32}})
    settings = Settings.from_env(env, env_file=None)
    policy = settings.http_policy_for("solo")
    assert policy is not None
    assert policy.allowed_capabilities == ("read",)
    assert policy.allowed_destructive_capabilities == ()


def test_legacy_single_principal_settings_still_resolve_policy() -> None:
    settings = Settings(
        api_key="",
        mock_data=True,
        transport="streamable-http",
        http_auth_token="t" * 32,
        http_principal="solo-operator",
        http_allowed_capabilities=("read", "write"),
    )
    settings.validate()
    policy = settings.http_policy_for("solo-operator")
    assert policy is not None
    assert policy.allowed_capabilities == ("read", "write")
    assert settings.http_policy_for("someone-else") is None


def test_multi_principal_rejects_legacy_variable_mixing() -> None:
    env = multi_principal_env(MCP_HTTP_AUTH_TOKEN="z" * 32)
    with pytest.raises(ConfigurationError, match="cannot be combined"):
        Settings.from_env(env, env_file=None)


@pytest.mark.parametrize(
    "payload",
    [
        "not-json",
        "[]",
        "{}",
        '{"": {"token": "' + "a" * 32 + '"}}',
        '{"p": {}}',
        '{"p": {"token": "short"}}',
        '{"p": {"token": "' + "a" * 32 + '"}, "q": {"token": "' + "a" * 32 + '"}}',
        '{"p": {"token": "' + "a" * 32 + '", "allowed_capabilities": ["banana"]}}',
        '{"p": {"token": "' + "a" * 32 + '", "allowed_capabilities": []}}',
        '{"p": {"token": "' + "a" * 32 + '", "allowed_destructive_capabilities": ["delete_budget"]}}',
    ],
)
def test_multi_principal_rejects_invalid_payloads(payload: str) -> None:
    env = {
        "MCP_TRANSPORT": "streamable-http",
        "MCP_HTTP_PRINCIPALS": payload,
        "KONTOMIERZ_MOCK_DATA": "1",
    }
    with pytest.raises(ConfigurationError):
        Settings.from_env(env, env_file=None)


def test_multi_principal_rejects_duplicate_principal_names_in_settings() -> None:
    # JSON object keys are unique, so duplicates can only arrive through direct construction.
    policy = HttpPrincipalPolicy(principal="dup", token="a" * 32)
    settings = Settings(
        api_key="",
        mock_data=True,
        transport="streamable-http",
        http_principals=(policy, HttpPrincipalPolicy(principal="dup", token="b" * 32)),
    )
    with pytest.raises(ConfigurationError, match="unique"):
        settings.validate()


def test_destructive_principal_requires_exact_allowlists() -> None:
    env = multi_principal_env()
    document: dict[str, Any] = json.loads(env["MCP_HTTP_PRINCIPALS"])
    document["shared-operator"]["allowed_capabilities"] = ["read", "write", "destructive"]
    env["MCP_HTTP_PRINCIPALS"] = json.dumps(document)
    with pytest.raises(ConfigurationError, match="destructive access requires"):
        Settings.from_env(env, env_file=None)


def test_effective_settings_digest_excludes_secrets_but_reflects_policy() -> None:
    base = Settings.from_env(multi_principal_env(), env_file=None)
    rotated = Settings.from_env(multi_principal_env(), env_file=None)
    assert base.effective_settings_digest == rotated.effective_settings_digest

    strict = multi_principal_env()
    document = json.loads(strict["MCP_HTTP_PRINCIPALS"])
    document["shared-operator"]["allowed_capabilities"] = ["read"]
    strict["MCP_HTTP_PRINCIPALS"] = json.dumps(document)
    changed = Settings.from_env(strict, env_file=None)
    assert changed.effective_settings_digest != base.effective_settings_digest

    serialized = base.effective_settings_digest
    assert serialized.startswith("sha256:")
    digest_document = json.dumps(base.http_principals, default=lambda p: p.public_document())
    assert ("d" * 32) not in digest_document
    assert ("o" * 32) not in digest_document


def test_multi_principal_requires_loopback_and_rejects_oversized_env() -> None:
    env = multi_principal_env(MCP_HOST="0.0.0.0")
    with pytest.raises(ConfigurationError, match="loopback"):
        Settings.from_env(env, env_file=None)

    oversized = multi_principal_env()
    oversized["MCP_HTTP_PRINCIPALS"] = json.dumps({"p": {"token": "a" * 32}}) + " " * (65 * 1024)
    with pytest.raises(ConfigurationError, match="size bound"):
        Settings.from_env(oversized, env_file=None)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("KONTOMIERZ_SOURCE_REVISION", "not-a-sha"),
        ("KONTOMIERZ_OCI_SOURCE_REVISION", "XYZ"),
        ("KONTOMIERZ_ARTIFACT_DIGEST", "sha256:short"),
        ("KONTOMIERZ_IMAGE_DIGEST", "deadbeef"),
    ],
)
def test_provenance_metadata_is_fail_closed(name: str, value: str) -> None:
    env = multi_principal_env(**{name: value})
    with pytest.raises(ConfigurationError):
        Settings.from_env(env, env_file=None)


def test_provenance_metadata_is_accepted_when_well_formed() -> None:
    env = multi_principal_env(
        KONTOMIERZ_SOURCE_REVISION="0123456789abcdef0123456789abcdef01234567",
        KONTOMIERZ_ARTIFACT_DIGEST="sha256:" + "3" * 64,
        KONTOMIERZ_IMAGE_DIGEST="sha256:" + "4" * 64,
    )
    settings = Settings.from_env(env, env_file=None)
    assert settings.source_revision == "0123456789abcdef0123456789abcdef01234567"
    assert settings.artifact_digest == "sha256:" + "3" * 64
    assert settings.image_digest == "sha256:" + "4" * 64


def test_validate_rejects_duplicate_tokens_in_constructed_settings() -> None:
    settings = Settings(
        api_key="",
        mock_data=True,
        transport="streamable-http",
        http_principals=(
            HttpPrincipalPolicy(principal="diagnostic", token="same-token-0000000000000000000000"),
            HttpPrincipalPolicy(
                principal="operator",
                token="same-token-0000000000000000000000",
                allowed_capabilities=("read", "write"),
            ),
        ),
    )
    with pytest.raises(ConfigurationError, match="unique"):
        settings.validate()


@pytest.mark.parametrize(
    "policy",
    [
        HttpPrincipalPolicy(principal="p", token="short"),
        HttpPrincipalPolicy(principal="p", token="a" * 32, allowed_capabilities=()),
        HttpPrincipalPolicy(principal="p", token="a" * 32, allowed_capabilities=("banana",)),
        HttpPrincipalPolicy(
            principal="p",
            token="a" * 32,
            allowed_capabilities=("read", "destructive"),
        ),
    ],
)
def test_validate_rejects_malformed_constructed_policies(policy: HttpPrincipalPolicy) -> None:
    settings = Settings(
        api_key="",
        mock_data=True,
        transport="streamable-http",
        http_principals=(policy,),
    )
    with pytest.raises(ConfigurationError):
        settings.validate()
