from __future__ import annotations

import asyncio
import io
import json
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx2 as httpx
import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from starlette.testclient import TestClient

from kontomierz_mcp.audit import configure_audit_sink
from kontomierz_mcp.config import HttpPrincipalPolicy, Settings
from kontomierz_mcp.mock_backend import MockKontomierzClient
from kontomierz_mcp.server import build_kernel, create_http_app

TOKEN = "b" * 32


class SpyKernel:
    def __init__(self) -> None:
        self.invoke_calls = 0
        self.readiness_calls = 0
        self.closed = False

    async def invoke(self, name: str, arguments: dict[str, Any], *, context: Any = None) -> dict[str, Any]:
        del name, arguments, context
        self.invoke_calls += 1
        return {"data": {}, "_meta": {}}

    async def readiness(self) -> bool:
        self.readiness_calls += 1
        return True

    async def close(self) -> None:
        self.closed = True


def settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "api_key": "",
        "mock_data": True,
        "transport": "streamable-http",
        "host": "127.0.0.1",
        "port": 9101,
        "http_auth_token": TOKEN,
        "http_principal": "operator:http-security-test",
        "http_max_request_body_bytes": 256,
    }
    values.update(overrides)
    result = Settings(**values)
    result.validate()
    return result


def request_headers(**extra: str) -> dict[str, str]:
    headers = {
        "authorization": f"Bearer {TOKEN}",
        "content-type": "application/json",
        "accept": "application/json",
    }
    headers.update(extra)
    return headers


def test_final_http_app_rejects_bad_host_origin_and_oversized_body_before_kernel_io() -> None:
    kernel = SpyKernel()
    app = create_http_app(settings(), kernel=kernel)  # type: ignore[arg-type]

    with TestClient(app, base_url="http://127.0.0.1:9101") as client:
        bad_host = client.post(
            "/mcp",
            headers=request_headers(host="evil.example"),
            content=b"{}",
        )
        assert bad_host.status_code == 421
        assert kernel.invoke_calls == 0

        bad_origin = client.post(
            "/mcp",
            headers=request_headers(origin="https://evil.example"),
            content=b"{}",
        )
        assert bad_origin.status_code == 403
        assert kernel.invoke_calls == 0

        oversized = client.post(
            "/mcp",
            headers=request_headers(),
            content=b"x" * 257,
        )
        assert oversized.status_code == 413
        assert kernel.invoke_calls == 0


def test_final_http_app_rejects_missing_wrong_or_duplicate_bearer_before_kernel_io() -> None:
    kernel = SpyKernel()
    app = create_http_app(settings(), kernel=kernel)  # type: ignore[arg-type]

    with TestClient(app, base_url="http://127.0.0.1:9101") as client:
        missing = client.post(
            "/mcp",
            headers={"content-type": "application/json", "accept": "application/json"},
            content=b"{}",
        )
        assert missing.status_code == 401
        assert kernel.invoke_calls == 0

        wrong = client.post(
            "/mcp",
            headers={
                "authorization": f"Bearer {'c' * 32}",
                "content-type": "application/json",
                "accept": "application/json",
            },
            content=b"{}",
        )
        assert wrong.status_code == 401
        assert kernel.invoke_calls == 0

        duplicate = client.post(
            "/mcp",
            headers=[
                ("authorization", f"Bearer {TOKEN}"),
                ("authorization", f"Bearer {TOKEN}"),
                ("content-type", "application/json"),
                ("accept", "application/json"),
            ],
            content=b"{}",
        )
        assert duplicate.status_code == 401
        assert kernel.invoke_calls == 0


def test_unknown_paths_return_404_without_authentication_or_kernel_io() -> None:
    kernel = SpyKernel()
    app = create_http_app(settings(), kernel=kernel)  # type: ignore[arg-type]

    with TestClient(app, base_url="http://127.0.0.1:9101") as client:
        root = client.get("/")
        assert root.status_code == 404

        unknown = client.get("/no/such/route")
        assert unknown.status_code == 404

        assert kernel.invoke_calls == 0
        assert kernel.readiness_calls == 0

        assert client.get("/health/ready").status_code == 401
        missing = client.post(
            "/mcp",
            headers={"content-type": "application/json", "accept": "application/json"},
            content=b"{}",
        )
        assert missing.status_code == 401
        assert kernel.invoke_calls == 0
        assert kernel.readiness_calls == 0


