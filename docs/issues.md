# Known issues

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
