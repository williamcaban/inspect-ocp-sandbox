"""OcpSandboxConfig — Pydantic model for OCP sandbox configuration."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field


class OcpSandboxConfig(BaseModel):
    """Configuration for the OCP sandbox environment.

    Attributes:
        chart: Path to the Helm chart directory. Defaults to the bundled ocp-agent-env chart.
        namespace: Target OpenShift namespace. Must exist before running evaluations.
        context: kubeconfig context name. ``None`` uses the current context.
        image: Default container image. Must be non-root compatible.
        runtime_class_name: RuntimeClass name for pods. Empty string uses the cluster default.
            Compatible with OpenShift restricted-v2 SCC.
        allow_domains: FQDN patterns documented for EgressFirewall reference.
            DNS resolution is handled by the OCP DNS Operator at cluster level.
        storage_class: StorageClass name for PVC-backed volumes. ``None`` uses emptyDir.
        cleanup_on_failure: Whether to helm-uninstall releases when a sample fails.
        helm_timeout: Seconds passed to ``helm install --timeout``.
        restarted_container_behavior: Action taken if a container restarts unexpectedly.
        max_workers: Max concurrent helm install workers per task. ``None`` means unlimited.
    """

    chart: Path = Field(default_factory=lambda: Path(__file__).parent / "helm" / "ocp-agent-env")
    namespace: str = "inspect-sandbox"
    context: str | None = None
    image: str = "registry.access.redhat.com/ubi9/python-312:latest"
    runtime_class_name: str = ""
    allow_domains: list[str] = Field(default_factory=list)
    storage_class: str | None = None
    cleanup_on_failure: bool = True
    helm_timeout: int = 600
    restarted_container_behavior: Literal["warn", "raise"] = "warn"
    max_workers: int | None = None
