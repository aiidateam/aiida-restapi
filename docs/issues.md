# Known issues

## Null values omitted from resource data

The shared JSON response encoder excludes null values recursively. For example,
a node extra explicitly stored as null is omitted when its extras are retrieved.
Review response serialization so optional JSON:API members can still be omitted
without dropping null values from user-provided resource data.

## Dump paths can escape the output directory

AiiDA's group dumper derives process directory paths from mutable node labels
without ensuring that they remain inside the dump root. Absolute labels or
path components can cause writes outside the requested output directory.
Nested process dumps can also construct paths from process and link labels.
The group dump endpoint must not be enabled until AiiDA addresses this.

In AiiDA, generate each directory name as a safe single path component and
enforce containment for all generated paths, including nested process paths.
The implementation must account for symlinks and concurrent filesystem
changes, not rely solely on a pre-check of node labels. Add regression tests
for absolute paths, traversal components, nested calls, and symlink races.
Review the existing process dump endpoint for the same underlying risk.

## AiiDA session and default-user workarounds

AiiDA's PostgreSQL and SQLite DOS storage sessions are thread-scoped and ORM
reads open implicit transactions. Without explicit worker-thread cleanup,
requests can exhaust the connection pool or retain SQLite write locks after
failed operations. The API closes each session at its owned synchronous
operation boundary; it must not close a caller-owned outer transaction.

The storage backend also caches a single default-user ORM object across
threads. Simultaneous entity creation can attach this same object to different
SQLAlchemy sessions and fail, even though all operations use the same AiiDA
user. As a temporary workaround, the API serializes participating ORM
operations within each server process and resets that cache at the boundary.
This reduces concurrency, and cannot protect ORM work that bypasses the shared
boundary. See the [extension contract](architecture.md#session-ownership).
Revisit both workarounds with AiiDA: provide explicit session ownership and a
session-safe default-user cache, then remove serialization when concurrent
operations have been verified.

## SQLAlchemy relationship warnings during node cloning

With the current AiiDA and SQLAlchemy environment, cloning an InstalledCode
can emit SQLAlchemy warnings about an unstored `DbNode` on the user or computer
relationship during autoflush. The duplication tests verify the stored Code's
owner and computer, but the warning originates in AiiDA's `Data.clone()`
path and merits upstream investigation. Similar warnings can occur when
constructing and linking unstored process nodes.

## SSH proxy commands and deployment isolation

Computer configuration accepts proxy commands that execute on the REST API
host as the server process user when a transport is opened, including by
Computer and InstalledCode diagnostics. The current deployment assumption is
one environment per user. Before supporting shared environments, review
authorization, isolation, and the ability to configure and execute commands
with the team. The strict target host-key policy does not enforce host-key
verification inside a proxy command.

## Cascading computer deletion

The CLI can delete a computer and its associated provenance nodes. The API
currently rejects computer deletion when nodes are associated. Cascading
deletion is deferred because AiiDA computes the node deletion set before its
deletion transaction and deletes the computer separately. Concurrent provenance
changes can invalidate a preview, and a failure can leave nodes deleted while
the computer remains. Revisit when a supported atomic operation can provide a
reliable preview and confirmation. Running scheduler jobs are not automatically
cancelled by the CLI.
