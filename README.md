# inspect-ocp-sandbox

An [inspect_ai](https://inspect.ai) sandbox environment for OpenShift Container Platform.
Registers as `@sandboxenv(name="ocp")` so evaluation tasks can run each sample
in an isolated, Helm-managed StatefulSet on an OpenShift cluster.

## How it works

Each evaluation sample gets its own Helm release comprising:

- A **StatefulSet** (one replica) — one container per service defined in the
  compose or values file.
- A **headless Service** per container — provides stable DNS records via the
  OCP DNS Operator: `<release>-<service>.<namespace>.svc.cluster.local`.
- A **NetworkPolicy** — denies all ingress and restricts egress to
  same-sandbox pod traffic.
- A **ServiceAccount** — with `automountServiceAccountToken: false`.

DNS resolution uses the cluster-level OCP DNS Operator (CoreDNS DaemonSet),
which kubelet configures in every pod's `/etc/resolv.conf`. No per-pod DNS
sidecar is needed.

File I/O and command execution use the `kubernetes` Python SDK's WebSocket
exec stream — no `kubectl` binary is required at runtime inside the agent.

## Requirements

- Python 3.12+
- [uv](https://docs.astral.sh/uv/) (package manager)
- Helm 3.x or 4.x on PATH
- kubectl or oc on PATH, configured to reach the target cluster
- An OpenShift 4.x cluster with the target namespace pre-created
- The namespace's default ServiceAccount must be bound to the
  `restricted-v2` SCC (OCP default for new namespaces)

## Installation

```bash
pip install inspect-ocp-sandbox
# or
uv add inspect-ocp-sandbox
```

## Quick start

```python
from inspect_ai import Task, task
from inspect_ai.solver import generate, use_tools
from inspect_ai.tool import bash


@task
def my_eval():
    return Task(
        dataset=...,
        solver=[use_tools(bash()), generate()],
        sandbox="ocp",  # uses OcpSandboxConfig defaults
    )
```

With a compose file:

```python
@task
def my_eval():
    return Task(
        ...,
        sandbox=("ocp", "compose.yaml"),
    )
```

## Configuration

Pass an `OcpSandboxConfig` or a path to a `values.yaml` / `compose.yaml`:

```python
from ocp_sandbox import OcpSandboxEnvironment
from ocp_sandbox._config import OcpSandboxConfig

config = OcpSandboxConfig(
    namespace="my-eval-namespace",
    context="my-cluster-context",  # None = current kubeconfig context
    image="registry.access.redhat.com/ubi9/python-312:latest",
    allow_domains=["*.redhat.com"],
    helm_timeout=300,
)
```

### OcpSandboxConfig fields

| Field | Default | Description |
|---|---|---|
| `namespace` | `inspect-sandbox` | Target namespace (must exist) |
| `context` | `None` (current) | kubeconfig context |
| `image` | UBI9 python-312 | Default container image |
| `runtime_class_name` | `""` (cluster default) | RuntimeClass for pods |
| `allow_domains` | `[]` | FQDN patterns for EgressFirewall reference |
| `storage_class` | `None` (emptyDir) | StorageClass for PVC-backed volumes |
| `cleanup_on_failure` | `True` | Helm-uninstall on sample failure |
| `helm_timeout` | `600` | Helm install timeout in seconds |
| `restarted_container_behavior` | `warn` | `warn` or `raise` on container restart |
| `max_workers` | `None` (unlimited) | Concurrent Helm install workers |

## Cluster setup

```bash
# Create the namespace
kubectl create namespace inspect-sandbox

# Verify the default SCC applies (OCP 4.x default for new namespaces)
oc describe namespace inspect-sandbox | grep scc
```

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md) and [AGENTS.md](AGENTS.md).

## License

Apache 2.0 — see [LICENSE](LICENSE).
