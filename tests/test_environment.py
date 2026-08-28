"""Tests for OcpSandboxEnvironment."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from ocp_sandbox._config import OcpSandboxConfig
from ocp_sandbox._environment import (
    OcpSandboxEnvironment,
    _is_compose_file,
    _parse_config,
    _pod_name_for_release,
    _release_name,
)

# ── Helper function tests ──────────────────────────────────────────────────────


class TestReleaseName:
    def test_returns_string(self) -> None:
        name = _release_name("my-task", "42")
        assert isinstance(name, str)

    def test_starts_with_prefix(self) -> None:
        name = _release_name("my-task", "1")
        assert name.startswith("ocp-sb-")

    def test_max_length_suitable_for_statefulset(self) -> None:
        # StatefulSet pod names are <name>-0; k8s cap is 63 chars
        name = _release_name("a-very-long-task-name-that-exceeds-limits", "sample-99")
        assert len(name) <= 30, f"Release name too long: {name!r}"

    def test_only_lowercase_alphanumeric_and_hyphens(self) -> None:
        import re

        name = _release_name("My Task!", "sample_1")
        assert re.fullmatch(r"[a-z0-9\-]+", name), f"Invalid chars in {name!r}"

    def test_same_inputs_same_output(self) -> None:
        assert _release_name("t", "1") == _release_name("t", "1")

    def test_different_samples_different_names(self) -> None:
        assert _release_name("task", "1") != _release_name("task", "2")

    def test_different_tasks_different_names(self) -> None:
        assert _release_name("task-a", "1") != _release_name("task-b", "1")


class TestIsComposeFile:
    def test_compose_yaml(self) -> None:
        assert _is_compose_file("compose.yaml")

    def test_compose_yml(self) -> None:
        assert _is_compose_file("compose.yml")

    def test_docker_compose_yaml(self) -> None:
        assert _is_compose_file("docker-compose.yaml")

    def test_docker_compose_yml(self) -> None:
        assert _is_compose_file("docker-compose.yml")

    def test_values_yaml_not_compose(self) -> None:
        assert not _is_compose_file("values.yaml")

    def test_helm_values_not_compose(self) -> None:
        assert not _is_compose_file("helm-values.yaml")

    def test_full_path_compose_yaml(self) -> None:
        assert _is_compose_file("/tmp/my-eval/compose.yaml")


class TestPodNameForRelease:
    def test_appends_zero(self) -> None:
        assert _pod_name_for_release("ocp-sb-abc-12345678") == "ocp-sb-abc-12345678-0"

    def test_statefulset_convention(self) -> None:
        release = _release_name("my-task", "1")
        pod = _pod_name_for_release(release)
        assert pod == f"{release}-0"


class TestParseConfig:
    def test_none_returns_default(self) -> None:
        cfg = _parse_config(None)
        assert isinstance(cfg, OcpSandboxConfig)
        assert cfg.namespace == "inspect-sandbox"

    def test_ocp_config_returned_as_is(self) -> None:
        original = OcpSandboxConfig(namespace="custom")
        result = _parse_config(original)
        assert result is original

    def test_str_returns_default_config(self) -> None:
        cfg = _parse_config("some-values.yaml")
        assert isinstance(cfg, OcpSandboxConfig)

    def test_non_ocp_basemodel_returns_default(self) -> None:
        from pydantic import BaseModel

        class OtherModel(BaseModel):
            x: int = 1

        cfg = _parse_config(OtherModel())
        assert isinstance(cfg, OcpSandboxConfig)


# ── Sandbox environment lifecycle tests ────────────────────────────────────────


class TestTaskInit:
    async def test_calls_check_prereqs(self, mock_check_prereqs: Any) -> None:
        await OcpSandboxEnvironment.task_init("my-task", None)
        mock_check_prereqs.assert_called_once()

    async def test_passes_namespace_to_prereqs(self, mock_check_prereqs: Any) -> None:
        cfg = OcpSandboxConfig(namespace="eval-ns")
        await OcpSandboxEnvironment.task_init("my-task", cfg)
        call_args = mock_check_prereqs.call_args
        assert call_args[0][0] == "eval-ns"

    async def test_passes_context_to_prereqs(self, mock_check_prereqs: Any) -> None:
        cfg = OcpSandboxConfig(context="my-ctx")
        await OcpSandboxEnvironment.task_init("my-task", cfg)
        call_args = mock_check_prereqs.call_args
        assert call_args[0][1] == "my-ctx"


class TestSampleInit:
    async def test_returns_dict_of_environments(
        self,
        mock_helm_install: Any,
        mock_check_prereqs: Any,
    ) -> None:
        envs = await OcpSandboxEnvironment.sample_init("task", None, {"id": "1"})
        assert isinstance(envs, dict)
        assert "default" in envs
        assert isinstance(envs["default"], OcpSandboxEnvironment)

    async def test_helm_install_called(
        self,
        mock_helm_install: Any,
        mock_check_prereqs: Any,
    ) -> None:
        await OcpSandboxEnvironment.sample_init("task", None, {"id": "1"})
        mock_helm_install.assert_called_once()

    async def test_release_name_in_helm_call(
        self,
        mock_helm_install: Any,
        mock_check_prereqs: Any,
    ) -> None:
        await OcpSandboxEnvironment.sample_init("task", None, {"id": "99"})
        call_args = mock_helm_install.call_args
        release_arg = call_args[0][0]
        assert release_arg.startswith("ocp-sb-")

    async def test_namespace_passed_to_helm(
        self,
        mock_helm_install: Any,
        mock_check_prereqs: Any,
    ) -> None:
        cfg = OcpSandboxConfig(namespace="special-ns")
        await OcpSandboxEnvironment.sample_init("task", cfg, {"id": "1"})
        call_args = mock_helm_install.call_args
        namespace_arg = call_args[0][2]
        assert namespace_arg == "special-ns"

    async def test_compose_file_triggers_compose_conversion(
        self,
        simple_compose: Path,
        mock_helm_install: Any,
        mock_check_prereqs: Any,
    ) -> None:
        await OcpSandboxEnvironment.sample_init("task", simple_compose, {"id": "1"})
        mock_helm_install.assert_called_once()
        # Values dict should contain "agent" service from compose
        call_args = mock_helm_install.call_args
        values_arg = call_args[0][3]
        assert "agent" in values_arg.get("services", {})

    async def test_different_samples_get_different_releases(
        self,
        mock_helm_install: Any,
        mock_check_prereqs: Any,
    ) -> None:
        await OcpSandboxEnvironment.sample_init("task", None, {"id": "1"})
        await OcpSandboxEnvironment.sample_init("task", None, {"id": "2"})
        calls = mock_helm_install.call_args_list
        release_1 = calls[0][0][0]
        release_2 = calls[1][0][0]
        assert release_1 != release_2


class TestSampleCleanup:
    async def test_helm_uninstall_called(
        self,
        mock_helm_uninstall: Any,
    ) -> None:
        env = OcpSandboxEnvironment("my-release", "my-release-0", OcpSandboxConfig())
        await OcpSandboxEnvironment.sample_cleanup(
            "task", None, {"default": env}, interrupted=False
        )
        mock_helm_uninstall.assert_called_once_with("my-release", "inspect-sandbox")

    async def test_skips_uninstall_when_interrupted_and_no_cleanup(
        self,
        mock_helm_uninstall: Any,
    ) -> None:
        cfg = OcpSandboxConfig(cleanup_on_failure=False)
        env = OcpSandboxEnvironment("my-release", "my-release-0", cfg)
        await OcpSandboxEnvironment.sample_cleanup("task", cfg, {"default": env}, interrupted=True)
        mock_helm_uninstall.assert_not_called()

    async def test_uninstall_when_interrupted_but_cleanup_true(
        self,
        mock_helm_uninstall: Any,
    ) -> None:
        cfg = OcpSandboxConfig(cleanup_on_failure=True)
        env = OcpSandboxEnvironment("my-release", "my-release-0", cfg)
        await OcpSandboxEnvironment.sample_cleanup("task", cfg, {"default": env}, interrupted=True)
        mock_helm_uninstall.assert_called_once()

    async def test_deduplicates_same_release(
        self,
        mock_helm_uninstall: Any,
    ) -> None:
        env = OcpSandboxEnvironment("release-a", "release-a-0", OcpSandboxConfig())
        await OcpSandboxEnvironment.sample_cleanup(
            "task", None, {"default": env, "agent": env}, interrupted=False
        )
        # Same release referenced twice — uninstall called only once
        mock_helm_uninstall.assert_called_once()


class TestTaskCleanup:
    async def test_no_action_when_cleanup_false(
        self,
        mock_helm_list: Any,
        mock_helm_uninstall: Any,
    ) -> None:
        await OcpSandboxEnvironment.task_cleanup("task", None, cleanup=False)
        mock_helm_list.assert_not_called()
        mock_helm_uninstall.assert_not_called()

    async def test_uninstalls_leftover_releases(
        self,
        mock_helm_uninstall: Any,
    ) -> None:
        releases = [{"name": "ocp-sb-task-abc"}, {"name": "ocp-sb-task-def"}]
        with patch(
            "ocp_sandbox._environment.helm_list",
            new_callable=AsyncMock,
            return_value=releases,
        ):
            await OcpSandboxEnvironment.task_cleanup("task", None, cleanup=True)
        assert mock_helm_uninstall.call_count == 2

    async def test_ignores_releases_without_name(
        self,
        mock_helm_uninstall: Any,
    ) -> None:
        releases = [{"name": ""}, {"name": "valid-release"}]
        with patch(
            "ocp_sandbox._environment.helm_list",
            new_callable=AsyncMock,
            return_value=releases,
        ):
            await OcpSandboxEnvironment.task_cleanup("task", None, cleanup=True)
        mock_helm_uninstall.assert_called_once_with("valid-release", "inspect-sandbox")


# ── Instance method tests ──────────────────────────────────────────────────────


class TestExec:
    def _make_env(self, cfg: OcpSandboxConfig | None = None) -> OcpSandboxEnvironment:
        return OcpSandboxEnvironment("test-release", "test-release-0", cfg or OcpSandboxConfig())

    async def test_success_result(self, mock_kubectl_exec: Any) -> None:
        mock_kubectl_exec.return_value = (0, "hello\n", "")
        env = self._make_env()
        result = await env.exec(["echo", "hello"])
        assert result.success is True
        assert result.returncode == 0
        assert result.stdout == "hello\n"

    async def test_failure_result(self, mock_kubectl_exec: Any) -> None:
        mock_kubectl_exec.return_value = (1, "", "error: no such file")
        env = self._make_env()
        result = await env.exec(["cat", "/nonexistent"])
        assert result.success is False
        assert result.returncode == 1
        assert "error" in result.stderr

    async def test_passes_namespace(self, mock_kubectl_exec: Any) -> None:
        cfg = OcpSandboxConfig(namespace="my-ns")
        env = self._make_env(cfg)
        await env.exec(["echo", "hi"])
        call_args = mock_kubectl_exec.call_args
        assert call_args[0][1] == "my-ns"

    async def test_passes_context(self, mock_kubectl_exec: Any) -> None:
        cfg = OcpSandboxConfig(context="prod")
        env = self._make_env(cfg)
        await env.exec(["true"])
        call_kwargs = mock_kubectl_exec.call_args[1]
        assert call_kwargs["context"] == "prod"

    async def test_timeout_raises(self) -> None:
        import asyncio

        env = self._make_env()
        with (
            patch(
                "ocp_sandbox._environment.kubectl_exec",
                side_effect=asyncio.TimeoutError,
            ),
            pytest.raises(TimeoutError),
        ):
            await env.exec(["sleep", "999"], timeout=1)

    async def test_string_input_encoded(self, mock_kubectl_exec: Any) -> None:
        env = self._make_env()
        await env.exec(["cat"], input="hello world")
        call_kwargs = mock_kubectl_exec.call_args[1]
        assert call_kwargs["stdin_data"] == b"hello world"

    async def test_bytes_input_passed_through(self, mock_kubectl_exec: Any) -> None:
        env = self._make_env()
        await env.exec(["cat"], input=b"\x00\x01\x02")
        call_kwargs = mock_kubectl_exec.call_args[1]
        assert call_kwargs["stdin_data"] == b"\x00\x01\x02"


class TestWriteFile:
    def _make_env(self) -> OcpSandboxEnvironment:
        return OcpSandboxEnvironment("test-release", "test-release-0", OcpSandboxConfig())

    async def test_text_write_succeeds(self, mock_kubectl_exec: Any) -> None:
        mock_kubectl_exec.return_value = (0, "", "")
        env = self._make_env()
        # Should not raise
        await env.write_file("/tmp/test.txt", "hello")

    async def test_binary_write_succeeds(self, mock_kubectl_exec: Any) -> None:
        mock_kubectl_exec.return_value = (0, "", "")
        env = self._make_env()
        await env.write_file("/tmp/test.bin", b"\x00\x01\x02")

    async def test_failed_write_raises(self, mock_kubectl_exec: Any) -> None:
        mock_kubectl_exec.return_value = (1, "", "permission denied")
        env = self._make_env()
        with pytest.raises(RuntimeError, match="write_file failed"):
            await env.write_file("/root/secret.txt", "nope")

    async def test_creates_parent_directory(self, mock_kubectl_exec: Any) -> None:
        mock_kubectl_exec.return_value = (0, "", "")
        env = self._make_env()
        await env.write_file("/tmp/deep/nested/file.txt", "content")
        # First call should be mkdir -p
        first_call_cmd = mock_kubectl_exec.call_args_list[0][0][2]
        assert first_call_cmd[0] == "mkdir"
        assert "-p" in first_call_cmd


class TestReadFile:
    def _make_env(self) -> OcpSandboxEnvironment:
        return OcpSandboxEnvironment("test-release", "test-release-0", OcpSandboxConfig())

    async def test_text_read_returns_string(self, mock_kubectl_exec: Any) -> None:
        mock_kubectl_exec.return_value = (0, "file contents\n", "")
        env = self._make_env()
        result = await env.read_file("/tmp/test.txt", text=True)
        assert isinstance(result, str)
        assert result == "file contents\n"

    async def test_missing_file_raises_filenotfound(self, mock_kubectl_exec: Any) -> None:
        mock_kubectl_exec.return_value = (1, "", "cat: /x: No such file or directory")
        env = self._make_env()
        with pytest.raises(FileNotFoundError):
            await env.read_file("/x", text=True)

    async def test_binary_read_decodes_base64(self, mock_kubectl_exec: Any) -> None:
        import base64

        raw = b"\xde\xad\xbe\xef"
        mock_kubectl_exec.return_value = (0, base64.b64encode(raw).decode() + "\n", "")
        env = self._make_env()
        result = await env.read_file("/tmp/binary.bin", text=False)
        assert isinstance(result, bytes)
        assert result == raw


class TestConnection:
    def _make_env(self, namespace: str = "ns", context: str | None = None) -> OcpSandboxEnvironment:
        cfg = OcpSandboxConfig(namespace=namespace, context=context)
        return OcpSandboxEnvironment("rel", "rel-0", cfg)

    async def test_returns_kubectl_exec_string(self) -> None:
        env = self._make_env()
        conn = await env.connection()
        assert "kubectl exec -it rel-0" in conn.command
        assert "-n ns" in conn.command
        assert "bash" in conn.command

    async def test_includes_context_when_set(self) -> None:
        env = self._make_env(context="my-ctx")
        conn = await env.connection()
        assert "--context=my-ctx" in conn.command

    async def test_no_context_flag_when_none(self) -> None:
        env = self._make_env(context=None)
        conn = await env.connection()
        assert "--context" not in conn.command


class TestClassMethods:
    def test_config_files_includes_compose_names(self) -> None:
        files = OcpSandboxEnvironment.config_files()
        assert "compose.yaml" in files
        assert "docker-compose.yaml" in files

    def test_config_files_includes_helm_values(self) -> None:
        files = OcpSandboxEnvironment.config_files()
        assert "values.yaml" in files

    def test_is_docker_compatible_true(self) -> None:
        assert OcpSandboxEnvironment.is_docker_compatible() is True
