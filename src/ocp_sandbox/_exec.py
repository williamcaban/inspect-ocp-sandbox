"""kubectl exec via the kubernetes Python SDK WebSocket stream."""

from __future__ import annotations

import asyncio
import logging
from functools import partial

from kubernetes import client, config
from kubernetes.stream import stream

logger = logging.getLogger(__name__)

_EXEC_BUFFER = 1 << 20  # 1 MiB stdout/stderr capture limit per exec call

STDOUT_CHANNEL = 1
STDERR_CHANNEL = 2
ERROR_CHANNEL = 3


def _load_k8s_config(context: str | None) -> None:
    """Load kubeconfig or in-cluster config.

    Tries in-cluster first (ServiceAccount token), then falls back to
    kubeconfig (with optional context override).

    Args:
        context: kubeconfig context name, or ``None`` for current context.
    """
    try:
        config.load_incluster_config()
        logger.debug("Loaded in-cluster k8s config")
    except config.ConfigException:
        config.load_kube_config(context=context)
        logger.debug("Loaded kubeconfig context=%s", context or "<current>")


def _exec_sync(
    pod_name: str,
    namespace: str,
    cmd: list[str],
    container: str | None,
    context: str | None,
    stdin_data: bytes | None,
) -> tuple[int, str, str]:
    """Execute a command in a pod using the WebSocket exec stream (blocking).

    Args:
        pod_name: Name of the target pod.
        namespace: Kubernetes namespace.
        cmd: Command list to execute.
        container: Container name within the pod, or ``None`` for the default container.
        context: kubeconfig context, or ``None`` for the current context.
        stdin_data: Optional bytes to write to stdin before reading output.

    Returns:
        A tuple of (returncode, stdout, stderr).
    """
    _load_k8s_config(context)
    core_v1 = client.CoreV1Api()

    kwargs: dict[str, object] = {
        "command": cmd,
        "stderr": True,
        "stdin": stdin_data is not None,
        "stdout": True,
        "tty": False,
        "_preload_content": False,
    }
    if container is not None:
        kwargs["container"] = container

    ws = stream(
        core_v1.connect_get_namespaced_pod_exec,
        pod_name,
        namespace,
        **kwargs,
    )

    stdout_parts: list[str] = []
    stderr_parts: list[str] = []
    stdout_len = 0
    stderr_len = 0

    if stdin_data is not None:
        ws.write_stdin(stdin_data.decode(errors="replace"))

    while ws.is_open():
        ws.update(timeout=60)
        for channel, parts in (
            (STDOUT_CHANNEL, stdout_parts),
            (STDERR_CHANNEL, stderr_parts),
        ):
            chunk = ws.read_channel(channel)
            if chunk:
                parts.append(chunk)
                if channel == STDOUT_CHANNEL:
                    stdout_len += len(chunk)
                else:
                    stderr_len += len(chunk)
                if stdout_len > _EXEC_BUFFER or stderr_len > _EXEC_BUFFER:
                    ws.close()
                    break

    stdout = "".join(stdout_parts)
    stderr = "".join(stderr_parts)

    # The error channel carries a JSON status message with the exit code.
    error_channel_data = ws.read_channel(ERROR_CHANNEL)
    returncode = _parse_returncode(error_channel_data)

    ws.close()
    return returncode, stdout, stderr


def _parse_returncode(error_channel: str | None) -> int:
    """Parse the exit code from the WebSocket error channel payload.

    Args:
        error_channel: Raw string from the error channel, or ``None``.

    Returns:
        Integer exit code; 0 if the status is ``Success``, 1 otherwise.
    """
    if not error_channel:
        return 0
    import json

    try:
        status = json.loads(error_channel)
    except (json.JSONDecodeError, ValueError):
        return 1

    if status.get("status") == "Success":
        return 0

    # The exit code is embedded in status.details.causes[].message
    causes = status.get("details", {}).get("causes", [])
    for cause in causes:
        if cause.get("reason") == "ExitCode":
            try:
                return int(cause["message"])
            except (KeyError, ValueError):
                pass
    return 1


async def kubectl_exec(
    pod_name: str,
    namespace: str,
    cmd: list[str],
    *,
    container: str | None = None,
    context: str | None = None,
    stdin_data: bytes | None = None,
) -> tuple[int, str, str]:
    """Asynchronously execute a command in a pod via WebSocket exec.

    Delegates the blocking WebSocket call to a thread-pool executor so the
    event loop is not blocked.

    Args:
        pod_name: Name of the target pod.
        namespace: Kubernetes namespace.
        cmd: Command list to execute (e.g. ``["bash", "-c", "echo hi"]``).
        container: Container name, or ``None`` for the pod's default container.
        context: kubeconfig context, or ``None`` for the current context.
        stdin_data: Optional bytes to pipe to stdin.

    Returns:
        A tuple of (returncode, stdout, stderr).
    """
    loop = asyncio.get_running_loop()
    fn = partial(
        _exec_sync,
        pod_name,
        namespace,
        cmd,
        container,
        context,
        stdin_data,
    )
    return await loop.run_in_executor(None, fn)
