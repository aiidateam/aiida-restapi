# Known issues

## SSH proxy commands and deployment isolation

Computer configuration accepts proxy commands that execute on the REST API
host as the server process user when a transport is opened, including by
Computer and InstalledCode diagnostics. The current deployment assumption is
one environment per user. Before supporting shared environments, review
authorization, isolation, and the ability to configure and execute commands
with the team. The strict target host-key policy does not enforce host-key
verification inside a proxy command.
