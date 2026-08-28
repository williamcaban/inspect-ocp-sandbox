"""Helm release lifecycle: install, uninstall, status, list."""

from __future__ import annotations

import asyncio
import contextlib
import functools
import json
import logging
import os
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_HELM_TIMEOUT_ENV = "INSPECT_OCP_HELM_TIMEOUT"
_DEFAULT_TIMEOUT = 600  # seconds
_POLL_INTERVAL = 5  # seconds between readiness polls


def _get_timeout(override: int | None = None) -> int:
    """Return the effective Helm timeout in seconds.

    Precedence: function argument > ``INSPECT_OCP_HELM_TIMEOUT`` env var > default.

    Args:
        override: Explicit timeout in seconds, or ``None`` to use env/default.

    Returns:
        Timeout in seconds.
    """
    if override is not None:
        return override
    env_val = os.environ.get(_HELM_TIMEOUT_ENV)
    if env_val:
        try:
            return int(env_val)
        except ValueError:
            logger.warning("Ignoring invalid %s=%r", _HELM_TIMEOUT_ENV, env_val)
    return _DEFAULT_TIMEOUT


@functools.lru_cache(maxsize=1)
def _helm_wait_flag() -> str:
    """Return the appropriate ``--wait`` flag for the installed Helm version.

    Helm 4.x uses kstatus (HIP-0022) which treats unscheduled pods as
    permanently failed within 15 s.  ``--wait=legacy`` restores the Helm 3
    behaviour of respecting ``--timeout``.

    Returns:
        ``"--wait=legacy"`` for Helm 4+, ``"--wait"`` for Helm 3.
    """
    import subprocess as sp

    try:
        result = sp.run(
            ["helm", "version", "--short"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        version_str = result.stdout.strip().lstrip("v")
        major = int(version_str.split(".")[0])
        if major >= 4:
            return "--wait=legacy"
    except Exception:
        logger.debug("Could not determine Helm version; defaulting to --wait")
    return "--wait"


async def _run_helm(*args: str) -> tuple[int, str, str]:
    """Run a helm command asynchronously.

    Args:
        *args: Arguments to pass after ``helm``.

    Returns:
        A tuple of (returncode, stdout, stderr).
    """
    proc = await asyncio.create_subprocess_exec(
        "helm",
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout_bytes, stderr_bytes = await proc.communicate()
    return (
        proc.returncode or 0,
        stdout_bytes.decode(errors="replace"),
        stderr_bytes.decode(errors="replace"),
    )


async def helm_install(
    release_name: str,
    chart_path: Path,
    namespace: str,
    values: dict[str, Any],
    *,
    timeout: int | None = None,
    extra_set: dict[str, str] | None = None,
) -> None:
    """Install a Helm release and wait until all pods are Ready.

    Args:
        release_name: Unique name for the Helm release.
        chart_path: Path to the chart directory.
        namespace: Target Kubernetes namespace.
        values: Values dict written to a temporary file and passed via ``-f``.
        timeout: Override the default install timeout (seconds).
        extra_set: Additional ``--set key=value`` overrides.

    Raises:
        RuntimeError: If Helm exits with a non-zero return code.
    """
    import tempfile

    import yaml

    effective_timeout = _get_timeout(timeout)
    timeout_str = f"{effective_timeout}s"
    wait_flag = _helm_wait_flag()

    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".yaml", delete=False, prefix="ocp-sandbox-values-"
    ) as fh:
        yaml.safe_dump(values, fh)
        values_file = fh.name

    cmd = [
        "install",
        release_name,
        str(chart_path),
        "--namespace",
        namespace,
        "--create-namespace",
        "-f",
        values_file,
        wait_flag,
        "--timeout",
        timeout_str,
        "--atomic",
    ]

    for key, val in (extra_set or {}).items():
        cmd += ["--set", f"{key}={val}"]

    logger.debug("helm %s", " ".join(cmd))
    rc, stdout, stderr = await _run_helm(*cmd)

    with contextlib.suppress(OSError):
        os.unlink(values_file)

    if rc != 0:
        raise RuntimeError(f"helm install {release_name!r} failed (rc={rc}):\n{stderr.strip()}")
    logger.debug("helm install %s succeeded: %s", release_name, stdout.strip())


async def helm_uninstall(release_name: str, namespace: str) -> None:
    """Uninstall a Helm release.

    Errors are logged but not re-raised so cleanup always proceeds.

    Args:
        release_name: Name of the Helm release to uninstall.
        namespace: Namespace where the release lives.
    """
    rc, _, stderr = await _run_helm("uninstall", release_name, "--namespace", namespace, "--wait")
    if rc != 0:
        logger.warning("helm uninstall %s failed (rc=%d): %s", release_name, rc, stderr.strip())
    else:
        logger.debug("helm uninstall %s succeeded", release_name)


async def helm_status(release_name: str, namespace: str) -> dict[str, Any]:
    """Return the parsed JSON status of a Helm release.

    Args:
        release_name: Name of the Helm release.
        namespace: Namespace where the release lives.

    Returns:
        Parsed JSON dict from ``helm status --output json``, or ``{}`` on error.
    """
    rc, stdout, _ = await _run_helm(
        "status", release_name, "--namespace", namespace, "--output", "json"
    )
    if rc != 0 or not stdout.strip():
        return {}
    try:
        return json.loads(stdout)  # type: ignore[no-any-return]
    except json.JSONDecodeError:
        return {}


async def helm_list(
    namespace: str,
    *,
    label_selector: str | None = None,
) -> list[dict[str, Any]]:
    """List Helm releases in a namespace.

    Args:
        namespace: Namespace to query.
        label_selector: Optional label selector string (e.g. ``"app=my-app"``).

    Returns:
        List of release dicts parsed from ``helm list --output json``.
    """
    cmd = ["list", "--namespace", namespace, "--output", "json"]
    if label_selector:
        cmd += ["--selector", label_selector]
    rc, stdout, _ = await _run_helm(*cmd)
    if rc != 0 or not stdout.strip():
        return []
    try:
        return json.loads(stdout)  # type: ignore[no-any-return]
    except json.JSONDecodeError:
        return []


async def wait_for_pod_ready(
    pod_name: str,
    namespace: str,
    *,
    context: str | None = None,
    timeout: int = _DEFAULT_TIMEOUT,
) -> None:
    """Poll until a pod reaches the Ready condition.

    Uses ``kubectl wait`` so the caller's event loop is not blocked.

    Args:
        pod_name: Name of the pod to wait for.
        namespace: Namespace of the pod.
        context: kubeconfig context, or ``None`` for the current context.
        timeout: Maximum seconds to wait.

    Raises:
        TimeoutError: If the pod is not Ready within *timeout* seconds.
        RuntimeError: If ``kubectl wait`` exits with an unexpected error.
    """
    cmd = [
        "kubectl",
        "wait",
        f"pod/{pod_name}",
        "--for=condition=Ready",
        f"--timeout={timeout}s",
        f"--namespace={namespace}",
    ]
    if context:
        cmd += [f"--context={context}"]

    deadline = time.monotonic() + timeout
    while True:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr_bytes = await proc.communicate()
        rc = proc.returncode or 0

        if rc == 0:
            logger.debug("Pod %s is Ready", pod_name)
            return

        stderr = stderr_bytes.decode(errors="replace").strip()
        if "timed out" in stderr.lower():
            raise TimeoutError(f"Pod {pod_name!r} did not become Ready within {timeout}s")

        if time.monotonic() >= deadline:
            raise TimeoutError(f"Pod {pod_name!r} did not become Ready within {timeout}s")

        logger.debug("Waiting for pod %s: %s", pod_name, stderr)
        await asyncio.sleep(_POLL_INTERVAL)