def test_live_is_public_but_ready_authenticates_before_dependency_probe() -> None:
    kernel = SpyKernel()
    app = create_http_app(settings(), kernel=kernel)  # type: ignore[arg-type]

    with TestClient(app, base_url="http://127.0.0.1:9101") as client:
        live = client.get("/health/live")
        assert live.status_code == 200
        assert kernel.readiness_calls == 0

        missing = client.get("/health/ready")
        assert missing.status_code == 401
        assert kernel.readiness_calls == 0

        wrong = client.get("/health/ready", headers={"authorization": f"Bearer {'c' * 32}"})
        assert wrong.status_code == 401
        assert kernel.readiness_calls == 0

        ready = client.get("/health/ready", headers={"authorization": f"Bearer {TOKEN}"})
        assert ready.status_code == 200
        assert kernel.readiness_calls == 1


# ---------------------------------------------------------------------------
# Principal-scoped shared deployment boundary (issue #15)
# Synthetic mock data only; every assertion counts real backend calls.
# ---------------------------------------------------------------------------

DIAGNOSTIC_TOKEN = "d" * 32
OPERATOR_TOKEN = "o" * 32
DESTRUCTIVE_TOKEN = "x" * 32

_MUTATING_METHODS = (
    "create_wallet",
    "update_wallet",
    "destroy_wallet",
    "create_money_transaction",
    "update_money_transaction",
    "delete_money_transaction",
    "create_budget",
    "update_budget",
    "delete_budget",
    "copy_budgets_from_last_month",
    "create_schedule",
    "update_schedule",
    "delete_schedule",
    "mark_schedule_paid",
    "mark_schedule_unpaid",
)


