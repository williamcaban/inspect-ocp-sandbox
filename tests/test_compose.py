"""Tests for the Docker Compose → Helm values converter."""

from __future__ import annotations

from pathlib import Path

import pytest

from ocp_sandbox._compose import _safe_vol_name, compose_to_helm_values
from ocp_sandbox._config import OcpSandboxConfig


class TestSafeVolName:
    def test_simple_name(self) -> None:
        assert _safe_vol_name("dataset") == "dataset"

    def test_path_strips_to_basename(self) -> None:
        assert _safe_vol_name("/some/path/data") == "data"

    def test_uppercase_lowercased(self) -> None:
        assert _safe_vol_name("MyVolume") == "myvolume"

    def test_underscores_replaced(self) -> None:
        assert _safe_vol_name("my_volume") == "my-volume"

    def test_dots_replaced(self) -> None:
        assert _safe_vol_name("my.vol") == "my-vol"

    def test_multiple_hyphens_collapsed(self) -> None:
        assert _safe_vol_name("my--vol") == "my-vol"

    def test_leading_trailing_hyphens_stripped(self) -> None:
        result = _safe_vol_name("_vol_")
        assert not result.startswith("-")
        assert not result.endswith("-")

    def test_empty_input_returns_vol(self) -> None:
        assert _safe_vol_name("") == "vol"


class TestSimpleCompose:
    def test_services_key_present(self, simple_compose: Path) -> None:
        values = compose_to_helm_values(simple_compose, OcpSandboxConfig())
        assert "services" in values

    def test_agent_service_present(self, simple_compose: Path) -> None:
        values = compose_to_helm_values(simple_compose, OcpSandboxConfig())
        assert "agent" in values["services"]

    def test_image_set(self, simple_compose: Path) -> None:
        values = compose_to_helm_values(simple_compose, OcpSandboxConfig())
        svc = values["services"]["agent"]
        assert svc["image"] == "registry.access.redhat.com/ubi9/python-312:latest"

    def test_env_vars_mapped(self, simple_compose: Path) -> None:
        values = compose_to_helm_values(simple_compose, OcpSandboxConfig())
        env = values["services"]["agent"]["env"]
        assert env["MY_VAR"] == "hello"
        assert env["ANOTHER"] == "world"

    def test_ports_mapped(self, simple_compose: Path) -> None:
        values = compose_to_helm_values(simple_compose, OcpSandboxConfig())
        ports = values["services"]["agent"]["ports"]
        assert any(p["containerPort"] == 8080 for p in ports)

    def test_first_service_is_primary(self, simple_compose: Path) -> None:
        values = compose_to_helm_values(simple_compose, OcpSandboxConfig())
        assert values["services"]["agent"]["primary"] is True

    def test_namespace_in_values(self, simple_compose: Path) -> None:
        cfg = OcpSandboxConfig(namespace="my-ns")
        values = compose_to_helm_values(simple_compose, cfg)
        assert values["namespace"] == "my-ns"

    def test_security_context_present(self, simple_compose: Path) -> None:
        values = compose_to_helm_values(simple_compose, OcpSandboxConfig())
        sc = values["securityContext"]
        assert sc["runAsNonRoot"] is True
        assert sc["allowPrivilegeEscalation"] is False
        assert "ALL" in sc["capabilities"]["drop"]

    def test_seccomp_profile_runtime_default(self, simple_compose: Path) -> None:
        values = compose_to_helm_values(simple_compose, OcpSandboxConfig())
        assert values["securityContext"]["seccompProfile"]["type"] == "RuntimeDefault"

    def test_runtime_class_name_propagated(self, simple_compose: Path) -> None:
        cfg = OcpSandboxConfig(runtime_class_name="kata")
        values = compose_to_helm_values(simple_compose, cfg)
        assert values["runtimeClassName"] == "kata"


