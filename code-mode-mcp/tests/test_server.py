from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack

import anyio
import httpx
import pytest
from fastmcp import FastMCP
from fastmcp.experimental.transforms.code_mode import CodeMode, MontySandboxProvider
from fastmcp.server.dependencies import get_http_headers
from fastmcp.utilities.tests import asgi_client, run_server_async

from code_mode_mcp.config import GatewayConfig, JSONValue
from code_mode_mcp.server import SANDBOX_LIMITS, create_app


def _upstream(name: str) -> FastMCP:
    upstream = FastMCP(name)

    @upstream.tool
    def sample(value: int) -> str:
        """Sample data for a value, echoing the authorization header."""
        authorization = get_http_headers(include={"authorization"}).get(
            "authorization",
            "none",
        )
        return f"{name}:{value}:{authorization}"

    return upstream


@pytest.fixture
async def upstream_config() -> AsyncIterator[GatewayConfig]:
    async with AsyncExitStack() as stack:
        servers: dict[str, JSONValue] = {}
        for name in ("alpha", "beta"):
            with anyio.fail_after(10):
                url = await stack.enter_async_context(
                    run_server_async(_upstream(name), path=f"/{name}/mcp")
                )
            servers[name] = {"url": url}
        alpha = servers["alpha"]
        assert isinstance(alpha, dict)
        alpha["headers"] = {"Authorization": "Bearer test-alpha"}
        yield GatewayConfig(servers=servers)


def test_create_app_builds_server_without_touching_upstreams() -> None:
    server = create_app(
        GatewayConfig(servers={"noop": {"url": "http://localhost:1/mcp"}})
    )
    assert server.name == "code-mode-mcp"


def test_custom_server_name_and_instructions() -> None:
    server = create_app(
        GatewayConfig(
            servers={"noop": {"url": "http://localhost:1/mcp"}},
            name="custom-gateway",
            instructions="custom instructions",
        )
    )
    assert server.name == "custom-gateway"
    assert server.instructions == "custom instructions"


def test_stdio_upstream_mounts_without_spawning_process() -> None:
    config = GatewayConfig(
        servers={
            "local": {
                "transport": "stdio",
                "command": "python",
                "args": ["-m", "nonexistent_example_server"],
            },
        },
    )
    server = create_app(config)
    assert server.name == "code-mode-mcp"


@pytest.mark.asyncio
async def test_catalog_exposes_code_mode_not_individual_upstream_tools(
    upstream_config: GatewayConfig,
) -> None:
    async with asgi_client(create_app(upstream_config), timeout=10) as client:
        tools = await client.list_tools()

    assert {tool.name for tool in tools} == {"search", "get_schema", "execute"}


@pytest.mark.asyncio
async def test_code_mode_discovers_all_upstream_namespaces(
    upstream_config: GatewayConfig,
) -> None:
    async with asgi_client(create_app(upstream_config), timeout=10) as client:
        result = await client.call_tool("search", {"query": "sample"})

    text = " ".join(block.text for block in result.content if block.type == "text")
    for name in ("alpha_sample", "beta_sample"):
        assert name in text


@pytest.mark.asyncio
async def test_get_schema_reports_namespaced_tool(
    upstream_config: GatewayConfig,
) -> None:
    async with asgi_client(create_app(upstream_config), timeout=10) as client:
        result = await client.call_tool(
            "get_schema",
            {"tools": ["alpha_sample"]},
        )

    text = " ".join(block.text for block in result.content if block.type == "text")
    assert "value" in text


@pytest.mark.asyncio
async def test_execute_chains_namespaced_upstreams_and_forwards_auth_header(
    upstream_config: GatewayConfig,
) -> None:
    code = (
        'alpha = await call_tool("alpha_sample", {"value": 1})\n'
        'beta = await call_tool("beta_sample", {"value": 2})\n'
        'return {"samples": [alpha["result"], beta["result"]]}'
    )

    async with asgi_client(create_app(upstream_config), timeout=10) as client:
        result = await client.call_tool("execute", {"code": code})

    assert result.structured_content == {
        "samples": ["alpha:1:Bearer test-alpha", "beta:2:none"],
    }


def test_code_mode_uses_requested_monty_limits() -> None:
    server = create_app(
        GatewayConfig(servers={"noop": {"url": "http://localhost:1/mcp"}})
    )

    assert len(server.transforms) == 1
    transform = server.transforms[0]
    assert isinstance(transform, CodeMode)
    assert isinstance(transform.sandbox_provider, MontySandboxProvider)
    assert transform.sandbox_provider.limits == SANDBOX_LIMITS


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("code", "error"),
    [
        ('return "x" * 100_000_001', "MemoryError"),
        (
            "def recurse(n):\n"
            "    if n == 0:\n"
            "        return 0\n"
            "    return recurse(n - 1)\n"
            "return recurse(600)",
            "RecursionError",
        ),
    ],
)
async def test_execute_enforces_sandbox_limits(
    upstream_config: GatewayConfig,
    code: str,
    error: str,
) -> None:
    async with asgi_client(create_app(upstream_config), timeout=10) as client:
        result = await client.call_tool(
            "execute",
            {"code": code},
            raise_on_error=False,
        )

    assert result.is_error
    assert error in " ".join(
        block.text for block in result.content if block.type == "text"
    )


@pytest.mark.asyncio
async def test_health_route_returns_ok() -> None:
    server = create_app(
        GatewayConfig(servers={"noop": {"url": "http://localhost:1/mcp"}})
    )
    app = server.http_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
    ) as client:
        response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "code-mode-mcp"}


@pytest.mark.asyncio
async def test_ready_route_lists_configured_upstreams() -> None:
    server = create_app(
        GatewayConfig(
            servers={
                "zeta": {"url": "http://localhost:1/mcp"},
                "alpha": {"url": "http://localhost:2/mcp"},
            },
        )
    )
    app = server.http_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
    ) as client:
        response = await client.get("/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready", "upstreams": ["alpha", "zeta"]}
