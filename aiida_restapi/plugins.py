"""Types for registered REST API router plugins."""

from dataclasses import dataclass

from fastapi import APIRouter


@dataclass(frozen=True)
class PluginRouter:
    """Separate read and write routes for an AiiDA REST API plugin."""

    read_router: APIRouter | None = None
    write_router: APIRouter | None = None

    def __post_init__(self) -> None:
        if self.read_router is None and self.write_router is None:
            raise ValueError('A plugin must provide a read router, a write router, or both.')
        if self.read_router is not None and not isinstance(self.read_router, APIRouter):
            raise TypeError('A plugin read_router must be a FastAPI APIRouter.')
        if self.write_router is not None and not isinstance(self.write_router, APIRouter):
            raise TypeError('A plugin write_router must be a FastAPI APIRouter.')