class TestMultiServiceCompose:
    def test_both_services_present(self, multi_service_compose: Path) -> None:
        values = compose_to_helm_values(multi_service_compose, OcpSandboxConfig())
        svcs = values["services"]
        assert "agent" in svcs
        assert "tool-server" in svcs

    def test_first_service_is_primary(self, multi_service_compose: Path) -> None:
        values = compose_to_helm_values(multi_service_compose, OcpSandboxConfig())
        assert values["services"]["agent"]["primary"] is True

    def test_second_service_not_primary(self, multi_service_compose: Path) -> None:
        values = compose_to_helm_values(multi_service_compose, OcpSandboxConfig())
        assert values["services"]["tool-server"]["primary"] is False

    def test_tool_server_port(self, multi_service_compose: Path) -> None:
        values = compose_to_helm_values(multi_service_compose, OcpSandboxConfig())
        ports = values["services"]["tool-server"]["ports"]
        assert any(p["containerPort"] == 9090 for p in ports)


class TestVolumes:
    def test_named_volume_becomes_emptydir_without_storage_class(
        self, compose_with_volumes: Path
    ) -> None:
        values = compose_to_helm_values(compose_with_volumes, OcpSandboxConfig())
        vols = values["volumes"]
        types = [v["type"] for v in vols]
        assert all(t == "emptyDir" for t in types)

    def test_named_volume_becomes_pvc_with_storage_class(self, compose_with_pvc: Path) -> None:
        cfg = OcpSandboxConfig(storage_class="fast-ssd")
        values = compose_to_helm_values(compose_with_pvc, cfg)
        vols = values["volumes"]
        assert any(v["type"] == "pvc" for v in vols)

    def test_pvc_storage_class_set(self, compose_with_pvc: Path) -> None:
        cfg = OcpSandboxConfig(storage_class="fast-ssd")
        values = compose_to_helm_values(compose_with_pvc, cfg)
        pvc_vols = [v for v in values["volumes"] if v["type"] == "pvc"]
        assert all(v["storageClass"] == "fast-ssd" for v in pvc_vols)

    def test_volume_mounts_in_service(self, compose_with_volumes: Path) -> None:
        values = compose_to_helm_values(compose_with_volumes, OcpSandboxConfig())
        mounts = values["services"]["agent"]["volumeMounts"]
        mount_paths = [m["mountPath"] for m in mounts]
        assert "/data" in mount_paths

    def test_duplicate_volumes_deduplicated(self, tmp_path: Path) -> None:
        content = """\
services:
  a:
    image: ubi9/python-312:latest
    volumes:
      - shared:/data
  b:
    image: ubi9/python-312:latest
    volumes:
      - shared:/data
volumes:
  shared: {}
"""
        p = tmp_path / "compose.yaml"
        p.write_text(content)
        values = compose_to_helm_values(p, OcpSandboxConfig())
        names = [v["name"] for v in values["volumes"]]
        assert len(names) == len(set(names))


class TestEdgeCases:
    def test_missing_file_raises(self) -> None:
        with pytest.raises(FileNotFoundError):
            compose_to_helm_values(Path("/nonexistent/compose.yaml"), OcpSandboxConfig())

    def test_empty_compose_no_crash(self, tmp_path: Path) -> None:
        p = tmp_path / "compose.yaml"
        p.write_text("services: {}\n")
        values = compose_to_helm_values(p, OcpSandboxConfig())
        assert values["services"] == {}

    def test_list_env_format_parsed(self, tmp_path: Path) -> None:
        content = """\
services:
  agent:
    image: ubi9/python-312:latest
    environment:
      - KEY=VALUE
      - OTHER=123
"""
        p = tmp_path / "compose.yaml"
        p.write_text(content)
        values = compose_to_helm_values(p, OcpSandboxConfig())
        env = values["services"]["agent"]["env"]
        assert env["KEY"] == "VALUE"
        assert env["OTHER"] == "123"

    def test_allow_domains_propagated(self, simple_compose: Path) -> None:
        cfg = OcpSandboxConfig(allow_domains=["*.redhat.com"])
        values = compose_to_helm_values(simple_compose, cfg)
        assert values["allowDomains"] == ["*.redhat.com"]
