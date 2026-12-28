from __future__ import annotations

import typing as t
from datetime import datetime

import pydantic as pdt
from aiida import orm
from aiida.common.pydantic import get_metadata
from typing_extensions import TypedDict

from .base import Attributes, JsonApiCollectionDocument, JsonApiResourceDocument, Resource


def attributes_of(orm_class: type[orm.Entity]) -> type[Attributes]:
    """Dynamically derive Attributes class for a given AiiDA ORM class."""

    fields: dict[str, t.Any] = {}
    for key, field in orm_class.ReadModel.model_fields.items():
        if get_metadata(field, 'may_be_large') or get_metadata(field, 'write_only'):
            continue
        try:
            orm.entities.EntityTypes(key)
        except ValueError:
            fields[key] = (field.annotation, field)

    return pdt.create_model(
        f'{orm_class.__name__}Attributes',
        __base__=Attributes,
        **fields,
    )


UserAttributes = attributes_of(orm.User)
UserResource = Resource[UserAttributes]  # type: ignore
UserResourceDocument = JsonApiResourceDocument[UserResource]
UserCollectionDocument = JsonApiCollectionDocument[UserResource]

ComputerAttributes = attributes_of(orm.Computer)
ComputerResource = Resource[ComputerAttributes]  # type: ignore
ComputerResourceDocument = JsonApiResourceDocument[ComputerResource]
ComputerCollectionDocument = JsonApiCollectionDocument[ComputerResource]

GroupAttributes = attributes_of(orm.Group)
GroupResource = Resource[GroupAttributes]  # type: ignore
GroupResourceDocument = JsonApiResourceDocument[GroupResource]
GroupCollectionDocument = JsonApiCollectionDocument[GroupResource]

CommentAttributes = attributes_of(orm.Comment)
CommentResource = Resource[CommentAttributes]  # type: ignore
CommentResourceDocument = JsonApiResourceDocument[CommentResource]
CommentCollectionDocument = JsonApiCollectionDocument[CommentResource]

NodeAttributes = attributes_of(orm.Node)
NodeResource = Resource[NodeAttributes]  # type: ignore
NodeResourceDocument = JsonApiResourceDocument[NodeResource]
NodeCollectionDocument = JsonApiCollectionDocument[NodeResource]


class NodeDeletionEntry(pdt.BaseModel):
    """A node included in a deletion preview."""

    uuid: str
    pk: int
    node_type: str
    label: str


class NodeDeletionPreviewAttributes(Attributes):
    """The complete node deletion cascade for the requested traversal rules."""

    nodes: list[NodeDeletionEntry]


NodeDeletionPreviewDocument = JsonApiResourceDocument[Resource[NodeDeletionPreviewAttributes]]


class LinkAttributes(Attributes):
    """Link attributes."""

    link_label: str = pdt.Field(
        description='The label of the link to the node.',
        examples=['structure'],
    )
    link_type: str = pdt.Field(
        description='The type of the link to the node.',
        examples=['input_calc'],
    )


LinkResource = Resource[LinkAttributes]
LinkCollectionDocument = JsonApiCollectionDocument[LinkResource]


class ProfileAttributes(Attributes):
    """Public information about an available AiiDA profile."""

    name: str


ProfileResource = Resource[ProfileAttributes]


class ComputerConfigurationAttributes(Attributes):
    """Non-sensitive configuration state for the default AiiDA user."""

    configured: bool
    enabled: bool | None = None


ComputerConfigurationDocument = JsonApiResourceDocument[Resource[ComputerConfigurationAttributes]]


class ComputerTestCheck(pdt.BaseModel):
    """Outcome of one diagnostic; details never contain remote output."""

    name: t.Literal['connection', 'shell', 'scheduler', 'username', 'workdir', 'cleanup']
    status: t.Literal['passed', 'failed', 'skipped']
    detail: str | None = None


class ComputerTestAttributes(Attributes):
    """Computer test outcome and cleanup state."""

    status: t.Literal['completed', 'timed_out']
    checks: list[ComputerTestCheck]
    cleanup: t.Literal['not_needed', 'complete', 'failed', 'unknown']


ComputerTestDocument = JsonApiResourceDocument[Resource[ComputerTestAttributes]]


@pdt.with_config(pdt.ConfigDict(extra='forbid', strict=True))
class ComputerConfigurationInput(TypedDict, total=False):
    """Supported per-user transport options; omitted fields retain their current values."""

    username: str
    port: t.Annotated[int, pdt.Field(ge=1, le=65535)]
    look_for_keys: bool
    key_filename: str
    timeout: t.Annotated[int, pdt.Field(gt=0)]
    allow_agent: bool
    proxy_jump: str
    proxy_command: str
    compress: bool
    gss_auth: bool
    gss_kex: bool
    gss_deleg_creds: bool
    gss_host: str
    load_system_host_keys: bool
    key_policy: t.Literal['RejectPolicy']
    use_login_shell: bool
    safe_interval: t.Annotated[float, pdt.Field(ge=0, allow_inf_nan=False)]


