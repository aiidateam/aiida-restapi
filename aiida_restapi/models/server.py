"""Pydantic models for server information and endpoints."""

from __future__ import annotations

import pydantic as pdt


class ServerInfo(pdt.BaseModel):
    """API version information."""

    instance_id: str = pdt.Field(
        description='Identifier generated for each application instance',
    )
    api_major_version: str = pdt.Field(
        description='Major version of the API',
        examples=['0'],
    )
    api_minor_version: str = pdt.Field(
        description='Minor version of the API',
        examples=['1'],
    )
    api_revision_version: str = pdt.Field(
        description='Revision version of the API',
        examples=['0a1'],
    )
    api_prefix: str = pdt.Field(
        description='Prefix for all API endpoints',
        examples=['/api/v0'],
    )
    aiida_version: str = pdt.Field(
        description='Version of the AiiDA installation',
        examples=['2.8.0'],
    )
    profile_name: str | None = pdt.Field(
        default=None,
        description='Name of the AiiDA profile loaded by this API instance',
        examples=['default'],
    )
    profile_uuid: str | None = pdt.Field(
        default=None,
        description='UUID of the AiiDA profile loaded by this API instance',
    )
    profile_scoped: bool = pdt.Field(
        description='Whether profile-dependent operations require a profile-scoped path',
    )
    read_only: bool = pdt.Field(
        description='Whether state-changing REST API routes are disabled',
        examples=[False],
    )


class ServerEndpoint(pdt.BaseModel):
    """API endpoint."""

    path: str = pdt.Field(
        description='Path of the endpoint',
        examples=['../server/endpoints'],
    )
    group: str | None = pdt.Field(
        description='Group of the endpoint',
        examples=['server'],
    )
    methods: set[str] = pdt.Field(
        description='HTTP methods supported by the endpoint',
        examples=['GET'],
    )
    description: str = pdt.Field(
        '-',
        description='Description of the endpoint',
        examples=['Get a JSON-serializable dictionary of all registered API routes.'],
    )
