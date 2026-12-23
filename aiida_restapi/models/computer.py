"""Pydantic models for computer operations."""

from __future__ import annotations

import typing as t

import pydantic as pdt
from typing_extensions import Required, TypedDict


@pdt.with_config(pdt.ConfigDict(extra='forbid', strict=True))
class MutableComputerFields(TypedDict, total=False):
    """Fields that can be changed on a stored computer."""

    label: t.Annotated[str, pdt.Field(min_length=1, max_length=255)]
    description: str


@pdt.with_config(pdt.ConfigDict(extra='forbid', strict=True))
class DuplicateComputerFields(TypedDict, total=False):
    """Computer setup overrides for a duplicate; authentication is not copied."""

    label: Required[t.Annotated[str, pdt.Field(min_length=1, max_length=255)]]
    hostname: t.Annotated[str, pdt.Field(min_length=1, max_length=255)]
    description: str
    transport: str
    scheduler: str
    shebang: str
    work_dir: str
    mpirun_command: str
    mpiprocs_per_machine: t.Annotated[int, pdt.Field(gt=0)] | None
    default_memory_per_machine: t.Annotated[int, pdt.Field(gt=0)] | None
    prepend_text: str
    append_text: str
