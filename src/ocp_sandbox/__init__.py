"""inspect-ocp-sandbox: Inspect AI sandbox environment for OpenShift.

Registers ``@sandboxenv(name="ocp")`` so tasks can use::

    sandbox=("ocp", "compose.yaml")

Requires:
  - Helm 3.x or 4.x installed and on PATH
  - kubectl (or oc) configured with access to the target namespace
  - The target namespace to exist and have appropriate SCC (restricted-v2)
"""

from ocp_sandbox._environment import OcpSandboxEnvironment

__all__ = ["OcpSandboxEnvironment"]
__version__ = "0.1.0"
