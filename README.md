[![Build Status](https://github.com/aiidateam/aiida-restapi/workflows/ci/badge.svg?branch=master)](https://github.com/aiidateam/aiida-restapi/actions)
[![Coverage Status](https://codecov.io/gh/aiidateam/aiida-restapi/branch/master/graph/badge.svg?token=zLdnsxfR3v)](https://codecov.io/gh/aiidateam/aiida-restapi)
[![Docs status](https://readthedocs.org/projects/aiida-restapi/badge)](http://aiida-restapi.readthedocs.io/)
[![PyPI version](https://badge.fury.io/py/aiida-restapi.svg)](https://badge.fury.io/py/aiida-restapi)

# aiida-restapi

AiiDA REST API for data queries and workflow management.

Uses [`pydantic`](https://pydantic-docs.helpmanual.io/) for models/validation and [`fastapi`](https://fastapi.tiangolo.com/) for the ASGI application.
Serve e.g. using [`uvicorn`](https://www.uvicorn.org/).

## Features

- `/users` (GET/POST), `/users/<id>` (GET), and `/users/default` (GET)
  endpoints; the default User resource includes the UUIDs of Computers enabled
  for that user in JSON:API `meta`, without exposing AuthInfo credentials
- `/computers/{identifier}/configuration` (GET) reports whether the Computer
  is configured and enabled for the profile's default user, without returning
  authentication parameters
- `/computers/{identifier}/configuration` (PATCH) configures the Computer for
  the profile's default user using the contract described below
- `/computers/{identifier}/test` (POST) runs bounded Computer diagnostics with
  individual check results and explicit temporary-file cleanup status
- Computer setup export, per-user enable/disable, duplication, mutable-field
  updates, and non-cascading deletion as described below
- `/codes/{identifier}/test` (POST) checks an InstalledCode's
  absolute executable path without executing the program
- Code duplication, visibility, and CLI setup export as described below
- `/entry-points/calculations` (GET) lists registered calculation plugin
  names, without loading the plugins
- `/server/endpoints` and `/server/endpoints/table` list routes alphabetically
  by group, with ungrouped routes last
- `/server/restart` requests a restart of a CLI-managed API server
- `/processes` (POST) for process creation, process-scoped status, inputs,
  outputs, children, paused descendants, and report endpoints
- CalcJob output snapshots and optional chunked reads from the remote working
  directory, plus play, pause, and kill process controls
- `User` `pydantic` model for validation
- Automatic documentation at `http://127.0.0.1:8000/docs`
- Full specification at `http://127.0.0.1:8000/openapi.json`
- Dynamically registered router plugins mounted under `/v0/profiles/{profile_uuid}/plugins/<name>`

## Calculation entry points

`GET /v0/entry-points/calculations` returns a JSON:API
collection of unique, sorted `aiida.calculations` entry-point names. It is
read-only and reports registration, not whether a plugin can be loaded or run.

## Environment metadata

The read-only endpoints `/v0/{entity}/schema` and `/v0/{entity}/projections`
describe `users`, `computers`, `groups`, `nodes`, and `comments`. `/v0/nodes/types` lists
registered node types with links to their global schema and projections;
`/v0/nodes/download-formats` lists available data export formats. These routes
describe the server environment and do not require a profile UUID. Profile
data routes still require the UUID of the profile loaded at startup.

## Group management

Paths below are relative to `/v0/profiles/{profile_uuid}/groups`. Group
identifiers may be UUIDs or numeric PKs; node and destination identifiers in
request bodies are UUID strings or positive numeric PKs. Protect writes with
deployment authorization; the API does not provide authorization itself.

- `POST /{identifier}/nodes/add` accepts `{"nodes": [1, "NODE_UUID"]}`.
  The JSON:API response contains the group and `meta.added` and
  `meta.already_present`, each a list of node UUIDs.
- `POST /{identifier}/nodes/remove` accepts `{"nodes": [...]}` or
  `{"all_nodes": true}`. Its `meta.removed` and `meta.absent` lists report
  selected node UUIDs. Explicit selections with no members return 422.
- `POST /{identifier}/nodes/move` accepts `{"target": "GROUP_UUID",
  "nodes": [...]}` or `{"target": "GROUP_UUID", "all_nodes": true}`.
  The source group is returned with `meta.moved`, `meta.absent`, and
  `meta.already_present`: the latter identifies moved nodes already in the
  target. As with the CLI, nodes absent from the source are not moved; an
  explicit selection with no source members returns 422. Source and target
  must differ. Removal and addition occur in one storage transaction.
- `POST /{identifier}/copy` accepts `{"label": "destination"}` and returns
  the destination group. Like the CLI, it creates the destination if needed
  or adds members to an existing group; it does not copy description or
  extras. An ambiguous destination label returns 409.
- `PATCH /{identifier}` accepts `label`, `description`, and `extras`.
  Omitted fields are unchanged; an empty description clears it. Extras are
  merged by key, including null values. Invalid fields and blank labels are
  rejected; a label conflict returns 409.
- `DELETE /{identifier}` removes the group and its memberships, not its
  nodes, and returns 204.

Membership requests fail with 404 if any explicitly identified node or group
does not exist. Operations that modify membership are unavailable in read-only
mode. As in the CLI, callers should coordinate concurrent changes to the same
groups; the returned membership details reflect the operation's own selection.
Group dumps are deferred pending the
[AiiDA dump path containment fix](docs/issues.md#dump-paths-can-escape-the-output-directory).

## Computer management

All paths below are relative to `/v0/profiles/{profile_uuid}/computers`.
Computer identifiers may be UUIDs or numeric PKs. Protect write operations with
deployment authorization; the API does not provide authorization itself.

- `GET /{identifier}/export/setup` downloads a CLI-compatible YAML setup.
  It does not export authentication configuration. Setup includes user-supplied
  prepend and append scripts, which should not contain secrets.
- `POST /{identifier}/enable` and `POST /{identifier}/disable` enable or
  disable an existing configuration. The optional `user` query parameter is a
  user PK; without it the profile's default user is used. Missing users or
  configurations return 404. Repeating an operation is safe and returns 204.
- `POST /{identifier}/duplicate` accepts a JSON object with a required new
  `label` and optional CLI-style setup overrides: `hostname`, `description`,
  `transport`, `scheduler`, `shebang`, `work_dir`, `mpirun_command`,
  `mpiprocs_per_machine`, `default_memory_per_machine`, `prepend_text`, and
  `append_text`. The duplicate is not configured for any user. A conflicting
  label returns 409.
- `PATCH /{identifier}` accepts a JSON object containing `label` and/or
  `description`. Omitted fields are unchanged; an empty description clears it.
  Blank labels, nulls and other fields are rejected. A conflicting label
  returns 409.
- `DELETE /{identifier}` removes only a computer without associated nodes and
  its user configurations, returning 204. A computer with associated nodes
  returns 409; no provenance is deleted. If a node is associated concurrently
  after the check, AiiDA's storage can instead reject deletion with 422.
  Cascading deletion is deferred.

Setup export is available in read-only mode; the management writes are not.

## Computer configuration

`PATCH /v0/profiles/{profile_uuid}/computers/{identifier}/configuration`
partially updates the Computer's authentication options for the default AiiDA
user. Supply its UUID as the JSON:API resource ID, even when the path uses a
numeric Computer ID:

```json
{
  "data": {
    "type": "computer-configuration",
    "id": "COMPUTER_UUID",
    "attributes": { "use_login_shell": true, "safe_interval": 1.0 }
  }
}
```

Only `core.local` and `core.ssh` are supported. SSH permits only
`RejectPolicy`; an existing permissive key policy must be explicitly replaced.
`proxy_command` may be set or cleared and runs on the API host as the server
user when the transport connects. Known host keys must be established separately
before connecting; this endpoint neither verifies a host nor tests a connection.

SSH proxy settings are validated after merging with existing values: ProxyJump
and ProxyCommand are mutually exclusive. ProxyCommand uses AiiDA's argument
parsing rather than shell expressions.

Omitted attributes retain their existing values; null is not supported.
Optionally include `"meta": {"expected_configured": false}` in `data` to reject
the update with HTTP 409 if the configuration's presence has changed. This
check is not atomic or a version check and does not detect changes to an
existing configuration. Callers should serialize concurrent updates to the
same configuration. A successful response contains only configured and enabled
status, never authentication parameters. The API does not provide authorization;
deployments must protect this state-changing operation.

## Computer diagnostics

`POST /v0/profiles/{profile_uuid}/computers/{identifier}/test` runs checks
using AiiDA's transport and scheduler for the default user. It opens a
connection, executes commands, queries the scheduler, determines the remote
username, and creates the configured work directory if necessary. It then
uploads and retrieves a temporary file in a uniquely named
`.aiida-restapi-test-*` directory and attempts to remove that directory.
The response lists each check's status without remote output or credentials.
Only enabled `core.local` and strict `core.ssh` configurations are supported.
An SSH proxy command, if configured, runs on the API host. This operation is
unavailable in read-only mode and must be protected by deployment authorization.

The worker is limited to 60 seconds. A timeout or interrupted request may leave
a remote probe directory, or commands still running remotely; cleanup is
reported as unknown in the timeout response. A failed cleanup is reported
separately. Login-shell performance is not measured. These diagnostics do not
submit a job or prove a calculation will succeed.

## InstalledCode executable diagnostics

`POST /v0/profiles/{profile_uuid}/codes/{identifier}/test`
opens the InstalledCode's configured transport and checks whether its absolute
path is a regular file accessible for execution by the remote user. It runs a
shell test, but does not execute the program, its prepend commands, or submit a
job. Relative paths return `skipped`, not success. Results are `passed`,
`failed`, `skipped`, or `timed_out`; failure and skip reasons are machine
readable. It uses the same restricted transports and 60-second timeout as
Computer diagnostics, shares their capacity limit, and is unavailable in
read-only mode. Login-shell startup commands may have side effects.

## Code operations

Code identifiers are node UUIDs or PKs. CRUD remains available through the
nodes endpoints. These additional operations use the profile-scoped
`/v0/profiles/{profile_uuid}/codes/{identifier}` prefix:

- `POST .../duplicate` creates a visible Code of the same subtype, copying
  setup and repository files but not extras or provenance links. The profile's
  default user owns the duplicate. It returns a JSON:API `nodes` resource.
  The JSON body requires `label` and accepts
  `description`, `default_calc_job_plugin`, `prepend_text`, `append_text`,
  `use_double_quotes`, `with_mpi`, `wrap_cmdline_params`,
  `filepath_executable`, and `hide_original`. Installed and containerized
  Codes also accept `computer` as a UUID or PK; containerized Codes accept
  `engine_command` and `image_name`. Portable executable overrides must refer
  to files already in the copied repository. `hide_original` defaults to
  false and is applied only if duplication succeeds.
- `POST .../hide` and `POST .../reveal` set the Code's visibility for the
  CLI's default listing. Both are idempotent and return 204.
- `GET .../export` downloads CLI setup YAML for installed and containerized
  Codes. PortableCode export is a ZIP containing `code.yaml` and the Code's
  files under `files/`. After extraction, import the portable setup using
  `verdi code create core.code.portable --config code.yaml --filepath-files "$PWD/files"`.
  The override is required because the CLI requires an absolute files path.
  Supply a different `--label` when importing into an environment that already
  contains a Code with that label.

Duplicate labels follow the CLI's checks: an installed or containerized Code
must have a unique label on its Computer, while a portable Code's label must
not match any existing Code. Because AiiDA does not enforce this uniqueness in
the database, concurrent creates must be serialized by the caller. Code
exports are setup files, not provenance archives. Exports are available
read-only; duplication and visibility changes are not.

## Process endpoints

Processes are created by posting an entry point and its inputs to
`/v0/profiles/{profile_uuid}/processes`. Process status and provenance are available under
`/v0/profiles/{profile_uuid}/processes/{uuid}/status`, `/inputs`, `/outputs`, `/children`, `/paused`,
and `/report`. All these responses use JSON:API documents.
The `children` collection contains called subprocesses for WorkChains; CalcJobs
do not have subprocess children.

For WorkChains, `/report` returns `REPORT`-and-higher log entries for the
workflow and its called WorkChain descendants, matching the default
`verdi process report` scope. Other processes return their own stored log
entries.

CalcJob output is read from the live remote working directory when available,
then from the retrieved repository after retrieval. Omitting `offset` and
`limit` returns the complete available output snapshot:

```text
GET /v0/profiles/{profile_uuid}/processes/calculations/{uuid}/output
```

The JSON:API response contains the filename, output text, byte offsets,
availability, and completion state. Clients that need incremental reads can
provide `offset` and `limit`; `next_offset` identifies the next byte to request.

Active processes can be controlled with `POST /v0/profiles/{profile_uuid}/processes/{uuid}/play`,
`/pause`, and `/kill`. Killing with `?force=true` bypasses normal wait behavior
and may leave remote jobs orphaned; clients should require explicit
confirmation before using it.

## Node updates

`PATCH /v0/profiles/{profile_uuid}/nodes/{identifier}` updates the supplied
`label`, `description`, and `extras`. Omitted fields are unchanged; empty
strings clear the label or description. Extras are merged by key, and a null
extra value is stored as a value rather than removing the key. Currently,
null-valued extras are omitted from API responses.

## Node deletion

`POST /v0/profiles/{profile_uuid}/nodes/{identifier}/deletion-preview` accepts
`{}` or `{"traversal_rules": {...}}` and returns the complete AiiDA deletion
cascade in `data.attributes.nodes`, with each node's UUID, PK, type, and label.
It is available in read-only mode. The optional boolean traversal overrides are
`create_forward`, `call_calc_forward`, and `call_work_forward`; omitted rules
use AiiDA defaults.

To delete, send `DELETE /v0/profiles/{profile_uuid}/nodes/{identifier}` with
`{"confirmed_uuids": ["..."], "traversal_rules": {...}}`, supplying every UUID
from the preview and the same traversal options. The server recomputes the
cascade and returns 409 without deleting if it differs. AiiDA computes the
cascade before its deletion transaction, so concurrent provenance changes can
still occur after the comparison. Deletion does not stop running processes or
clean remote working directories; handle those separately before deleting.

## Node comments

`GET /v0/profiles/{profile_uuid}/comments` lists comments with the usual
filtering, sorting, pagination, and `include=node,user` options.
`GET /comments/{identifier}` retrieves one comment;
`GET /nodes/{identifier}/comments` and `GET /comments/{identifier}/node`
follow the node relationship. Identifiers accept a PK or UUID. These reads
remain available in read-only mode.

`POST /comments` accepts `{"node": "<PK or UUID>", "content": "..."}` and
attributes the comment to the active profile's default user, as the AiiDA CLI
does. `PATCH /comments/{identifier}` accepts only `{"content": "..."}`;
`DELETE /comments/{identifier}` removes the comment without deleting its node.
Missing nodes, comments, or default users return 404.

## Node downloads

`GET /v0/profiles/{profile_uuid}/nodes/{identifier}/repo/contents` downloads a
node's repository as a ZIP, or one file when `filename` is supplied.
Individual files are copied in bounded chunks to request-owned temporary disk
storage before download; sufficient temporary disk space is required.
ZIP generation still buffers the archive in memory.

`GET /v0/profiles/{profile_uuid}/nodes/{identifier}/download?format=...` returns an attachment and
remains available in read-only mode. Supported formats are:

- Data exports listed by `/v0/nodes/download-formats` (for example `json`).
- `archive`: an AiiDA `.aiida` archive of the node and its provenance.
  The optional `options` query parameter is a JSON object forwarded to
  `create_archive`; `entities` and `filename` are reserved by the server.
  For a workflow-only export that does not traverse backwards to parent
  processes or creators of its inputs, pass
  `{"call_calc_backward":false,"call_work_backward":false,"create_backward":false}`.

Unsupported formats and malformed archive options return JSON:API validation
errors (422).
Export generation runs outside the event loop, and files are served from
request-owned temporary directories cleaned up after the response. Concurrent
exports of the same node do not share files or write into the server's working
directory.

## Process dumps

`GET /v0/profiles/{profile_uuid}/processes/{identifier}/dump` downloads a ZIP of a terminated, sealed
process's `ProcessNode.dump()` output, including called subprocesses and their
stored simulation input/retrieved files, organized using AiiDA's directory layout.
This is not an importable AiiDA archive and does not fetch remote working-directory
files. Use the node download endpoint with `format=archive` for an AiiDA archive.

Process dumps are available in read-only mode and do not change provenance.
Non-process or active/unsealed nodes return JSON:API validation errors (422);
missing processes return 404. Generation runs outside the event loop and uses
request-owned temporary files with the same cleanup lifecycle as node downloads.
The node download endpoint does not expose a `raw` format.

## Installation

```shell
pip install aiida-restapi
```

## Usage

To start the REST API, run:

```shell
aiida-restapi start [OPTIONS]
```

The startup output shows the selected profile and a clickable API URL ending
in `/v0`, which redirects to the endpoint list. The server root `/` is not
redirected. When a root path is configured, it is shown separately as the proxy
path. The proxy's public address may differ from the displayed host and port.

### Options

- `--root-path` External path prefix when behind a proxy (default: empty)
- `--host` Host to listen on (default: 127.0.0.1)
- `--port` Port to listen on (default: 8000)
- `--read-only` / `--read-write` Disable or enable state-changing routes (default: read-write)
- `--watch` Watch for changes and reload (default: False)
- `--profile` / `-p` Load an explicit AiiDA profile (default: AiiDA's configured default)

For example:

```shell
aiida-restapi start --profile production --host 127.0.0.1 --port 8000
```

The server information endpoint reports an `instance_id`, the API and
aiida-core versions, the API prefix, the loaded profile name and UUID,
`profile_scoped`, and whether the instance runs in read-only mode:

```text
GET /v0/server/info
```

The instance ID is generated when an application instance is created and is
stable for its lifetime. Responses are marked `Cache-Control: no-store`.
Different workers or independently created apps have different IDs, so a change
does not establish a restart when requests can reach multiple instances. The ID
is not an authentication mechanism.

`GET /v0/profiles` returns a JSON:API collection of profiles served by the API:

```json
{
  "jsonapi": { "version": "1.1" },
  "links": { "self": "http://127.0.0.1:8000/v0/profiles" },
  "data": [
    {
      "type": "profiles",
      "id": "76c1060c641d4c919057b1ae2f140c5b",
      "attributes": { "name": "production" }
    }
  ]
}
```

Currently the collection contains exactly one profile. Use its UUID in
`/v0/profiles/{profile_uuid}/...` for all profile-dependent routes, including
daemon, process, and plugin operations. Requests for a different UUID return
a JSON:API 409 error before the operation executes. Malformed UUIDs return 422.
Server information and profile discovery remain unscoped.

The profile UUID is an identity check, not authentication; copied profiles can
share a UUID.

`POST /v0/server/restart` requests a restart of a server started with
`aiida-restapi start`. A `202` with an empty body means the request was accepted,
not that the server is ready. The server drains active requests, then re-executes
the original command in a fresh Python interpreter, preserving CLI options and
environment. Clients should wait for the API to become available again; restart
can fail during startup and active long-lived connections can delay shutdown.
For a single-instance CLI server, record `instance_id` before requesting the
restart and poll server info until it returns a different ID, with a bounded
timeout. A successful response with the old ID can still come from the draining
server. Older servers may not provide an ID. A new ID indicates that an app
instance responds, not that every plugin is healthy.
With `--port 0`, the OS can assign a different port after restart.
Overlapping requests can be accepted together or receive a JSON:API `409` while
shutdown is pending. The endpoint is not mounted in read-only mode. External
ASGI hosts, multiple Uvicorn workers (`WEB_CONCURRENCY` greater than 1), and
the development-only `--watch` mode return a JSON:API `503`; restart those
using their host or supervisor instead. As with other write operations,
deployments must restrict access to this endpoint.

## Configuration

Set `AIIDA_RESTAPI_CONFIG` to the path of a JSON configuration file. For example:

```json
{
  "root_path": "/aiida",
  "read_only": true,
  "profile": "production",
  "cors": {
    "allow_origins": ["https://app.example.org"],
    "allow_origin_regex": "https?://localhost(:\\d+)?"
  },
  "compression": {
    "gzip": {
      "enabled": true,
      "minimum_size": 500,
      "compresslevel": 6
    }
  }
}
```

For `root_path`, `read_only`, and `profile`, explicitly supplied CLI options
override `AIIDA_RESTAPI_ROOT_PATH`, `AIIDA_RESTAPI_READ_ONLY`, and
`AIIDA_RESTAPI_PROFILE`, respectively; environment variables override the JSON
file, which overrides defaults. `AIIDA_RESTAPI_READ_ONLY` accepts `1` or `0`.
Invalid configuration or an unavailable profile storage prevents startup.
Without a configured profile, AiiDA uses its default profile.

The root path is the external prefix, not part of the `/v0` API prefix. It must
be empty, `/`, or begin with `/` without a trailing slash, query, or fragment.
For example, configure a reverse proxy to strip `/aiida` before forwarding to
the API, and set `root_path` to `/aiida`. Use the same root path when starting
Uvicorn directly; `aiida-restapi start` configures it automatically.

By default, the API allows requests from localhost.
Read-only mode and CORS are not authentication or authorization; secure the
API and its proxy appropriately before exposing it to other users or networks.

Gzip compression is enabled by default for responses of at least 500 bytes when
the client advertises `Accept-Encoding: gzip`. It also applies to streamed file
responses, skips responses already encoded and Server-Sent Events, and adds
`Vary: Accept-Encoding`. Set `compression.gzip.enabled` to `false` to disable
it. For more details on CORS, see the
[FastAPI CORS documentation](https://fastapi.tiangolo.com/tutorial/cors/#configure-cors).

## Router plugins

Packages installed in the REST API's Python environment can register an
`aiida_restapi.plugins.PluginRouter` using the `aiida.server.routers`
entry-point group. Its entry-point name becomes the URL namespace below
`/v0/profiles/{profile_uuid}/plugins/`. For example:

```toml
[project.entry-points."aiida.server.routers"]
aiidalab_qe = "aiidalab_qe.api:router"
```

The referenced attribute must be a `PluginRouter` containing a `read_router`,
`write_router`, or both. Add routes according to their side effects, not their
HTTP method: a POST that only reads data belongs in `read_router`. Both routers
are mounted at `/v0/profiles/{profile_uuid}/plugins/aiidalab_qe/` and appear in OpenAPI when enabled.
In read-only mode, only `read_router` is mounted, including any read-only POST
routes; `write_router` is omitted. Plugin routes must follow the API's response
conventions and document their side effects.

ORM-using plugin endpoints must use `StorageSessionRoute` (or subclass it).
For async endpoints, execute each complete synchronous ORM operation with
`run_in_storage_thread`, returning detached plain data before awaiting other
work. Dependencies, background tasks, WebSockets and streaming generators
that access AiiDA must manage their own short synchronous `storage_session`
boundary on the same thread. Do not retain ORM objects across boundaries or
await while holding one. These boundaries serialize ORM operations per API
process as a temporary AiiDA workaround; see
[session ownership](docs/architecture.md#session-ownership) for limitations.
WebSocket routes are also profile-scoped and must be placed in the write router
when they can change state. Their owning plugin must document the protocol and
enforce appropriate authorization and origin checks; HTTP JSON:API conventions
do not apply to WebSocket messages.
Deployments must treat installed router plugins as trusted code. Use built-in
AiiDA write endpoints for generic node creation and process submission.
Install the plugin package into the same Python environment as the REST API
process. For the QE app, install the router extra:

```shell
pip install -e "path/to/plugin[restapi]"
```

## Examples

See the [examples](https://github.com/aiidateam/aiida-restapi/tree/master/examples) directory.

### Collection queries

Resource collections use JSON:API-style query parameters:

```text
GET /nodes?filter[node_type]=data.core.int.Int.&sort=-ctime&page[offset]=0&page[limit]=10
```

- `filter[field]=value` and `filter[field][eq]=value` test equality
- `filter[field][in]=["value1","value2"]` tests membership
- `filter[field][lt|le|gt|ge]=value` compares numeric values
- `filter[field][like|ilike]=pattern` matches strings using SQL `%` and `_` wildcards
- `filter[field][contains]=["value1","value2"]` tests array containment
- `filter[field][of_length|shorter|longer|has_key]=value` filters arrays and dictionaries
- `filter[field][~operator]=value` negates any supported leaf operator
- `sort=field,-other` sorts ascending and descending, respectively
- `page[offset]` and `page[limit]` control offset pagination
- `include=relationship,other` includes related resources
- Nested dictionary values use dot-separated fields, for example `filter[attributes.config.timeout][ge]=30`
- `in` and `contains` operators, and their negated forms, require a non-empty JSON array
- Values are decoded as JSON scalars when possible
- Repeated constraints are combined with AND
- Repeated `in` constraints are flattened
- General boolean grouping (e.g., `OR`) is intentionally reserved for `POST /querybuilder`

## Development

```shell
git clone https://github.com/aiidateam/aiida-restapi .
cd aiida-restapi
```

To reload the API on changes, run:

```shell
aiida_restapi start --watch
```

### Setting up pre-commit

We use pre-commit to take care for the formatting, type checking and linting.

```shell
pip install -e .[pre-commit]  # install extra dependencies
pre-commit run # running pre-commit on changes
pre-commit run --all-files # running pre-commit on every file
pre-commit run pylint --all-files # run only the linter on every file
```

One can also set up pre-commit to be run on every commit

```shell
pre-commit install
# pre-commit uninstall # to disable it again
```

### Running tests

With tox the tests can be run

```shell
pip install tox
tox -e py311 # run all tests for Python 3.11
tox -av # see all supported environments
```

tox will create a custom environment to run the tests in. If you want to run the
tests inside your current environment

```shell
pip install -e .[testing]  # install extra dependencies
pytest -v
```

See the [developer guide](http://aiida-restapi.readthedocs.io/en/latest/developer_guide/index.html) for more information.

### GraphQL

GraphQL is temporarily disabled. Its source, tests, and guide remain in the
repository but are excluded from routine checks and published documentation.
Its dependencies are not included.

## License

MIT

## Contact

leopold.talirz@gmail.com
chrisj_sewell@hotmail.com
