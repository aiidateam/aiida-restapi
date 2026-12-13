# Project instructions

## Purpose and stack

`aiida-restapi` provides the HTTP interface to AiiDA using FastAPI, Pydantic,
and AiiDA's ORM and process engine. The package supports Python 3.10–3.12 and
is served as an ASGI application, normally through Uvicorn.

## Architecture

- Read [docs/architecture.md](docs/architecture.md) for the component map and
  key invariants.
- `aiida_restapi/main.py` composes the FastAPI application and loads router
  plugins from `aiida.server.routers`.
- Plugins return `aiida_restapi.plugins.PluginRouter`, separating read routes
  from state-changing routes. Read-only mode mounts only `read_router`; route
  classification is by side effect, not HTTP method.
- `aiida_restapi/routers/` implements built-in resource and process endpoints.
- `aiida_restapi/models/`, `jsonapi/`, and `common/` define resource models,
  serialization, and response/error handling.
- `aiida_restapi/services/` and `query/` hold reusable domain operations and
  query construction; keep HTTP concerns in routers.

## API contracts and invariants

- Preserve the existing JSON:API request, response, relationship, and error
  conventions. Update tests and the README when changing or adding endpoints.
- Router plugins are mounted under `/v0/plugins/{entry-point-name}/`. In
  read-only mode, only each plugin's `read_router` is mounted; POST reads are
  allowed when placed there. Put all state-changing operations in
  `write_router`. Prefer built-in write endpoints for generic AiiDA operations.
- Keep AiiDA ORM and process behavior in the server layer; do not reconstruct
  AiiDA semantics in clients.
- Do not expose authentication credentials or other secrets in resources,
  metadata, logs, or error responses.
- Preserve request cancellation, pagination, filtering, and profile/config
  behavior at their existing boundaries.

## Development and validation

Use the repository's existing dependency and test configuration:

```sh
pip install -e '.[testing]'
pytest -v
tox -e py312
pre-commit run --all-files
```

The full test suite uses PostgreSQL and RabbitMQ-backed fixtures. Use tox or
the documented test setup when running tests that need those services.
`pre-commit` runs the configured formatters, linters, and type checks.

## Documentation

Keep the README, OpenAPI behavior, models, and tests synchronized with public
API changes. Document compatibility and side effects for process controls and
other operations that can alter AiiDA state.
