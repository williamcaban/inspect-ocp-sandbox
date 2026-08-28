# Contributing

## Prerequisites

- Python 3.12+
- [uv](https://docs.astral.sh/uv/) 0.5+
- Helm 3.x or 4.x
- kubectl or oc with access to an OpenShift cluster (for `req_cluster` tests only)

## Setup

```bash
git clone https://github.com/williamcaban/inspect-ocp-sandbox
cd inspect-ocp-sandbox
uv sync --group dev
uv run pre-commit install
```

## Running tests

```bash
# All tests that do not require a cluster (used in CI)
uv run pytest -m "not req_cluster" --tb=short -q

# Tests that require a live OpenShift cluster
uv run pytest -m req_cluster --tb=short -v
```

## Code style

This project uses [Ruff](https://docs.astral.sh/ruff/) for linting and formatting,
and [mypy](https://mypy-lang.org/) in strict mode for type checking.

```bash
uv run ruff check . --fix
uv run ruff format .
uv run mypy src/ scripts/
```

## Commit messages

Use conventional commits: `feat:`, `fix:`, `chore:`, `docs:`, `test:`, `refactor:`.

Every commit must include:

```
Signed-off-by: Your Name <your@email.com>
```

## Opening a pull request

1. Fork the repository and create a feature branch.
2. Ensure all quality gates pass (see AGENTS.md).
3. Open a PR against `main` with a description of what changed and why.
4. Link any relevant issues.

## Reporting security issues

Do not open public issues for security vulnerabilities. Email
`william.caban@gmail.com` with the subject line `[SECURITY] inspect-ocp-sandbox`.
