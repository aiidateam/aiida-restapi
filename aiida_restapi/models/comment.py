"""Pydantic models for AiiDA comments."""

import pydantic as pdt

from aiida_restapi.common.types import EntityIdentifier


class CreateComment(pdt.BaseModel):
    """Fields required to add a comment to a node."""

    model_config = pdt.ConfigDict(extra='forbid')

    node: EntityIdentifier
    content: str


class MutableCommentFields(pdt.BaseModel):
    """The mutable content of a comment."""

    model_config = pdt.ConfigDict(extra='forbid')

    content: str
