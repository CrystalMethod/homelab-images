# Generic FastMCP CodeMode gateway image.
#
# Configuration is deliberately NOT baked into the image: at runtime the
# container reads a YAML/JSON MCPConfig file (native FastMCP `mcpServers`
# shape) from the path in CODE_MODE_MCP_CONFIG_FILE. Mount the config file
# into the container; a config change does not require a rebuild.
FROM python:3.15-slim@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a AS build

WORKDIR /build
COPY pyproject.toml uv.lock ./
COPY code_mode_mcp/ ./code_mode_mcp/

RUN python -m pip install --no-cache-dir uv==0.13.16 \
    && uv export --locked --quiet --no-dev --no-emit-project --format requirements-txt --output-file requirements.txt \
    && uv build --wheel

FROM python:3.15-slim@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a

WORKDIR /app

COPY --from=build /build/requirements.txt ./requirements.txt
COPY --from=build /build/dist/*.whl /tmp/

RUN python -m pip install --no-cache-dir -r requirements.txt \
    && python -m pip install --no-cache-dir --no-deps /tmp/*.whl \
    && useradd --create-home --uid 1000 gateway \
    && chown -R gateway:gateway /app

USER gateway

ENV CODE_MODE_MCP_CONFIG_FILE=/config/config.yaml

ENTRYPOINT ["code-mode-mcp"]
