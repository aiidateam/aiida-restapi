# Roadmap

This document records planned features and improvements for the AiiDA REST API.

## Multiple profiles

The API currently loads one configured or default AiiDA profile per server process.
Profile discovery exposes only that profile, and profile-dependent routes require its UUID.

Supporting several profiles concurrently is deferred until AiiDA provides safe, isolated profile, storage, daemon, and process access for concurrent requests.
The earlier multi-profile draft opened separate storage backends and temporarily switched the process-global profile for some operations; those mechanisms are deliberately not included.
Future work must also address backend lifecycle, profile discovery and availability, plugin behavior, error semantics, and concurrent access tests.

Keep the profile UUID route structure and JSON:API discovery collection compatible when extending the API to serve multiple profiles.
The UUID identifies a profile configuration, not an authenticated user or server.

## User management

Changing the profile's default user through the API is deferred.
The AiiDA CLI updates the profile configuration and refreshes the default-user cache in its own process, but other running AiiDA processes or API workers may retain stale state.
Revisit this endpoint if AiiDA provides a way to coordinate default-user changes across processes.

User deletion is not exposed: the AiiDA ORM does not provide a user deletion operation.
Revisit it if AiiDA provides a supported operation with appropriate provenance and integrity guarantees.
