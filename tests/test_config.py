"""Tests for OcpSandboxConfig."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from ocp_sandbox._config import OcpSandboxConfig


class TestDefaults:
    def test_namespace_default(self) -> None:
        cfg = OcpSandboxConfig()
        assert cfg.namespace == "inspect-sandbox"

    def test_context_default_is_none(self) -> None:
        cfg = OcpSandboxConfig()
        assert cfg.context is None

    def test_image_default_is_ubi9(self) -> None:
        cfg = OcpSandboxConfig()
        assert "ubi9" in cfg.image
        assert "registry.access.redhat.com" in cfg.image

    def test_runtime_class_name_default_is_empty(self) -> None:
        cfg = OcpSandboxConfig()
        assert cfg.runtime_class_name == ""

    def test_allow_domains_default_is_empty_list(self) -> None:
        cfg = OcpSandboxConfig()
        assert cfg.allow_domains == []

    def test_storage_class_default_is_none(self) -> None:
        cfg = OcpSandboxConfig()
        assert cfg.storage_class is None

    def test_cleanup_on_failure_default_true(self) -> None:
        cfg = OcpSandboxConfig()
        assert cfg.cleanup_on_failure is True

    def test_helm_timeout_default(self) -> None:
        cfg = OcpSandboxConfig()
        assert cfg.helm_timeout == 600

    def test_restarted_container_behavior_default(self) -> None:
        cfg = OcpSandboxConfig()
        assert cfg.restarted_container_behavior == "warn"

    def test_max_workers_default_is_none(self) -> None:
        cfg = OcpSandboxConfig()
        assert cfg.max_workers is None

    def test_chart_defaults_to_bundled_helm_dir(self) -> None:
        cfg = OcpSandboxConfig()
        assert cfg.chart.name == "ocp-agent-env"
        assert cfg.chart.exists(), f"Bundled chart not found at {cfg.chart}"


class TestCustomValues:
    def test_custom_namespace(self) -> None:
        cfg = OcpSandboxConfig(namespace="my-ns")
        assert cfg.namespace == "my-ns"

    def test_custom_context(self) -> None:
        cfg = OcpSandboxConfig(context="prod-cluster")
        assert cfg.context == "prod-cluster"

    def test_custom_image(self) -> None:
        img = "quay.io/myorg/myimage:latest"
        cfg = OcpSandboxConfig(image=img)
        assert cfg.image == img

    def test_custom_runtime_class_name(self) -> None:
        cfg = OcpSandboxConfig(runtime_class_name="kata-containers")
        assert cfg.runtime_class_name == "kata-containers"

    def test_custom_allow_domains(self) -> None:
        domains = ["*.redhat.com", "pypi.org"]
        cfg = OcpSandboxConfig(allow_domains=domains)
        assert cfg.allow_domains == domains

    def test_custom_storage_class(self) -> None:
        cfg = OcpSandboxConfig(storage_class="fast-ssd")
        assert cfg.storage_class == "fast-ssd"

    def test_cleanup_on_failure_false(self) -> None:
        cfg = OcpSandboxConfig(cleanup_on_failure=False)
        assert cfg.cleanup_on_failure is False

    def test_custom_helm_timeout(self) -> None:
        cfg = OcpSandboxConfig(helm_timeout=120)
        assert cfg.helm_timeout == 120

    def test_restarted_container_behavior_raise(self) -> None:
        cfg = OcpSandboxConfig(restarted_container_behavior="raise")
        assert cfg.restarted_container_behavior == "raise"

    def test_custom_max_workers(self) -> None:
        cfg = OcpSandboxConfig(max_workers=4)
        assert cfg.max_workers == 4

    def test_custom_chart_path(self, tmp_path: Path) -> None:
        chart_dir = tmp_path / "my-chart"
        chart_dir.mkdir()
        cfg = OcpSandboxConfig(chart=chart_dir)
        assert cfg.chart == chart_dir


class TestValidation:
    def test_invalid_restarted_container_behavior(self) -> None:
        with pytest.raises(ValidationError):
            OcpSandboxConfig(restarted_container_behavior="explode")  # type: ignore[arg-type]

    def test_allow_domains_is_list(self) -> None:
        cfg = OcpSandboxConfig(allow_domains=["a.com"])
        assert isinstance(cfg.allow_domains, list)

    def test_helm_timeout_must_be_int(self) -> None:
        with pytest.raises(ValidationError):
            OcpSandboxConfig(helm_timeout="not-a-number")  # type: ignore[arg-type]

    def test_max_workers_none_allowed(self) -> None:
        cfg = OcpSandboxConfig(max_workers=None)
        assert cfg.max_workers is None

    def test_max_workers_positive_int(self) -> None:
        cfg = OcpSandboxConfig(max_workers=8)
        assert cfg.max_workers == 8
