# Decisions

## Computer configuration export

The API exports computer setup but does not expose the CLI's configuration
export. Per-user transport configuration can contain authentication parameters
and other sensitive values; returning it would violate the API's no-secrets
contract. The existing configuration endpoint accepts supported settings but
returns only non-sensitive configuration status.
