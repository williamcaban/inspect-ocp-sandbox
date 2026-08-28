"""Docker Compose to Helm values converter."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import yaml

from ocp_sandbox._config import OcpSandboxConfig

logger = logging.getLogger(__name__)


def _parse_compose(compose_path: Path) -> dict[str, Any]:
    """Load and return a Docker Compose file as a dict.

    Args:
        compose_path: Path to the compose YAML file.

    Returns:
        Parsed compose document.

    Raises:
        FileNotFoundError: If the file does not exist.
        ValueError: If the file cannot be parsed as valid YAML.
    """
    if not compose_path.is_file():
        raise FileNotFoundError(f"Compose file not found: {compose_path}")
    with compose_path.open() as fh:
        try:
            doc: dict[str, Any] = yaml.safe_load(fh)
        except yaml.YAMLError as exc:
            raise ValueError(f"Invalid YAML in {compose_path}: {exc}") from exc
    return doc or {}


def _map_service(
    svc_name: str,
    svc: dict[str, Any],
    sandbox_config: OcpSandboxConfig,
    *,
    is_first: bool = False,
) -> dict[str, Any]:
    """Convert one Docker Compose service definition to a Helm service dict.

    Args:
        svc_name: Service name from the compose file.
        svc: Service definition dict.
        sandbox_config: OCP sandbox configuration for defaults.
        is_first: When ``True``, this service becomes the primary agent container.

    Returns:
        Helm values sub-dict for the service.
    """
    result: dict[str, Any] = {}

    image = svc.get("image") or sandbox_config.image
    result["image"] = image

    # Environment variables
    env = svc.get("environment", {})
    if isinstance(env, list):
        # Handle ``["KEY=VALUE", "KEY2=VALUE2"]`` format
        env_dict: dict[str, str] = {}
        for item in env:
            if "=" in item:
                k, _, v = item.partition("=")
                env_dict[k.strip()] = v.strip()
            else:
                env_dict[item.strip()] = ""
        env = env_dict
    result["env"] = env

    # Port mappings (informational; not exposed via NodePort by default)
    ports = []
    for p in svc.get("ports", []):
        if isinstance(p, int):
            ports.append({"containerPort": p})
        elif isinstance(p, str):
            # "hostPort:containerPort" or just "containerPort"
            parts = str(p).split(":")
            ports.append({"containerPort": int(parts[-1])})
        elif isinstance(p, dict):
            target = p.get("target") or p.get("containerPort")
            if target:
                ports.append({"containerPort": int(target)})
    result["ports"] = ports

    # Volume mounts: compose volumes → emptyDir or PVC
    volume_mounts: list[dict[str, str]] = []
    for vol in svc.get("volumes", []):
        if isinstance(vol, str):
            # "host_path:container_path[:mode]" or just "named_volume:mount"
            parts = vol.split(":")
            if len(parts) >= 2:
                volume_mounts.append({"name": _safe_vol_name(parts[0]), "mountPath": parts[1]})
        elif isinstance(vol, dict):
            target = vol.get("target")
            source = vol.get("source", "data")
            if target:
                volume_mounts.append({"name": _safe_vol_name(source), "mountPath": target})
    result["volumeMounts"] = volume_mounts

    # Command / entrypoint
    if "command" in svc:
        cmd = svc["command"]
        result["command"] = cmd if isinstance(cmd, list) else ["/bin/sh", "-c", str(cmd)]
    if "entrypoint" in svc:
        ep = svc["entrypoint"]
        result["entrypoint"] = ep if isinstance(ep, list) else [str(ep)]

    result["primary"] = is_first
    return result


def _safe_vol_name(raw: str) -> str:
    """Normalise a volume name to a valid Kubernetes resource name fragment.

    Args:
        raw: Raw volume name from the compose file (may include paths).

    Returns:
        Lowercase alphanumeric-and-hyphen string suitable for k8s names.
    """
    import re

    name = Path(raw).name  # strip path prefix
    name = re.sub(r"[^a-z0-9\-]", "-", name.lower())
    name = re.sub(r"-+", "-", name).strip("-")
    return name or "vol"


def _collect_volumes(
    services: dict[str, Any],
    top_level_volumes: dict[str, Any],
    sandbox_config: OcpSandboxConfig,
) -> list[dict[str, Any]]:
    """Build the list of volume definitions (PVC or emptyDir) for the chart.

    Args:
        services: Parsed compose services dict.
        top_level_volumes: Top-level ``volumes:`` stanza from the compose file.
        sandbox_config: OCP sandbox config (provides storageClass).

    Returns:
        List of volume spec dicts for Helm values.
    """
    seen: set[str] = set()
    result: list[dict[str, Any]] = []

    for svc in services.values():
        for vol in svc.get("volumes", []):
            if isinstance(vol, str):
                parts = vol.split(":")
                raw_name = parts[0]
            elif isinstance(vol, dict):
                raw_name = vol.get("source", "data")
            else:
                continue

            safe = _safe_vol_name(raw_name)
            if safe in seen:
                continue
            seen.add(safe)

            # If this is a named volume AND storage_class is set → PVC
            is_named = raw_name in top_level_volumes
            if is_named and sandbox_config.storage_class:
                result.append(
                    {
                        "name": safe,
                        "type": "pvc",
                        "storageClass": sandbox_config.storage_class,
                        "size": "1Gi",
                    }
                )
            else:
                result.append({"name": safe, "type": "emptyDir"})

    return result


def compose_to_helm_values(
    compose_path: Path,
    sandbox_config: OcpSandboxConfig,
) -> dict[str, Any]:
    """Convert a Docker Compose file to Helm values for the ocp-agent-env chart.

    Args:
        compose_path: Path to the Docker Compose YAML.
        sandbox_config: OCP sandbox config supplying image/namespace defaults.

    Returns:
        Helm values dict ready to pass to ``helm_install``.
    """
    doc = _parse_compose(compose_path)
    compose_services: dict[str, Any] = doc.get("services", {})
    top_level_volumes: dict[str, Any] = doc.get("volumes", {})

    if not compose_services:
        logger.warning("No services found in %s; using defaults", compose_path)

    services_values: dict[str, Any] = {}
    for idx, (svc_name, svc_def) in enumerate(compose_services.items()):
        services_values[svc_name] = _map_service(
            svc_name,
            svc_def or {},
            sandbox_config,
            is_first=(idx == 0),
        )

    volumes = _collect_volumes(compose_services, top_level_volumes, sandbox_config)

    values: dict[str, Any] = {
        "image": sandbox_config.image,
        "namespace": sandbox_config.namespace,
        "runtimeClassName": sandbox_config.runtime_class_name,
        "allowDomains": sandbox_config.allow_domains,
        "services": services_values,
        "volumes": volumes,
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
    }
    return values
