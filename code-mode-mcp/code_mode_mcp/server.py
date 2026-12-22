"""Generic FastMCP CodeMode gateway.

Aggregates the MCP upstreams named by the environment-provided config file
behind CodeMode discovery and sandboxed execution, rather than advertising
individual upstream tools to clients. Upstream namespaces are exactly the
``mcpServers`` keys of the config file; the image itself ships no upstream
list.
"""

from __future__ import annotations

import logging

from fastmcp import FastMCP
from fastmcp.experimental.transforms.code_mode import CodeMode, MontySandboxProvider
from fastmcp.server import create_proxy
from pydantic_monty import ResourceLimits
from starlette.requests import Request
from starlette.responses import JSONResponse

from .config import ConfigError, GatewayConfig

logger = logging.getLogger("code_mode_mcp")

SANDBOX_LIMITS = ResourceLimits(
    max_feed_duration_secs=15.0,
    max_memory=100_000_000,
    max_recursion_depth=500,
)


def create_app(config: GatewayConfig) -> FastMCP:
    """Mount configured upstreams beneath a server-wide CodeMode transform.

    One proxy is created per upstream via ``create_proxy`` with its own
    single-server MCPConfig, then mounted under that upstream's config key,
    so tool names are exactly ``<namespace>_<tool>``.
    """
    sandbox = MontySandboxProvider(limits=SANDBOX_LIMITS)
    server = FastMCP(
        name=config.name,
        instructions=config.instructions,
        transforms=[CodeMode(sandbox_provider=sandbox)],
    )
    upstream_names = sorted(config.servers)
    for name in upstream_names:
        entry = config.servers[name]
        try:
            proxy = create_proxy({"mcpServers": {name: entry}})
        except ValueError:
            raise ConfigError(f"upstream '{name}': invalid MCP configuration") from None
        server.mount(proxy, namespace=name)

    @server.custom_route("/health", methods=["GET"], include_in_schema=False)
    async def health(request: Request) -> JSONResponse:
        """Liveness: the server process is up and the proxy is serving."""
        return JSONResponse({"status": "ok", "service": config.name})

    @server.custom_route("/ready", methods=["GET"], include_in_schema=False)
    async def ready(request: Request) -> JSONResponse:
        """Readiness: list configured upstreams that define the namespaces.

        This reports static configuration only; it does not probe upstreams
        so a slow or temporarily down upstream cannot flap readiness.
        """
        return JSONResponse({"status": "ready", "upstreams": upstream_names})

    logger.info(
        "%s aggregating %d upstreams: %s",
        config.name,
        len(upstream_names),
        ", ".join(upstream_names),
    )
    return server


def main() -> None:
    """Entrypoint: load configuration, build the gateway and serve over HTTP."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    from .config import load_config

    config = load_config()
    server = create_app(config)
    server.run(
        transport="http",
        host=config.host,
        port=config.port,
        path=config.path,
    )


if __name__ == "__main__":
    main()
