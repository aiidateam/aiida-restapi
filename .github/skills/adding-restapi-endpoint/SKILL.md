---
name: adding-restapi-endpoint
description: Use when adding or changing a built-in aiida-restapi HTTP endpoint, resource, or response contract.
---

# Adding an aiida-restapi endpoint

1. Decide whether the endpoint is truly AiiDA-generic. Keep app-specific
   operations in the owning app's registered router plugin.
2. Inspect the nearest router, model, service, and endpoint tests. Keep HTTP
   concerns in `aiida_restapi/routers/`; reuse `models/`, `services/`, and
   `jsonapi/` abstractions.
3. Define the request and response contract before implementation. Preserve
   JSON:API resource, relationship, pagination, and error conventions.
4. Keep AiiDA profile/ORM access in the server layer. Do not expose credentials
   or reconstruct AiiDA semantics in a client.
5. Add focused tests for successful responses, invalid input, errors, and
   read-only behavior where relevant. Update the README and OpenAPI-facing
   documentation with public endpoint changes.
6. Run targeted tests, then the documented checks:

   ```sh
   pip install -e '.[testing]'
   pytest -v tests/<relevant-test-file>.py
   pre-commit run --all-files
   ```

`AIIDA_RESTAPI_READ_ONLY=1` mounts only built-in and plugin read routers.
Plugins must return `aiida_restapi.plugins.PluginRouter` and classify routes
by side effect, not HTTP method: read-only POST operations belong in
`read_router`, while mutations belong in `write_router`. Add tests confirming
read routes remain available and write routes are absent in read-only mode.
