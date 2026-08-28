# AGENTS.md — inspect-ocp-sandbox

Guide for AI agents and contributors working in this repository.

## Repository layout

```
src/ocp_sandbox/
  __init__.py          Package entry point; exports OcpSandboxEnvironment
  _config.py           OcpSandboxConfig Pydantic model
  _environment.py      OcpSandboxEnvironment(SandboxEnvironment) — the main class
  _helm.py             Helm release lifecycle (install / uninstall / status / list)
  _exec.py             kubectl exec via kubernetes Python SDK WebSocket stream
  _compose.py          Docker Compose → Helm values converter
  helm/ocp-agent-env/  Bundled Helm chart
    Chart.yaml
    values.yaml
    templates/
      _helpers.tpl     Helm helper functions (fullname, labels, selectorLabels)
      serviceaccount.yaml
      statefulset.yaml
      service.yaml     Headless Services (one per compose service)
      networkpolicy.yaml
      coredns.yaml     Commentary only; DNS is handled by OCP DNS Operator
tests/
  conftest.py          Shared fixtures (mocks for helm, kubectl, compose files)
  test_config.py       OcpSandboxConfig unit tests
  test_compose.py      compose_to_helm_values unit tests
  test_environment.py  OcpSandboxEnvironment lifecycle + instance method tests
scripts/
  check_dep_cves.py    OSV-based dependency CVE auditor
```

## Quality gates — run before every commit

```bash
uv run ruff check . --fix && uv run ruff format .
uv run mypy src/ scripts/
uv run pytest -m "not req_cluster" --tb=short -q
uv run python scripts/check_dep_cves.py --fix --strict
```

All four must pass with zero errors before opening a PR.

## Adding a new Helm chart template

1. Create `src/ocp_sandbox/helm/ocp-agent-env/templates/<name>.yaml`.
2. Use `{{ include "ocp-agent-env.fullname" . }}` for resource names.
3. Use `{{ include "ocp-agent-env.labels" . | nindent N }}` for label blocks.
4. Add any new values with defaults to `values.yaml` and document them.
5. If the template introduces new config knobs, update `OcpSandboxConfig` in
   `_config.py` and the `_default_values` / `compose_to_helm_values` functions.
6. Add a pytest fixture or test covering the new behaviour.

## OpenShift-specific coding conventions

### Security context — never deviate from these rules

- `runAsNonRoot: true` on every container and pod spec.
- `allowPrivilegeEscalation: false` on every container.
- `capabilities.drop: [ALL]` on every container.
- `seccompProfile.type: RuntimeDefault` on every container and pod spec.
- **Do not set `runAsUser`.** OpenShift assigns a UID from the namespace UID
  range automatically; setting it explicitly breaks the restricted-v2 SCC.
- **Do not set `runtimeClassName`** unless the user has explicitly configured
  one. The field defaults to `""` (cluster default) in `OcpSandboxConfig`.

### Images

- Default to `registry.access.redhat.com/ubi9/…` (Red Hat UBI9).
- Do not reference Docker Hub images in defaults or examples; OCP pull-through
  may be disabled in air-gapped environments.

### DNS

- The OCP DNS Operator (cluster CoreDNS, port 5353 within the DaemonSet pods,
  exposed as a Service on port 53) handles all pod name resolution. Kubelet
  injects the service IP into each pod's `/etc/resolv.conf`.
- Headless Services created by the chart give each container a stable FQDN:
  `<release>-<service>.<namespace>.svc.cluster.local`.
- Short names within the same namespace resolve via the search domains kubelet
  writes to `/etc/resolv.conf`. No per-pod DNS sidecar is needed.
- To add custom forwarding zones cluster-wide, patch the `dns.operator`
  OpenShift CR — that is outside this chart's scope.

### NetworkPolicy

- Use `networking.k8s.io/v1` only. Do not use Cilium or other vendor CRDs.
- The default policy in `networkpolicy.yaml` denies all ingress and restricts
  egress to same-sandbox pod traffic.

### Helm lifecycle

- Always use `asyncio.create_subprocess_exec` (never `subprocess.run`) for
  Helm and kubectl calls so the event loop stays non-blocking.
- Pass `--atomic` to `helm install` so partial deploys are automatically
  rolled back.

## Testing against a real cluster

Tests that require a live cluster are marked `@pytest.mark.req_cluster`.
They are excluded from CI (`-m "not req_cluster"`). To run them locally:

```bash
# Point at a real OpenShift cluster with the target namespace pre-created
kubectl create namespace inspect-sandbox --dry-run=client -o yaml | kubectl apply -f -
uv run pytest -m req_cluster --tb=short -v
```

## PR workflow

1. Branch from `main`: `git checkout -b feat/my-change`.
2. Make changes; run quality gates (above).
3. Open a PR against `main`.
4. All CI jobs must be green (lint, typecheck, bandit, test, dep-cve-check).
5. One reviewer approval required before merge.
6. Squash-merge; delete the branch after merge.

## Release process

1. Bump `version` in `pyproject.toml` and `src/ocp_sandbox/__init__.py`.
2. Bump `version` and `appVersion` in `src/ocp_sandbox/helm/ocp-agent-env/Chart.yaml`.
3. Commit as `chore: bump version to X.Y.Z`.
4. Tag: `git tag vX.Y.Z && git push origin vX.Y.Z`.
5. Publish: `uv build && uv publish`.
