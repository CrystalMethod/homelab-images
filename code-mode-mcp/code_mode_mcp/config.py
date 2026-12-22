"""Configuration loading for the generic CodeMode MCP gateway.

The gateway reads a single YAML or JSON file pointed to by the
``CODE_MODE_MCP_CONFIG_FILE`` environment variable (default
``/config/config.yaml``). The file uses the native FastMCP MCPConfig shape:

.. code-block:: yaml

    mcpServers:
      example:
        url: https://example.internal/mcp
        transport: http          # optional; http | sse | streamable-http
        headers:                 # optional static/interpolated headers
          Authorization: Bearer ${EXAMPLE_TOKEN}

String values may reference environment variables with ``${NAME}`` or
``${NAME:-default}``; each referenced variable must resolve to a non-empty
string unless a default is given. Unresolved placeholders fail closed at
startup because FastMCP's own interpolation keeps them literally, which
would silently send malformed headers. Error messages name only the
variable, never resolved values, so secrets are never logged or raised.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

CONFIG_FILE_ENV = "CODE_MODE_MCP_CONFIG_FILE"
DEFAULT_CONFIG_PATH = "/config/config.yaml"

VALID_TRANSPORTS = frozenset({"http", "sse", "streamable-http", "stdio"})

DEFAULT_INSTRUCTIONS = (
    "This server aggregates upstream MCP tools behind FastMCP CodeMode. "
    "Use search to find tools and get_schema when parameters or return "
    "shapes are unclear. execute runs Monty sandbox code, not a full "
    "Python interpreter. Call upstream tools only with "
    "await call_tool(name, params), and use return for the final value. "
    "Do not invent tool names or parameters."
)

type JSONValue = (
    dict[str, JSONValue] | list[JSONValue] | str | int | float | bool | None
)

_ENV_NAME = r"[A-Za-z_][A-Za-z0-9_]*"
_PLACEHOLDER_RE = re.compile(r"\$\{(" + _ENV_NAME + r")(?::-([^}]*))?\}")


class ConfigError(RuntimeError):
    """Raised when the gateway configuration is invalid or incomplete."""


def interpolate_value(
    value: str,
    environ: dict[str, str],
    location: str,
) -> str:
    """Expand ``${NAME}`` / ``${NAME:-default}`` placeholders in a string.

    Raises ConfigError if a referenced variable is unset or empty and no
    default is given. Error messages name only the variable, never the
    resolved value or the surrounding string.
    """

    def _replace(match: re.Match[str]) -> str:
        name = match.group(1)
        default = match.group(2)
        env_value = environ.get(name)
        if env_value:
            return env_value
        if default is not None:
            return default
        raise ConfigError(
            f"{location}: environment variable '{name}' is referenced but "
            "not set or empty; set it or provide a '${NAME:-default}'",
        )

    return _PLACEHOLDER_RE.sub(_replace, value)


def _interpolate_strings(
    value: JSONValue,
    environ: dict[str, str],
    location: str,
) -> JSONValue:
    """Recursively interpolate placeholders in strings of a config subtree."""
    if isinstance(value, str):
        return interpolate_value(value, environ, location)
    if isinstance(value, dict):
        return {
            key: _interpolate_strings(item, environ, location)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_interpolate_strings(item, environ, location) for item in value]
    return value


@dataclass(frozen=True)
class GatewayConfig:
    """Top-level gateway configuration."""

    servers: dict[str, JSONValue]
    host: str = "0.0.0.0"
    port: int = 8080
    path: str = "/mcp"
    name: str = "code-mode-mcp"
    instructions: str = field(default=DEFAULT_INSTRUCTIONS)


def _coerce_json(value: JSONValue, location: str) -> JSONValue:
    """Validate that parsed data only contains JSON-model values and str keys."""
    if isinstance(value, dict):
        coerced: dict[str, JSONValue] = {}
        for key, item in value.items():
            coerced[key] = _coerce_json(item, location)
        return coerced
    if isinstance(value, list):
        return [_coerce_json(item, location) for item in value]
    if isinstance(value, str | int | float | bool) or value is None:
        return value
    raise ConfigError(
        f"{location}: unsupported value of type '{type(value).__name__}'",
    )


def _parse_file(path: Path) -> dict[str, JSONValue]:
    source = f"config file '{path}'"
    if not path.is_file():
        raise ConfigError(f"{source} does not exist")
    text = path.read_text(encoding="utf-8")
    parsed: JSONValue
    if path.suffix.lower() == ".json":
        try:
            parsed = _coerce_json(json.loads(text), source)
        except json.JSONDecodeError as exc:
            raise ConfigError(f"{source}: invalid JSON on line {exc.lineno}") from None
    elif path.suffix.lower() in {".yaml", ".yml"}:
        try:
            parsed = _coerce_json(yaml.safe_load(text), source)
        except yaml.YAMLError:
            raise ConfigError(f"{source}: invalid YAML") from None
    else:
        raise ConfigError(
            f"{source}: unsupported extension "
            f"'{path.suffix}'; use .yaml, .yml or .json",
        )
    if not isinstance(parsed, dict):
        raise ConfigError(f"{source}: must contain a mapping at top level")
    return parsed


def _validate_servers(
    raw: JSONValue,
    environ: dict[str, str],
    source: str,
) -> dict[str, JSONValue]:
    if not isinstance(raw, dict):
        raise ConfigError(f"{source}: 'mcpServers' must be a mapping")
    servers: dict[str, JSONValue] = {}
    for name, entry in raw.items():
        location = f"{source}: upstream '{name}'"
        if not name:
            raise ConfigError(
                f"{source}: server names must be non-empty strings",
            )
        if not isinstance(entry, dict):
            raise ConfigError(f"{location}: must be a mapping")
        transport = entry.get("transport")
        if transport is not None and (
            not isinstance(transport, str) or transport not in VALID_TRANSPORTS
        ):
            raise ConfigError(
                f"{location}: unsupported transport; "
                f"expected one of {sorted(VALID_TRANSPORTS)}",
            )
        servers[name] = _interpolate_strings(entry, environ, location)
    return servers


def _optional_str(
    data: dict[str, JSONValue],
    key: str,
    default: str,
    source: str,
) -> str:
    value = data.get(key, default)
    if not isinstance(value, str) or not value:
        raise ConfigError(f"{source}: '{key}' must be a non-empty string")
    return value


def _optional_port(data: dict[str, JSONValue], source: str) -> int:
    raw = data.get("port", 8080)
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ConfigError(f"{source}: 'port' must be an integer")
    if not 1 <= raw <= 65535:
        raise ConfigError(f"{source}: 'port' {raw} out of range 1-65535")
    return raw


def load_config(
    config_file: str | None = None,
    environ: dict[str, str] | None = None,
) -> GatewayConfig:
    """Load and validate the gateway configuration.

    ``environ`` replaces ``os.environ`` when given; placeholders in the
    config are resolved against it. Raises ConfigError with a clear message
    when the file is missing, unparsable, defines no servers, or references
    unresolved environment variables.
    """
    env = environ if environ is not None else dict(os.environ)
    path = (
        Path(config_file)
        if config_file
        else Path(env.get(CONFIG_FILE_ENV, DEFAULT_CONFIG_PATH))
    )
    source = f"config file '{path}'"
    data = _parse_file(path)

    servers = _validate_servers(data.get("mcpServers", {}), env, source)
    if not servers:
        raise ConfigError(
            f"{source}: no MCP upstream servers configured; add at least "
            "one entry under 'mcpServers'",
        )

    return GatewayConfig(
        servers=servers,
        host=_optional_str(data, "host", "0.0.0.0", source),
        port=_optional_port(data, source),
        path=_optional_str(data, "path", "/mcp", source),
        name=_optional_str(data, "name", "code-mode-mcp", source),
        instructions=_optional_str(
            data,
            "instructions",
            DEFAULT_INSTRUCTIONS,
            source,
        ),
    )