class ComputerConfigurationInputMeta(pdt.BaseModel):
    """Optional precondition on the default user's configuration presence."""

    model_config = pdt.ConfigDict(extra='forbid', strict=True)

    expected_configured: t.Annotated[
        bool,
        pdt.Field(description='Expected configuration presence; not an atomic or versioned concurrency check.'),
    ]


class ComputerConfigurationInputResource(pdt.BaseModel):
    """JSON:API resource identifying the Computer to configure."""

    model_config = pdt.ConfigDict(extra='forbid')

    type: t.Literal['computer-configuration']
    id: str
    attributes: ComputerConfigurationInput
    meta: ComputerConfigurationInputMeta | None = None


class ComputerConfigurationInputDocument(pdt.BaseModel):
    """JSON:API request for a partial Computer configuration update."""

    model_config = pdt.ConfigDict(extra='forbid')

    data: ComputerConfigurationInputResource


class InstalledCodeTestAttributes(Attributes):
    """Outcome of an InstalledCode executable check."""

    status: t.Literal['passed', 'failed', 'skipped', 'timed_out']
    reason: (
        t.Literal['relative_path', 'not_file', 'not_executable', 'check_failed', 'connection_or_check_failed'] | None
    ) = None


InstalledCodeTestDocument = JsonApiResourceDocument[Resource[InstalledCodeTestAttributes]]


class CalculationEntryPointAttributes(Attributes):
    """The registered name of a calculation entry point."""

    name: str


CalculationEntryPointsDocument = JsonApiCollectionDocument[Resource[CalculationEntryPointAttributes]]


class ProcessStatusAttributes(pdt.BaseModel):
    """Status details for a process node."""

    pk: int
    process_label: str | None = None
    node_type: str | None = None
    process_type: str | None = None
    process_state: str | None = None
    process_status: str | None = None
    paused: bool
    exit_status: int | None = None
    exit_message: str | None = None
    ctime: datetime
    mtime: datetime


class ProcessStatusResource(pdt.BaseModel):
    """JSON:API resource for process status."""

    id: str
    type: t.Literal['process-status']
    attributes: ProcessStatusAttributes


class ProcessStatusDocument(pdt.BaseModel):
    """JSON:API document containing a process status."""

    links: dict[str, str]
    data: ProcessStatusResource


class PausedProcessesDocument(pdt.BaseModel):
    """JSON:API collection document for paused process descendants."""

    links: dict[str, str]
    data: list[ProcessStatusResource]
    meta: dict[str, int]


class ProcessReportAttributes(pdt.BaseModel):
    """A stored AiiDA process log entry."""

    time: datetime
    loggername: str
    levelname: str
    message: str | None = None
    metadata: dict[str, t.Any]


class ProcessReportResource(pdt.BaseModel):
    """JSON:API resource for a process log entry."""

    id: str
    type: t.Literal['process-report']
    attributes: ProcessReportAttributes


class ProcessReportDocument(pdt.BaseModel):
    """JSON:API collection document for process log entries."""

    links: dict[str, str]
    data: list[ProcessReportResource]
    meta: dict[str, int]


class CalcJobOutputAttributes(pdt.BaseModel):
    """A snapshot of the CalcJob output file."""

    filename: str
    content: str
    offset: int
    next_offset: int
    total_size: int
    available: bool
    complete: bool
    reset: bool


class CalcJobOutputResource(pdt.BaseModel):
    """JSON:API resource for a CalcJob output snapshot."""

    id: str
    type: t.Literal['calcjob-output']
    attributes: CalcJobOutputAttributes


class CalcJobOutputDocument(pdt.BaseModel):
    """JSON:API document containing a CalcJob output snapshot."""

    links: dict[str, str]
    data: CalcJobOutputResource


class ProcessActionAttributes(pdt.BaseModel):
    """Result of a process-control action."""

    action: t.Literal['play', 'pause', 'kill']
    process_uuid: str
    process_state: str | None = None
    paused: bool


class ProcessActionResource(pdt.BaseModel):
    """JSON:API resource for a process-control action."""

    id: str
    type: t.Literal['process-action']
    attributes: ProcessActionAttributes


class ProcessActionDocument(pdt.BaseModel):
    """JSON:API document for a process-control action."""

    links: dict[str, str]
    data: ProcessActionResource
