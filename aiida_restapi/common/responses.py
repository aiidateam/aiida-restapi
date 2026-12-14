"""Responses module."""

from __future__ import annotations

import typing as t
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote

from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse


def get_file_download_headers(filename: str) -> dict[str, str]:
    """Return attachment headers with an encoded download filename."""
    return {'Content-Disposition': f"attachment; filename={filename!r}; filename*=UTF-8''{quote(filename)}"}


def download_directory() -> t.Generator[Path, None, None]:
    """Keep generated files alive through a request-scoped response, including on failure."""
    with TemporaryDirectory(prefix='aiida-download-') as directory:
        yield Path(directory)


class EncodedJsonResponse(JSONResponse):
    """JSONResponse that encodes its content as jsonable."""

    def render(self, content: t.Any) -> bytes:
        content = jsonable_encoder(content, exclude_none=True)
        return super().render(content)


class JsonApiResponse(EncodedJsonResponse):
    """JSONResponse for JSON:API media type."""

    media_type = 'application/vnd.api+json'


class JsonSchemaResponse(EncodedJsonResponse):
    """JSONResponse for JSON Schema media type."""

    media_type = 'application/schema+json'
