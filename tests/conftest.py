"""Shared pytest fixtures for inspect-ocp-sandbox tests."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from ocp_sandbox._config import OcpSandboxConfig

# ── Config fixtures ────────────────────────────────────────────────────────────


@pytest.fixture
def default_config() -> OcpSandboxConfig:
    """Return an OcpSandboxConfig with all default values."""
    return OcpSandboxConfig()


@pytest.fixture
def custom_config() -> OcpSandboxConfig:
    """Return an OcpSandboxConfig with non-default overrides."""
    return OcpSandboxConfig(
        namespace="my-eval-ns",
        context="my-cluster",
        image="registry.access.redhat.com/ubi9/ubi:latest",
        runtime_class_name="kata-containers",
        allow_domains=["*.redhat.com", "pypi.org"],
        storage_class="standard",
        cleanup_on_failure=False,
        helm_timeout=120,
        restarted_container_behavior="raise",
    )


# ── Compose file fixtures ──────────────────────────────────────────────────────


@pytest.fixture
def simple_compose(tmp_path: Path) -> Path:
    """Write and return a simple single-service compose.yaml."""
    content = """\
services:
  agent:
    image: registry.access.redhat.com/ubi9/python-312:latest
    environment:
      MY_VAR: hello
      ANOTHER: world
    ports:
      - "8080:8080"
"""
    p = tmp_path / "compose.yaml"
    p.write_text(content)
    return p


@pytest.fixture
def multi_service_compose(tmp_path: Path) -> Path:
    """Write and return a multi-service compose.yaml."""
    content = """\
services:
  agent:
    image: registry.access.redhat.com/ubi9/python-312:latest
    environment:
      AGENT_MODE: eval
    ports:
      - "8080:8080"
  tool-server:
    image: registry.access.redhat.com/ubi9/ubi:latest
    ports:
      - "9090:9090"
"""
    p = tmp_path / "compose.yaml"
    p.write_text(content)
    return p


@pytest.fixture
def compose_with_volumes(tmp_path: Path) -> Path:
    """Write and return a compose.yaml that uses named volumes."""
    content = """\
services:
  agent:
    image: registry.access.redhat.com/ubi9/python-312:latest
    volumes:
      - dataset:/data
      - scratch:/tmp/scratch
volumes:
  dataset: {}
  scratch: {}
"""
    p = tmp_path / "compose.yaml"
    p.write_text(content)
    return p


@pytest.fixture
def compose_with_pvc(tmp_path: Path) -> Path:
    """Write and return a compose.yaml with a named volume and storageClass config."""
    content = """\
services:
  agent:
    image: registry.access.redhat.com/ubi9/python-312:latest
    volumes:
      - bigdata:/mnt/data
volumes:
  bigdata: {}
"""
    p = tmp_path / "compose.yaml"
    p.write_text(content)
    return p


# ── Helm mock fixtures ─────────────────────────────────────────────────────────


@pytest.fixture
def mock_helm_install() -> Any:
    """Patch helm_install to be a no-op AsyncMock."""
    with patch("ocp_sandbox._environment.helm_install", new_callable=AsyncMock) as m:
        yield m


@pytest.fixture
def mock_helm_uninstall() -> Any:
    """Patch helm_uninstall to be a no-op AsyncMock."""
    with patch("ocp_sandbox._environment.helm_uninstall", new_callable=AsyncMock) as m:
        yield m


@pytest.fixture
def mock_helm_list() -> Any:
    """Patch helm_list to return an empty list by default."""
    with patch(
        "ocp_sandbox._environment.helm_list",
        new_callable=AsyncMock,
        return_value=[],
    ) as m:
        yield m


@pytest.fixture
def mock_check_prereqs() -> Any:
    """Patch _check_prereqs to be a no-op."""
    with patch("ocp_sandbox._environment._check_prereqs", new_callable=AsyncMock) as m:
        yield m


# ── kubectl exec mock ──────────────────────────────────────────────────────────


@pytest.fixture
def mock_kubectl_exec() -> Any:
    """Patch kubectl_exec to return (0, 'output', '') by default."""
    with patch(
        "ocp_sandbox._environment.kubectl_exec",
        new_callable=AsyncMock,
        return_value=(0, "output", ""),
    ) as m:
        yield m
