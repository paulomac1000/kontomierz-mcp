from __future__ import annotations

import asyncio
import json
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx2
import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from kontomierz_mcp.authorization import AUTHORIZATION_POLICY_VERSION
from kontomierz_mcp.config import HttpPrincipalPolicy, Settings
from kontomierz_mcp.manifests import TOOL_DEFINITIONS
from kontomierz_mcp.server import build_kernel, build_server, create_http_app

pytestmark = pytest.mark.sdk


def _input_schema(tool) -> dict[str, object]:
    # MCP wire models may expose the protocol alias or the Python field name.
    schema = getattr(tool, "inputSchema", None)
    if schema is None:
        schema = tool.input_schema
    return schema


@pytest.mark.asyncio
async def test_official_in_memory_discovery_matches_governed_catalog() -> None:
    settings = Settings(api_key="", mock_data=True, enable_write_operations=False)
    server = build_server(settings)
    async with Client(server) as client:
        listing = await client.list_tools()

    discovered = {tool.name: tool for tool in listing.tools}
    assert set(discovered) == set(TOOL_DEFINITIONS)
    for name, definition in TOOL_DEFINITIONS.items():
        tool = discovered[name]
        assert tool.description == definition.description
        schema = _input_schema(tool)
        properties = schema.get("properties", {})
        assert set(properties) == {parameter.name for parameter in definition.parameters}
        assert tuple(schema.get("required", ())) == definition.required_parameters
        for parameter in definition.parameters:
            assert properties[parameter.name]["description"] == parameter.description
            if not parameter.required and "default" in properties[parameter.name]:
                assert properties[parameter.name]["default"] == parameter.default


@pytest.mark.asyncio
async def test_official_in_memory_capability_document_has_full_active_state() -> None:
    settings = Settings(api_key="", mock_data=True, enable_write_operations=False)
    server = build_server(settings)
    async with Client(server) as client:
        result = await client.call_tool("describe_kontomierz_capabilities", {"verbose": True})

    assert result.is_error is False
    document = result.structured_content["data"]
    assert document["schema_version"] == "3.0.0"
    assert document["detail"] == "full"
    assert document["supported_component_count"] == len(TOOL_DEFINITIONS)
    assert set(document["tools"]) == set(TOOL_DEFINITIONS)
    assert document["tools"]["create_wallet"]["manifest"]["active_state"] == "disabled"
    assert document["tools"]["list_accounts"]["manifest"]["active_state"] == "active"
    assert document["profile"] == "local-process-principal"
    assert document["authorization_policy"] == AUTHORIZATION_POLICY_VERSION
    assert document["tools"]["destroy_wallet"]["manifest"]["active_state"] == "disabled"


@pytest.mark.asyncio
async def test_official_in_memory_client_reads_structured_error() -> None:
    settings = Settings(api_key="", mock_data=True, enable_write_operations=False)
    server = build_server(settings)
    async with Client(server) as client:
        result = await client.call_tool(
            "create_wallet",
            {"currency_balance": "1", "currency_name": "PLN"},
        )
    assert result.is_error is True
    assert result.structured_content is not None
    error = result.structured_content["error"]
    assert error["code"] == "AUTHORIZATION_FAILED"
    assert error["retryable"] is False
    text = result.content[0].text
    assert json.loads(text) == result.structured_content
    assert "secret" not in text.lower()


# ---------------------------------------------------------------------------
# Principal-aware discovery over the authenticated HTTP boundary (issue #15)
# ---------------------------------------------------------------------------

_DIAGNOSTIC_TOKEN = "e" * 32
_OPERATOR_TOKEN = "f" * 32


def _shared_http_settings() -> Settings:
    settings = Settings(
        api_key="",
        mock_data=True,
        transport="streamable-http",
        enable_write_operations=True,
        http_principals=(
            HttpPrincipalPolicy(principal="sdk-diagnostic", token=_DIAGNOSTIC_TOKEN),
            HttpPrincipalPolicy(
                principal="sdk-operator",
                token=_OPERATOR_TOKEN,
                allowed_capabilities=("read", "write"),
            ),
        ),
    )
    settings.validate()
    return settings


@asynccontextmanager
async def _running_shared_server() -> AsyncIterator[int]:
    app_settings = _shared_http_settings()
    kernel = build_kernel(app_settings)
    app = create_http_app(app_settings, kernel)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = int(probe.getsockname()[1])
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    task = asyncio.create_task(server.serve())
    try:
        deadline = asyncio.get_running_loop().time() + 30
        while not server.started:
            if task.done():
                task.result()
                raise RuntimeError("HTTP server task finished before startup completed")
            if asyncio.get_running_loop().time() > deadline:
                raise TimeoutError("HTTP server did not start within the startup deadline")
            await asyncio.sleep(0.02)
        yield port
    finally:
        server.should_exit = True
        await task
        await kernel.close()


async def _official_session(port: int, token: str):
    http_client = httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"})
    transport = streamable_http_client(f"http://127.0.0.1:{port}/mcp", http_client=http_client)
    return Client(transport)


@pytest.mark.asyncio
async def test_official_http_discovery_is_scoped_per_principal() -> None:
    async with _running_shared_server() as port:
        async with await _official_session(port, _DIAGNOSTIC_TOKEN) as diagnostic:
            diagnostic_listing = await diagnostic.list_tools()
            diagnostic_capabilities = await diagnostic.call_tool("describe_kontomierz_capabilities", {"verbose": True})
        async with await _official_session(port, _OPERATOR_TOKEN) as operator:
            operator_listing = await operator.list_tools()
            operator_capabilities = await operator.call_tool("describe_kontomierz_capabilities", {"verbose": True})

    diagnostic_names = {tool.name for tool in diagnostic_listing.tools}
    operator_names = {tool.name for tool in operator_listing.tools}

    unauthorized = {
        name
        for name, definition in TOOL_DEFINITIONS.items()
        if definition.manifest.side_effects not in {"read", "none"}
    }
    assert unauthorized <= set(TOOL_DEFINITIONS)
    assert diagnostic_names.isdisjoint(unauthorized)
    assert operator_names == set(TOOL_DEFINITIONS) - {
        name for name, definition in TOOL_DEFINITIONS.items() if definition.manifest.side_effects == "destructive"
    }

    # tools/list and describe_kontomierz_capabilities agree on effective caller authority.
    diagnostic_document = diagnostic_capabilities.structured_content["data"]
    operator_document = operator_capabilities.structured_content["data"]
    diagnostic_active = {
        name for name, tool in diagnostic_document["tools"].items() if tool["manifest"]["active_state"] == "active"
    }
    operator_active = {
        name for name, tool in operator_document["tools"].items() if tool["manifest"]["active_state"] == "active"
    }
    assert diagnostic_active == set(diagnostic_names)
    assert operator_active == set(operator_names)
    assert diagnostic_document["http_allowed_capabilities"] == ["read"]
    assert operator_document["http_allowed_capabilities"] == ["read", "write"]
    assert (
        diagnostic_document["runtime_identity"]["runtime_id"] == (operator_document["runtime_identity"]["runtime_id"])
    )
