from __future__ import annotations

import json
from pathlib import Path

import pytest

from code_mode_mcp.config import (
    CONFIG_FILE_ENV,
    ConfigError,
    GatewayConfig,
    interpolate_value,
    load_config,
)


def _write(tmp_path: Path, name: str, data: dict[str, object]) -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_programmatic_config_defaults_to_container_http_address() -> None:
    config = GatewayConfig(servers={})
    assert (config.host, config.port, config.path) == ("0.0.0.0", 8080, "/mcp")
    assert config.name == "code-mode-mcp"


def test_loads_native_mcp_servers_shape(tmp_path: Path) -> None:
    cfg = _write(
        tmp_path,
        "config.yaml",
        {
            "mcpServers": {
                "alpha": {"url": "http://alpha:8000/mcp", "transport": "sse"},
                "beta": {
                    "url": "http://beta:9000/mcp",
                    "headers": {"Authorization": "Bearer static"},
                },
            },
            "port": 9090,
        },
    )
    config = load_config(config_file=str(cfg), environ={})
    assert set(config.servers) == {"alpha", "beta"}
    assert config.servers["alpha"]["transport"] == "sse"
    assert config.port == 9090


def test_stdio_upstream_config_is_supported(tmp_path: Path) -> None:
    cfg = _write(
        tmp_path,
        "config.yaml",
        {
            "mcpServers": {
                "local": {
                    "transport": "stdio",
                    "command": "python",
                    "args": ["-m", "example_server"],
                    "env": {"EXAMPLE_FLAG": "on"},
                },
            },
        },
    )
    config = load_config(config_file=str(cfg), environ={})
    local = config.servers["local"]
    assert local["transport"] == "stdio"
    assert local["command"] == "python"
    assert local["args"] == ["-m", "example_server"]


def test_config_file_env_selects_file(tmp_path: Path) -> None:
    cfg = _write(
        tmp_path,
        "other.yaml",
        {"mcpServers": {"a": {"url": "http://a/mcp"}}},
    )
    config = load_config(environ={CONFIG_FILE_ENV: str(cfg)})
    assert set(config.servers) == {"a"}


def test_missing_config_file_fails_with_clear_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="does not exist"):
        load_config(config_file=str(tmp_path / "absent.yaml"), environ={})


def test_empty_mcp_servers_fails_with_clear_error(tmp_path: Path) -> None:
    cfg = _write(tmp_path, "empty.yaml", {"mcpServers": {}})
    with pytest.raises(ConfigError, match="no MCP upstream servers"):
        load_config(config_file=str(cfg), environ={})


def test_non_mapping_config_fails(tmp_path: Path) -> None:
    cfg = tmp_path / "list.yaml"
    cfg.write_text("- not\n- a\n- mapping\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="mapping at top level"):
        load_config(config_file=str(cfg), environ={})


def test_unsupported_extension_fails(tmp_path: Path) -> None:
    cfg = tmp_path / "config.txt"
    cfg.write_text("mcpServers: {}", encoding="utf-8")
    with pytest.raises(ConfigError, match="unsupported extension"):
        load_config(config_file=str(cfg), environ={})


def test_unresolved_placeholder_fails_closed_without_leaking_value(
    tmp_path: Path,
) -> None:
    cfg = _write(
        tmp_path,
        "config.yaml",
        {
            "mcpServers": {
                "a": {
                    "url": "http://a/mcp",
                    "headers": {"Authorization": "Bearer ${MISSING_TOKEN}"},
                },
            },
        },
    )
    with pytest.raises(ConfigError, match="MISSING_TOKEN") as exc_info:
        load_config(config_file=str(cfg), environ={})
    assert "'a'" in str(exc_info.value)


def test_placeholder_resolves_from_environment(tmp_path: Path) -> None:
    cfg = _write(
        tmp_path,
        "config.yaml",
        {
            "mcpServers": {
                "a": {
                    "url": "${A_BASE_URL:-http://a/mcp}",
                    "headers": {"Authorization": "Bearer ${A_TOKEN}"},
                },
            },
        },
    )
    config = load_config(
        config_file=str(cfg),
        environ={"A_TOKEN": "secret-value", "A_BASE_URL": "http://real:1/mcp"},
    )
    entry = config.servers["a"]
    assert entry["url"] == "http://real:1/mcp"
    assert entry["headers"] == {"Authorization": "Bearer secret-value"}


def test_placeholder_default_used_when_env_unset(tmp_path: Path) -> None:
    cfg = _write(
        tmp_path,
        "config.yaml",
        {"mcpServers": {"a": {"url": "${A_URL:-http://default/mcp}"}}},
    )
    config = load_config(config_file=str(cfg), environ={})
    assert config.servers["a"]["url"] == "http://default/mcp"


def test_empty_env_value_is_treated_as_unset() -> None:
    with pytest.raises(ConfigError, match="EMPTY_TOKEN"):
        interpolate_value(
            "Bearer ${EMPTY_TOKEN}",
            {"EMPTY_TOKEN": ""},
            "test",
        )


def test_nested_strings_are_interpolated(tmp_path: Path) -> None:
    cfg = _write(
        tmp_path,
        "config.yaml",
        {
            "mcpServers": {
                "a": {
                    "transport": "stdio",
                    "args": ["--token", "${A_TOKEN}"],
                },
            },
        },
    )
    config = load_config(config_file=str(cfg), environ={"A_TOKEN": "t"})
    assert config.servers["a"]["args"] == ["--token", "t"]


def test_invalid_transport_rejected(tmp_path: Path) -> None:
    cfg = _write(
        tmp_path,
        "config.yaml",
        {"mcpServers": {"a": {"url": "http://a/mcp", "transport": "tcp"}}},
    )
    with pytest.raises(ConfigError, match="unsupported transport"):
        load_config(config_file=str(cfg), environ={})


def test_error_does_not_include_resolved_secret(tmp_path: Path) -> None:
    cfg = _write(
        tmp_path,
        "config.yaml",
        {
            "mcpServers": {
                "a": {
                    "headers": {
                        "Authorization": "Bearer ${KNOWN_TOKEN}",
                        "X-Other": "${MISSING_TOKEN}",
                    },
                },
            },
        },
    )
    with pytest.raises(ConfigError) as exc_info:
        load_config(config_file=str(cfg), environ={"KNOWN_TOKEN": "supersecret"})
    assert "supersecret" not in str(exc_info.value)
