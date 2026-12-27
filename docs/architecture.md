# Architecture

## Purpose and scope

`aiida-restapi` exposes AiiDA data, process management, and query capabilities
over HTTP. It is the server-side REST API; `aiida-rest-client` is a separate
typed client package.

## Request flow

```text
HTTP client
    ↓
FastAPI application (`main.py`)
    ↓
Built-in router or registered plugin router
    ↓
JSON:API models, serializers, and response helpers
    ↓
AiiDA ORM, QueryBuilder, process engine, and profile storage
```

The application composes built-in routes from `aiida_restapi/routers/` and
registered routers from the `aiida.server.routers` entry-point group.

## Components

| Component | Responsibility |
|---|---|
| `main.py` | FastAPI application setup, middleware, and router composition |
| `routers/` | HTTP endpoints for built-in AiiDA resources and processes |
| `models/` | API resource and response models |
| `jsonapi/` | JSON:API serialization, relationships, and error documents |
| `services/` | Reusable entity, node, and process operations |
| `query/` | Query and filtering support |
| `graphql/` | GraphQL API support |
| `cli/` | Server command-line entry points |

## API and extension contracts

Resource endpoints use JSON:API documents, including error responses.
Collections support the documented filter, sort, pagination, and include
parameters. Process creation and controls use process-oriented endpoints; see
the [README](../README.md) for endpoint details and examples.

Installed packages contribute an `aiida_restapi.plugins.PluginRouter` through
`aiida.server.routers`. The entry-point name is used as the namespace beneath
`/v0/profiles/{profile_uuid}/plugins/{name}/`. The plugin descriptor separates `read_router` from
`write_router` by side effect, not by HTTP method: for example, a POST read
operation belongs in `read_router`. In read-only mode, only `read_router` is
mounted, so plugin writes are unavailable while read operations remain
available. Plugin routes must follow the API response conventions and document
their side effects. Deployments must treat installed router plugins as trusted
code. Use built-in write endpoints for generic AiiDA operations such as node
creation and process submission.

## Operational behavior

The API loads one configured or default AiiDA profile at startup and may use PostgreSQL and
RabbitMQ through AiiDA. A validated startup configuration controls profile,
proxy root path, read-only routes, CORS, and response compression; CLI options
and environment variables can override the file for the applicable settings.
Plugin packages must be installed in the same Python environment as the REST
API process.

The CLI-owned server can accept a restart request, drain requests, and replace
its interpreter so newly installed router plugins are discovered. An accepted
request is not a readiness guarantee. External ASGI hosts, multi-worker
supervisors, and the development reloader retain ownership of their own
lifecycles; the API cannot restart them. Read-only mode does not mount the
restart route. Server information exposes an application-instance ID for
detecting a new single-instance server; it is not a multi-worker generation ID
or an authentication mechanism.

`/v0/profiles` lists the currently served profile as a JSON:API collection.
All profile-dependent routes validate their UUID against the loaded profile before execution.
This is a context guard, not authentication or authorization.
Built-in `metadata_router` instances expose read-only environment metadata at
the global API prefix, including schemas, projections, node types, download
formats, and calculation entry points. They do not change the startup
requirement for a loaded profile or the profile-scoping of plugin routes.
The [roadmap](roadmap.md) records the deferred multi-profile work.

## Session ownership

For PostgreSQL DOS and SQLite DOS storage, each participating synchronous
operation owns and closes its worker thread's AiiDA session, including on
failure. `StorageSessionRoute` supplies this boundary to synchronous endpoints;
async endpoints use `run_in_storage_thread` for complete synchronous ORM
operations and must not carry ORM objects or sessions across an `await`.
Nested boundaries on the same worker share the outer boundary.

As a temporary workaround for AiiDA's shared cached default-user ORM object,
these operations serialize inside each API process and reset that cache at
their boundaries. Long ORM operations therefore delay other participating
operations. The lock does not coordinate separate processes or ORM work
outside these boundaries. Plugin dependencies, WebSockets, background tasks,
and streaming generators must independently use a short synchronous
`storage_session` boundary; wrapping the endpoint alone does not cover them.
Plugin code must not access the same backend outside these boundaries.

Other storage backends do not have a general session-cleanup interface;
the server warns at startup and does not claim their sessions are managed.
The [known issues](issues.md#aiida-session-and-default-user-workarounds)
record the AiiDA changes needed to revisit this design.

## Validation

Run the configured Python test suite, tox matrix, and pre-commit hooks as
documented in the [project instructions](../AGENTS.md) and [README](../README.md).
