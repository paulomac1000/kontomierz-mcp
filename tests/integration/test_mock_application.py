from __future__ import annotations

import asyncio

import pytest

from kontomierz_mcp.config import HttpPrincipalPolicy, Settings
from kontomierz_mcp.kernel import InvocationKernel
from kontomierz_mcp.manifests import TOOL_MANIFESTS
from kontomierz_mcp.security import InvocationContext
from kontomierz_mcp.server import build_kernel


@pytest.mark.integration
@pytest.mark.asyncio
async def test_read_workflow_uses_stable_ids(readonly_kernel) -> None:
    listing = await readonly_kernel.invoke("list_transactions", {"page": 1, "per_page": 10})
    transaction_id = listing["data"]["items"][0]["id"]
    detail = await readonly_kernel.invoke("get_transaction", {"transaction_id": transaction_id})
    assert detail["data"]["id"] == transaction_id


@pytest.mark.integration
@pytest.mark.asyncio
async def test_mock_write_plan_execute_verify(write_kernel) -> None:
    created = await write_kernel.invoke(
        "create_transaction",
        {
            "client_assigned_id": "workflow-1",
            "currency_amount": "25.50",
            "currency_name": "PLN",
            "direction": "withdrawal",
            "name": "Mock workflow",
            "transaction_on": "2026-08-06",
        },
    )
    identifier = created["data"]["id"]
    verified = await write_kernel.invoke("get_transaction", {"transaction_id": identifier})
    assert verified["data"]["client_assigned_id"] == "workflow-1"
    deleted = await write_kernel.invoke("delete_transaction", {"transaction_id": identifier})
    assert deleted["data"]["deleted"] is True


@pytest.mark.integration
@pytest.mark.asyncio
async def test_capability_discovery_matches_kernel_catalog(readonly_kernel) -> None:
    result = await readonly_kernel.invoke("describe_kontomierz_capabilities", {"verbose": True})
    document = result["data"]
    assert set(document["tools"]) == set(TOOL_MANIFESTS)
    assert document["supported_transports"] == ["stdio", "streamable-http"]

    required_manifest_fields = (
        "name",
        "risk",
        "side_effects",
        "active_state",
        "idempotent",
        "retryable",
        "concurrent_safe",
    )
    for name, contract in document["tools"].items():
        manifest = contract["manifest"]
        assert manifest["name"] == name
        for field in required_manifest_fields:
            assert manifest[field] is not None

    assert {name for name, tool in document["tools"].items() if tool["manifest"]["active_state"] == "active"} == set(
        document["active_tools"]
    )


@pytest.mark.integration
@pytest.mark.asyncio
async def test_capability_discovery_defaults_to_compact_tool_summaries(readonly_kernel) -> None:
    import json

    result = await readonly_kernel.invoke("describe_kontomierz_capabilities", {})
    data = result["data"]

    assert data["detail"] == "compact"
    assert data["verbose"] is False
    assert set(data["tools"]) == set(TOOL_MANIFESTS)
    summary = data["tools"]["create_wallet"]
    assert summary["active_state"] in {"active", "disabled"}
    assert "manifest" not in summary
    assert "claim_evidence" not in json.dumps(data)
    assert len(json.dumps(data, ensure_ascii=False)) < 20_000
    assert all(isinstance(tool, str) for tool in data["active_tools"])

    expected_names = set(TOOL_MANIFESTS)
    assert set(data["active_tools"]) <= expected_names
    assert {name for name, tool_summary in data["tools"].items() if tool_summary["active_state"] == "active"} == set(
        data["active_tools"]
    )


@pytest.mark.integration
@pytest.mark.asyncio
async def test_capability_discovery_rejects_non_boolean_verbose(readonly_kernel) -> None:
    from kontomierz_mcp.errors import ApplicationError, ErrorCode

    with pytest.raises(ApplicationError) as captured:
        await readonly_kernel.invoke("describe_kontomierz_capabilities", {"verbose": "yes"})
    assert captured.value.code is ErrorCode.INVALID_PARAMETER
    assert captured.value.message == "verbose must be a boolean"


# ---------------------------------------------------------------------------
# Principal-scoped kernel semantics on the mock backend (issue #15)
# ---------------------------------------------------------------------------


def _shared_kernel_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "api_key": "",
        "mock_data": True,
        "transport": "streamable-http",
        "enable_write_operations": True,
        "http_principals": (
            HttpPrincipalPolicy(principal="mock-diagnostic", token="a" * 32),
            HttpPrincipalPolicy(
                principal="mock-operator",
                token="b" * 32,
                allowed_capabilities=("read", "write"),
            ),
        ),
    }
    values.update(overrides)
    settings = Settings(**values)
    settings.validate()
    return settings


def _kernel(**overrides: object) -> InvocationKernel:
    return build_kernel(_shared_kernel_settings(**overrides))


@pytest.mark.asyncio
async def test_diagnostic_principal_write_denial_names_capability_class(mock_client) -> None:
    kernel = _kernel()
    try:
        diagnostic = InvocationContext.authenticated_http("mock-diagnostic")
        with pytest.raises(Exception, match="capability class write is not allowed"):
            await kernel.invoke("create_wallet", {"currency_balance": "1", "currency_name": "PLN"}, context=diagnostic)
    finally:
        await kernel.close()


