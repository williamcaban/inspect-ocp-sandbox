"""OcpSandboxEnvironment — inspect_ai SandboxEnvironment for OpenShift."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import re
import shutil
from pathlib import Path
from typing import Any, Literal, overload

from inspect_ai.util import (
    ExecResult,
    SandboxConnection,
    SandboxEnvironment,
    sandboxenv,
)
from pydantic import BaseModel

from ocp_sandbox._compose import compose_to_helm_values
from ocp_sandbox._config import OcpSandboxConfig
from ocp_sandbox._exec import kubectl_exec
from ocp_sandbox._helm import helm_install, helm_list, helm_uninstall

logger = logging.getLogger(__name__)

# Label applied to every Helm release managed by this sandbox so we can bulk-
# list them during cleanup without touching releases owned by other tools.
_RELEASE_LABEL = "inspect-ocp-sandbox=true"
_RELEASE_PREFIX = "ocp-sb"
_MAIN_CONTAINER = "agent"

_COMPOSE_PATTERNS = re.compile(
    r"^(docker-)?compose\.ya?ml$",
    re.IGNORECASE,
)


def _is_compose_file(path: str) -> bool:
    """Return True if the file name looks like a Docker Compose file.

    Args:
        path: File path to test.

    Returns:
        True when the basename matches a known compose filename pattern.
    """
    return bool(_COMPOSE_PATTERNS.match(Path(path).name))


def _release_name(task_name: str, sample_id: str | int | None) -> str:
    """Generate a deterministic, k8s-safe Helm release name.

    Release names are used in pod names, so they are capped at 20 characters.

    Args:
        task_name: Inspect task name.
        sample_id: Sample identifier (int, str, or None).

    Returns:
        A lowercase alphanumeric-and-hyphen string of at most 20 characters.
    """
    raw = f"{task_name}-{sample_id}"
    digest = hashlib.sha256(raw.encode()).hexdigest()[:8]
    prefix = re.sub(r"[^a-z0-9]", "-", task_name.lower())[:8].rstrip("-")
    return f"{_RELEASE_PREFIX}-{prefix}-{digest}"


def _resolve_config(config: BaseModel | str | None) -> OcpSandboxConfig:
    """Resolve the user-supplied config into an OcpSandboxConfig.

    Args:
        config: An OcpSandboxConfig (BaseModel), a file path (str), or None.

    Returns:
        OcpSandboxConfig with defaults applied.
    """
    if config is None:
        return OcpSandboxConfig()
    if isinstance(config, OcpSandboxConfig):
        return config
    # str path: treat as a compose/values file path — just use defaults
    return OcpSandboxConfig()


def _default_values(cfg: OcpSandboxConfig) -> dict[str, Any]:
    """Build default Helm values from an OcpSandboxConfig.

    Args:
        cfg: Sandbox configuration.

    Returns:
        Values dict for a single-container deploy of the default image.
    """
    return {
        "image": cfg.image,
        "namespace": cfg.namespace,
        "runtimeClassName": cfg.runtime_class_name,
        "allowDomains": cfg.allow_domains,
        "services": {
            _MAIN_CONTAINER: {
                "image": cfg.image,
                "primary": True,
                "env": {},
                "ports": [],
                "volumeMounts": [],
            }
        },
        "volumes": [],
        "securityContext": {
            "runAsNonRoot": True,
            "allowPrivilegeEscalation": False,
            "seccompProfile": {"type": "RuntimeDefault"},
            "capabilities": {"drop": ["ALL"]},
        },
        "resources": {
            "requests": {"cpu": "100m", "memory": "256Mi"},
            "limits": {"cpu": "2", "memory": "4Gi"},
        },
        "releaseLabel": _RELEASE_LABEL.split("=")[1],
    }


def _pod_name_for_release(release_name: str) -> str:
    """Return the deterministic pod name for a StatefulSet release.

    The chart creates a StatefulSet with one replica; the pod name follows
    the ``<statefulset-name>-0`` convention.

    Args:
        release_name: Helm release name.

    Returns:
        Kubernetes pod name.
    """
    return f"{release_name}-0"


async def _check_prereqs(namespace: str, context: str | None) -> None:
    """Validate that required CLI tools are on PATH and the cluster is reachable.

    Args:
        namespace: Kubernetes namespace to verify exists.
        context: kubeconfig context, or ``None`` for the current context.

    Raises:
        RuntimeError: If helm or kubectl are missing, or the namespace is absent.
    """
    for tool in ("helm", "kubectl"):
        if not shutil.which(tool):
            raise RuntimeError(
                f"'{tool}' is required but was not found on PATH. "
                f"Install it and ensure it is executable."
            )

    ctx_args = [f"--context={context}"] if context else []
    cmd = [
        "kubectl",
        "get",
        "namespace",
        namespace,
        *ctx_args,
        "--output=name",
    ]
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr_bytes = await proc.communicate()
    if proc.returncode != 0:
        stderr = stderr_bytes.decode(errors="replace").strip()
        raise RuntimeError(
            f"Namespace {namespace!r} not found or cluster unreachable: {stderr}\n"
            "Create the namespace before running evaluations:\n"
            f"  kubectl create namespace {namespace}"
        )


# Expose for tests (kept from the old public name)
_parse_config = _resolve_config


@sandboxenv(name="ocp")
class OcpSandboxEnvironment(SandboxEnvironment):
    """Inspect AI sandbox environment backed by OpenShift StatefulSets.

    Each evaluation sample runs in an isolated Helm release comprising a
    StatefulSet pod, a headless Service for stable DNS via the OCP DNS Operator,
    and a NetworkPolicy that denies all ingress and restricts egress.

    Usage in an Inspect task::

        from inspect_ai import Task, task
        from inspect_ai.solver import use_tools, generate
        from inspect_ai.tool import bash

        @task
        def my_task():
            return Task(
                ...,
                sandbox=("ocp", "compose.yaml"),
            )
    """

    def __init__(
        self,
        release_name: str,
        pod_name: str,
        cfg: OcpSandboxConfig,
    ) -> None:
        """Initialise the environment with release state.

        Args:
            release_name: Helm release name.
            pod_name: Kubernetes pod name for exec operations.
            cfg: Resolved sandbox configuration.
        """
        self._release_name = release_name
        self._pod_name = pod_name
        self._cfg = cfg

    # ── Classmethods ──────────────────────────────────────────────────────────

    @classmethod
    def config_files(cls) -> list[str]:
        """Return filenames recognised as valid config inputs.

        Returns:
            List of recognised file names.
        """
        return [
            "values.yaml",
            "helm-values.yaml",
            "compose.yaml",
            "docker-compose.yaml",
            "docker-compose.yml",
            "compose.yml",
        ]

    @classmethod
    def is_docker_compatible(cls) -> bool:
        """Signal that compose.yaml files are accepted as config.

        Returns:
            Always ``True``; compose files are converted to Helm values.
        """
        return True

    @classmethod
    async def task_init(
        cls,
        task_name: str,
        config: BaseModel | str | None,
    ) -> None:
        """Validate prerequisites before any samples run.

        Called once per task. Verifies that helm and kubectl are available and
        that the target namespace exists.

        Args:
            task_name: Inspect task name.
            config: User-supplied config (OcpSandboxConfig, file path, or None).

        Raises:
            RuntimeError: If prerequisites are not satisfied.
        """
        cfg = _resolve_config(config)
        logger.info("ocp-sandbox task_init: namespace=%s", cfg.namespace)
        await _check_prereqs(cfg.namespace, cfg.context)

    @classmethod
    async def sample_init(
        cls,
        task_name: str,
        config: BaseModel | str | None,
        metadata: dict[str, str],
    ) -> dict[str, SandboxEnvironment]:
        """Install a Helm release for one evaluation sample.

        Args:
            task_name: Inspect task name.
            config: User-supplied config (OcpSandboxConfig, file path, or None).
            metadata: Sample metadata dict (``id`` key used for release naming).

        Returns:
            Mapping of service name to ``OcpSandboxEnvironment`` instances.
            The primary service is also keyed as ``"default"``.

        Raises:
            RuntimeError: If the Helm install fails.
        """
        cfg = _resolve_config(config)
        sample_id = metadata.get("id", "0")
        release = _release_name(task_name, sample_id)

        # Build Helm values from compose file or defaults
        if isinstance(config, str) and _is_compose_file(config):
            values = compose_to_helm_values(Path(config), cfg)
        else:
            values = _default_values(cfg)

        values["releaseLabel"] = _RELEASE_LABEL.split("=")[1]

        logger.info("Installing release %s in namespace %s", release, cfg.namespace)
        await helm_install(
            release,
            cfg.chart,
            cfg.namespace,
            values,
            timeout=cfg.helm_timeout,
        )

        pod_name = _pod_name_for_release(release)

        services = values.get("services", {_MAIN_CONTAINER: {}})
        envs: dict[str, SandboxEnvironment] = {}
        for svc_name in services:
            envs[svc_name] = cls(release, pod_name, cfg)

        primary = next(iter(services))
        envs["default"] = envs[primary]

        return envs

    @classmethod
    async def sample_cleanup(
        cls,
        task_name: str,
        config: BaseModel | str | None,
        environments: dict[str, SandboxEnvironment],
        interrupted: bool,
    ) -> None:
        """Uninstall the Helm release for a completed or interrupted sample.

        Args:
            task_name: Inspect task name.
            config: User-supplied config.
            environments: Environment map returned by ``sample_init``.
            interrupted: True if the sample was interrupted.
        """
        cfg = _resolve_config(config)
        seen: set[str] = set()
        for env in environments.values():
            if not isinstance(env, OcpSandboxEnvironment):
                continue
            release = env._release_name
            if release in seen:
                continue
            seen.add(release)
            if interrupted and not cfg.cleanup_on_failure:
                logger.info("Skipping cleanup for interrupted release %s", release)
                continue
            logger.info("Uninstalling release %s", release)
            await helm_uninstall(release, cfg.namespace)

    @classmethod
    async def task_cleanup(
        cls,
        task_name: str,
        config: BaseModel | str | None,
        cleanup: bool,
    ) -> None:
        """Remove any lingering releases left by a task.

        Finds all releases labelled with ``inspect-ocp-sandbox=true`` in the
        target namespace and uninstalls them.

        Args:
            task_name: Inspect task name.
            config: User-supplied config.
            cleanup: When False, leave releases in place for debugging.
        """
        if not cleanup:
            logger.info("task_cleanup: cleanup=False, skipping release removal")
            return
        cfg = _resolve_config(config)
        releases = await helm_list(cfg.namespace, label_selector=_RELEASE_LABEL)
        for rel in releases:
            release_name = rel.get("name", "")
            if not release_name:
                continue
            logger.info("task_cleanup: uninstalling leftover release %s", release_name)
            await helm_uninstall(release_name, cfg.namespace)

    # ── Instance methods ──────────────────────────────────────────────────────

    async def exec(  # noqa: A003
        self,
        cmd: list[str],
        input: str | bytes | None = None,  # noqa: A002
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        user: str | None = None,
        timeout: int | None = None,
        timeout_retry: bool = True,
        concurrency: bool = True,
    ) -> ExecResult[str]:
        """Execute a command in the sandbox pod.

        Args:
            cmd: Command and arguments to execute.
            input: Optional stdin data (str or bytes).
            cwd: Working directory inside the container.
            env: Additional environment variables.
            user: Unused; present for interface compatibility.
            timeout: Per-call timeout in seconds.
            timeout_retry: Unused; present for interface compatibility.
            concurrency: Unused; present for interface compatibility.

        Returns:
            ExecResult with stdout, stderr, and return code.

        Raises:
            TimeoutError: If the command exceeds *timeout* seconds.
        """
        effective_cmd = list(cmd)

        if env:
            env_prefix = " ".join(f"{k}={v}" for k, v in env.items())
            effective_cmd = ["bash", "-c", f"{env_prefix} {' '.join(effective_cmd)}"]
        if cwd:
            effective_cmd = ["bash", "-c", f"cd {cwd} && {' '.join(effective_cmd)}"]

        stdin_data: bytes | None = None
        if input is not None:
            stdin_data = input.encode() if isinstance(input, str) else input

        if timeout is not None:
            try:
                rc, stdout, stderr = await asyncio.wait_for(
                    kubectl_exec(
                        self._pod_name,
                        self._cfg.namespace,
                        effective_cmd,
                        context=self._cfg.context,
                        stdin_data=stdin_data,
                    ),
                    timeout=timeout,
                )
            except TimeoutError as exc:
                raise TimeoutError(
                    f"Command timed out after {timeout}s in pod {self._pod_name!r}"
                ) from exc
        else:
            rc, stdout, stderr = await kubectl_exec(
                self._pod_name,
                self._cfg.namespace,
                effective_cmd,
                context=self._cfg.context,
                stdin_data=stdin_data,
            )

        return ExecResult(
            success=(rc == 0),
            returncode=rc,
            stdout=stdout,
            stderr=stderr,
        )

    async def write_file(self, file: str, contents: str | bytes) -> None:
        """Write a file into the sandbox pod.

        Binary contents are base64-encoded and decoded inside the container
        to avoid issues with non-printable bytes in the exec stream.

        Args:
            file: Absolute or relative path inside the container.
            contents: File contents as str or bytes.

        Raises:
            RuntimeError: If the write command fails inside the container.
        """
        parent = str(Path(file).parent)
        if parent and parent != ".":
            await self.exec(["mkdir", "-p", parent])

        if isinstance(contents, bytes):
            encoded = base64.b64encode(contents).decode()
            script = f"echo {encoded!r} | base64 -d > {file!r}"
        else:
            escaped = contents.replace("\\", "\\\\").replace("'", "'\\''")
            script = f"printf '%s' '{escaped}' > {file}"

        result = await self.exec(["bash", "-c", script])
        if not result.success:
            raise RuntimeError(
                f"write_file failed for {file!r} in pod {self._pod_name!r}: {result.stderr.strip()}"
            )

    @overload
    async def read_file(self, file: str, text: Literal[True] = ...) -> str: ...

    @overload
    async def read_file(self, file: str, text: Literal[False]) -> bytes: ...

    async def read_file(self, file: str, text: bool = True) -> str | bytes:
        """Read a file from the sandbox pod.

        Args:
            file: Path to the file inside the container.
            text: When True, return a str; when False, return bytes.

        Returns:
            File contents as str or bytes.

        Raises:
            FileNotFoundError: If the file does not exist in the container.
            RuntimeError: If the read command fails.
        """
        if text:
            result = await self.exec(["cat", file])
            if not result.success:
                if "No such file" in result.stderr:
                    raise FileNotFoundError(f"File not found in pod {self._pod_name!r}: {file!r}")
                raise RuntimeError(f"read_file failed for {file!r}: {result.stderr.strip()}")
            return result.stdout

        result = await self.exec(["base64", file])
        if not result.success:
            if "No such file" in result.stderr:
                raise FileNotFoundError(f"File not found in pod {self._pod_name!r}: {file!r}")
            raise RuntimeError(f"read_file (binary) failed for {file!r}: {result.stderr.strip()}")
        return base64.b64decode(result.stdout.strip())

    async def connection(self, *, user: str | None = None) -> SandboxConnection:
        """Return connection information for an interactive debugging session.

        Args:
            user: Unused; present for interface compatibility.

        Returns:
            SandboxConnection with a kubectl exec command string.
        """
        ctx = f"--context={self._cfg.context} " if self._cfg.context else ""
        command = f"kubectl exec -it {self._pod_name} -n {self._cfg.namespace} {ctx}-- bash"
        return SandboxConnection(type="ocp", command=command)