class CountingBackend(MockKontomierzClient):
    """Deterministic mock backend with per-method invocation counters."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: dict[str, int] = {method: 0 for method in _MUTATING_METHODS}
        self.read_calls = 0

    def _count(self, method: str) -> None:
        self.calls[method] = self.calls.get(method, 0) + 1

    def get_user_accounts(self) -> list[dict[str, object]]:
        self.read_calls += 1
        return super().get_user_accounts()

    def create_wallet(self, *args: object, **kwargs: object) -> dict[str, object]:
        self._count("create_wallet")
        return super().create_wallet(*args, **kwargs)  # type: ignore[arg-type]

    def destroy_wallet(self, wallet_id: int) -> bool:
        self._count("destroy_wallet")
        return super().destroy_wallet(wallet_id)

    def create_budget(self, *args: object, **kwargs: object) -> dict[str, object]:
        self._count("create_budget")
        return super().create_budget(*args, **kwargs)  # type: ignore[arg-type]

    def delete_budget(self, budget_id: int) -> bool:
        self._count("delete_budget")
        return super().delete_budget(budget_id)


def principal_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "api_key": "",
        "mock_data": True,
        "transport": "streamable-http",
        "host": "127.0.0.1",
        "port": 9101,
        "enable_write_operations": True,
        "http_principals": (
            HttpPrincipalPolicy(principal="shared-diagnostic", token=DIAGNOSTIC_TOKEN),
            HttpPrincipalPolicy(
                principal="shared-operator",
                token=OPERATOR_TOKEN,
                allowed_capabilities=("read", "write"),
            ),
        ),
    }
    values.update(overrides)
    result = Settings(**values)
    result.validate()
    return result


@asynccontextmanager
async def running_http_app(
    app_settings: Settings,
    backend: CountingBackend,
) -> AsyncIterator[int]:
    kernel = build_kernel(app_settings, backend)
    app = create_http_app(app_settings, kernel)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = int(probe.getsockname()[1])
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            await asyncio.sleep(0.02)
        yield port
    finally:
        server.should_exit = True
        await task
        await kernel.close()


def official_client(port: int, token: str):
    http_client = httpx.AsyncClient(headers={"Authorization": f"Bearer {token}"})
    transport = streamable_http_client(f"http://127.0.0.1:{port}/mcp", http_client=http_client)
    return Client(transport)


@pytest.mark.asyncio
async def test_diagnostic_read_reaches_backend_and_write_denied_before_io() -> None:
    backend = CountingBackend()
    stream = io.StringIO()
    configure_audit_sink(stream=stream, replace=True)
    try:
        async with running_http_app(principal_settings(), backend) as port:
            async with official_client(port, DIAGNOSTIC_TOKEN) as client:
                listing = await client.call_tool("list_accounts", {})
                assert listing.is_error is False
                assert backend.read_calls >= 1

                denied = await client.call_tool(
                    "create_wallet",
                    {"currency_balance": "1", "currency_name": "PLN"},
                )
                assert denied.is_error is True
                error = denied.structured_content["error"]
                assert error["code"] == "AUTHORIZATION_FAILED"
                assert error["retryable"] is False
                assert backend.calls["create_wallet"] == 0

        events = [json.loads(line) for line in stream.getvalue().splitlines() if line.strip()]
        denials = [e for e in events if e["result_category"] == "AUTHORIZATION_FAILED"]
        successes = [e for e in events if e["result_category"] == "SUCCESS"]
        assert len(denials) == 1
        assert denials[0]["tool_name"] == "create_wallet"
        assert denials[0]["authorization_decision"] == "initial:denied"
        assert denials[0]["capability_class"] == "write"
        assert successes, "diagnostic read should be audited as success"
    finally:
        configure_audit_sink(replace=True)


@pytest.mark.asyncio
async def test_per_principal_discovery_projection_matches_caller_authority() -> None:
    backend = CountingBackend()
    async with running_http_app(principal_settings(), backend) as port:
        async with official_client(port, DIAGNOSTIC_TOKEN) as diagnostic:
            diagnostic_tools = {tool.name for tool in (await diagnostic.list_tools()).tools}
        async with official_client(port, OPERATOR_TOKEN) as operator:
            operator_tools = {tool.name for tool in (await operator.list_tools()).tools}

    from kontomierz_mcp.manifests import TOOL_DEFINITIONS

    read_tools = {
        name for name, definition in TOOL_DEFINITIONS.items() if definition.manifest.side_effects in {"read", "none"}
    }
    assert diagnostic_tools == read_tools
    assert operator_tools == set(TOOL_DEFINITIONS) - {
        name for name, definition in TOOL_DEFINITIONS.items() if definition.manifest.side_effects == "destructive"
    }


@pytest.mark.asyncio
async def test_operator_write_requires_independent_write_gate() -> None:
    backend = CountingBackend()
    async with running_http_app(principal_settings(enable_write_operations=False), backend) as port:
        async with official_client(port, OPERATOR_TOKEN) as client:
            denied = await client.call_tool(
                "create_wallet",
                {"currency_balance": "1", "currency_name": "PLN"},
            )
            assert denied.is_error is True
            assert denied.structured_content["error"]["code"] == "AUTHORIZATION_FAILED"
            assert backend.calls["create_wallet"] == 0

    backend_two = CountingBackend()
    async with running_http_app(principal_settings(enable_write_operations=True), backend_two) as port:
        async with official_client(port, OPERATOR_TOKEN) as client:
            allowed = await client.call_tool(
                "create_wallet",
                {"currency_balance": "1", "currency_name": "PLN"},
            )
            assert allowed.is_error is False
            assert backend_two.calls["create_wallet"] == 1


@pytest.mark.asyncio
async def test_destructive_capability_and_resource_restrictions_remain_per_principal() -> None:
    destructive_settings = principal_settings(
        http_principals=(
            HttpPrincipalPolicy(principal="shared-diagnostic", token=DIAGNOSTIC_TOKEN),
            HttpPrincipalPolicy(
                principal="shared-operator",
                token=OPERATOR_TOKEN,
                allowed_capabilities=("read", "write", "destructive"),
                allowed_destructive_capabilities=("delete_budget",),
                allowed_destructive_resources=("budget:201",),
            ),
        )
    )
    backend = CountingBackend()
    async with running_http_app(destructive_settings, backend) as port:
        # Diagnostic principal: destructive denial is class-level, no backend I/O.
        async with official_client(port, DIAGNOSTIC_TOKEN) as client:
            denied = await client.call_tool("delete_budget", {"budget_id": 201})
            assert denied.is_error is True
            assert denied.structured_content["error"]["code"] == "AUTHORIZATION_FAILED"
            assert backend.calls["delete_budget"] == 0

        # Operator principal: exact allowlisted resource is authorized.
        async with official_client(port, OPERATOR_TOKEN) as client:
            allowed = await client.call_tool("delete_budget", {"budget_id": 201})
            assert allowed.is_error is False
            assert backend.calls["delete_budget"] == 1

            # Exact-resource policy still binds: a different budget id is denied.
            other = await client.call_tool("delete_budget", {"budget_id": 999})
            assert other.is_error is True
            assert other.structured_content["error"]["code"] == "AUTHORIZATION_FAILED"
            assert backend.calls["delete_budget"] == 1


@pytest.mark.asyncio
async def test_concurrent_principals_preserve_their_authorization_contexts() -> None:
    backend = CountingBackend()
    async with running_http_app(principal_settings(), backend) as port:
        async with official_client(port, DIAGNOSTIC_TOKEN) as diagnostic:
            async with official_client(port, OPERATOR_TOKEN) as operator:

                async def diagnostic_reads() -> object:
                    return await diagnostic.call_tool("list_accounts", {})

                async def operator_writes() -> object:
                    return await operator.call_tool(
                        "create_wallet",
                        {"currency_balance": "1", "currency_name": "PLN"},
                    )

                results = await asyncio.gather(diagnostic_reads(), operator_writes())

        assert results[0].is_error is False
        assert results[1].is_error is False
        assert backend.read_calls >= 1
        assert backend.calls["create_wallet"] == 1


@pytest.mark.asyncio
async def test_scoped_readiness_does_not_expose_other_principal_policy() -> None:
    destructive_settings = principal_settings(
        http_principals=(
            HttpPrincipalPolicy(principal="shared-diagnostic", token=DIAGNOSTIC_TOKEN),
            HttpPrincipalPolicy(
                principal="shared-operator",
                token=OPERATOR_TOKEN,
                allowed_capabilities=("read", "write", "destructive"),
                allowed_destructive_capabilities=("delete_budget",),
                allowed_destructive_resources=("budget:201",),
            ),
        )
    )
    backend = CountingBackend()
    async with running_http_app(destructive_settings, backend) as port:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as raw:
            diagnostic = await raw.get(
                "/health/ready",
                headers={"Authorization": f"Bearer {DIAGNOSTIC_TOKEN}"},
            )
            operator = await raw.get(
                "/health/ready",
                headers={"Authorization": f"Bearer {OPERATOR_TOKEN}"},
            )

    assert diagnostic.status_code == 200
    assert operator.status_code == 200
    diagnostic_document = diagnostic.json()
    operator_document = operator.json()

    assert diagnostic_document["granted_capabilities"] == ["read"]
    assert operator_document["granted_capabilities"] == ["read", "write", "destructive"]
    assert diagnostic_document["dimensions"]["write"] is False
    assert operator_document["dimensions"]["write"] is True

    serialized = json.dumps(diagnostic_document)
    assert "delete_budget" not in serialized
    assert "budget:201" not in serialized
    assert (
        diagnostic_document["runtime_identity"]["runtime_id"] == (operator_document["runtime_identity"]["runtime_id"])
    )
    identity = operator_document["runtime_identity"]
    assert identity["schema_version"] == 1
    assert identity["artifact_version"]
    assert identity["config_revision"].startswith("sha256:")
    assert identity["effective_settings_digest"] == identity["config_revision"]
    assert identity["instance_generation"]
    assert identity["started_at"]
