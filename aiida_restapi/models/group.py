"""Pydantic models for group operations."""

from __future__ import annotations

import typing as t
from uuid import UUID

import pydantic as pdt
from typing_extensions import Self, TypedDict

GroupLabel = t.Annotated[str, pdt.Field(min_length=1, max_length=255)]
GroupEntityIdentifier = t.Annotated[int, pdt.Field(strict=True, gt=0)] | UUID


@pdt.with_config(pdt.ConfigDict(extra='forbid', strict=True))
class MutableGroupFields(TypedDict, total=False):
    """Fields that can be changed on a stored group."""

    label: GroupLabel
    description: str
    extras: dict[str, pdt.JsonValue]


class GroupNodeList(pdt.BaseModel):
    """Node identifiers to add to a group."""

    model_config = pdt.ConfigDict(extra='forbid')

    nodes: t.Annotated[list[GroupEntityIdentifier], pdt.Field(min_length=1)]


class GroupNodeSelection(pdt.BaseModel):
    """Select explicit nodes or all nodes in a group."""

    model_config = pdt.ConfigDict(extra='forbid')

    nodes: list[GroupEntityIdentifier] = pdt.Field(default_factory=list)
    all_nodes: pdt.StrictBool = False

    @pdt.model_validator(mode='after')
    def validate_selection(self) -> Self:
        """Require exactly one selection mode."""
        if bool(self.nodes) == self.all_nodes:
            raise ValueError('Specify either nodes or all_nodes=true.')
        return self


class GroupMoveNodes(GroupNodeSelection):
    """Node selection and destination for a move."""

    target: GroupEntityIdentifier


class GroupCopy(pdt.BaseModel):
    """Destination label for a group copy."""

    model_config = pdt.ConfigDict(extra='forbid', strict=True)

    label: GroupLabel
