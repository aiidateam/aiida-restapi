"""Models for Code operations."""

import typing as t

import pydantic as pdt
from typing_extensions import Required, TypedDict


@pdt.with_config(pdt.ConfigDict(extra='forbid', strict=True))
class DuplicateCodeFields(TypedDict, total=False):
    """Overrides for duplicating an existing Code without changing its subtype."""

    label: Required[t.Annotated[str, pdt.Field(min_length=1, max_length=255)]]
    description: str
    default_calc_job_plugin: str | None
    prepend_text: str
    append_text: str
    use_double_quotes: bool
    with_mpi: bool | None
    wrap_cmdline_params: bool
    computer: t.Annotated[int, pdt.Field(gt=0)] | str
    filepath_executable: str
    engine_command: str
    image_name: str
    hide_original: bool