@pytest.mark.asyncio
async def test_unknown_http_principal_is_denied_before_io(mock_client) -> None:
    kernel = _kernel()
    try:
        intruder = InvocationContext.authenticated_http("unconfigured-principal")
        with pytest.raises(Exception, match="HTTP principal is not bound to this deployment"):
            await kernel.invoke("list_accounts", {}, context=intruder)
    finally:
        await kernel.close()


@pytest.mark.asyncio
async def test_interleaved_principal_invocations_keep_distinct_authorization(mock_client) -> None:
    kernel = _kernel()
    try:
        diagnostic = InvocationContext.authenticated_http("mock-diagnostic")
        operator = InvocationContext.authenticated_http("mock-operator")

        outcomes = await asyncio.gather(
            kernel.invoke("list_accounts", {}, context=operator),
            kernel.invoke("create_wallet", {"currency_balance": "1", "currency_name": "PLN"}, context=diagnostic),
            kernel.invoke("list_accounts", {}, context=operator),
            return_exceptions=True,
        )
        assert isinstance(outcomes[0], dict)
        assert isinstance(outcomes[1], Exception)
        assert isinstance(outcomes[2], dict)
    finally:
        await kernel.close()


@pytest.mark.asyncio
async def test_pre_io_revalidation_denies_revoked_principal_binding(mock_client) -> None:
    kernel = _kernel()
    try:
        operator = InvocationContext.authenticated_http("mock-operator")
        original_revalidate = kernel._authorization.revalidate

        def revoked_revalidate(decision, context, manifest, arguments):  # type: ignore[no-untyped-def]
            revoked = InvocationContext.authenticated_http("mock-diagnostic")
            return original_revalidate(decision, revoked, manifest, arguments)

        kernel._authorization.revalidate = revoked_revalidate  # type: ignore[method-assign]
        with pytest.raises(Exception, match="Authorization binding changed before operation I/O"):
            await kernel.invoke(
                "create_wallet",
                {"currency_balance": "1", "currency_name": "PLN"},
                context=operator,
            )
    finally:
        await kernel.close()


@pytest.mark.asyncio
async def test_readiness_is_caller_scoped_on_one_shared_dependency_state(mock_client) -> None:
    kernel = _kernel()
    try:
        diagnostic = InvocationContext.authenticated_http("mock-diagnostic")
        operator = InvocationContext.authenticated_http("mock-operator")

        first = await kernel.readiness_for(diagnostic)
        second = await kernel.readiness_for(operator)
        assert first["granted_capabilities"] == ["read"]
        assert second["granted_capabilities"] == ["read", "write"]
        assert first["dimensions"]["write"] is False
        assert second["dimensions"]["write"] is True
        assert "delete_budget" not in str(first)
        # One dependency probe result feeds health, discovery, and invocation gating.
        assert first["dependency_state"] == second["dependency_state"] == "ready"

        third = await kernel.readiness_for(operator)
        assert third == second

        await kernel.close()
        after_close = await kernel.readiness_for(operator)
        assert after_close["status"] == "not-ready"
        assert after_close["dimensions"]["process"] is False
        assert await kernel.readiness() is False
    finally:
        await kernel.close()


@pytest.mark.asyncio
async def test_runtime_identity_contract_is_stable_and_non_secret(mock_client) -> None:
    kernel = _kernel()
    try:
        identity_one = kernel.runtime_identity()
        identity_two = kernel.runtime_identity()

        for field in (
            "schema_version",
            "runtime_id",
            "source_revision",
            "artifact_digest",
            "artifact_version",
            "config_revision",
            "instance_generation",
            "started_at",
            "image_digest",
            "image_digest_source",
            "oci_source_revision",
            "core_version",
            "effective_settings_digest",
        ):
            assert field in identity_one
        assert identity_one == identity_two
        assert identity_one["schema_version"] == 1
        assert identity_one["core_version"] == identity_one["artifact_version"]
        assert identity_one["config_revision"].startswith("sha256:")
        assert identity_one["image_digest"] is None
        assert identity_one["image_digest_source"] == "not-observed"
        serialized = str(identity_one)
        assert "a" * 32 not in serialized and "b" * 32 not in serialized

        unconfigured = Settings(api_key="", mock_data=True)
        assert unconfigured.effective_settings_digest != kernel._settings.effective_settings_digest
    finally:
        await kernel.close()


@pytest.mark.asyncio
async def test_runtime_identity_binds_operator_declared_provenance(mock_client) -> None:
    kernel = _kernel(
        source_revision="0123456789abcdef0123456789abcdef01234567",
        oci_source_revision="fedcba9876543210fedcba9876543210fedcba98",
        artifact_digest="sha256:" + "1" * 64,
        image_digest="sha256:" + "2" * 64,
    )
    try:
        identity = kernel.runtime_identity()
        assert identity["source_revision"] == "0123456789abcdef0123456789abcdef01234567"
        assert identity["oci_source_revision"] == "fedcba9876543210fedcba9876543210fedcba98"
        assert identity["artifact_digest"] == "sha256:" + "1" * 64
        assert identity["image_digest"] == "sha256:" + "2" * 64
        assert identity["image_digest_source"] == "operator-declared"
        assert set(identity["provenance_refs"]) == {
            "env:KONTOMIERZ_SOURCE_REVISION",
            "env:KONTOMIERZ_OCI_SOURCE_REVISION",
            "env:KONTOMIERZ_ARTIFACT_DIGEST",
            "env:KONTOMIERZ_IMAGE_DIGEST",
        }
    finally:
        await kernel.close()
