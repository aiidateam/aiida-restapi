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

## Request transaction cleanup

AiiDA storage sessions are bound to threads. An ORM read can open an implicit
session transaction before an API operation enters `storage.transaction()`.
If that operation writes and then fails, the transaction context rolls back its
savepoint but leaves the outer session transaction open in the request worker.
With SQLite storage, a failed group-node move can consequently retain a write
lock and cause subsequent operations to fail with `database is locked`.

The move's membership changes are rolled back, but the request's storage
session still needs proper cleanup without discarding a caller's legitimate
outer transaction. Resolve session and transaction ownership with AiiDA
before release. The group rollback regression test explicitly rolls back the
SQLite session in the request thread after the failed operation, so the next
test can reset storage. This is test-only cleanup, not a fix for API requests.

On SQLite, `test_move_all_and_invalid_destination` can also fail with
`database is locked` when a successful move follows invalid move requests and
a membership read; this also occurs with the original group service logic.
The test cleans up SQLite transactions in the request threads after move
operations and in the test thread before the write request. This cleanup is
also test-only.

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
