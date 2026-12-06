"""Pydantic models for AiiDA process endpoints."""

from __future__ import annotations

import typing as t
from datetime import datetime

import pydantic as pdt


class ProcessSubmission(pdt.BaseModel):
    """Request model for submitting an AiiDA process."""

    label: str = pdt.Field(
        '',
        description='The label of the process',
        examples=['My process', 'Test calculation'],
    )
    description: str = pdt.Field(
        '',
        description='The description of the process',
        examples=['This process calculates the sum of two numbers.'],
    )
    entry_point: str = pdt.Field(
        description='The entry point of the process',
        examples=['core.arithmetic.add'],
    )
    inputs: dict[str, t.Any] = pdt.Field(
        description='The inputs of the process',
        examples=[{'x': 1, 'y': 2}],
    )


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
