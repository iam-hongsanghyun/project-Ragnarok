"""What every request of ``/api/flow`` has in common."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict

from .schema import FlowValidationError


class Body(BaseModel):
    """A request: a field it has not got is refused, as a misspelt one would be passed over."""

    model_config = ConfigDict(extra="forbid")


@contextmanager
def said() -> Iterator[None]:
    """What is wrong with a Flow is the answer of the request."""
    try:
        yield
    except FlowValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
