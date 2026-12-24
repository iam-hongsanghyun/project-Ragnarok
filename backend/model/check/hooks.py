"""Model-check module hooks (see :mod:`backend.app.hook_registry.module_hooks`)."""
from __future__ import annotations

from backend.app.hook_registry import module_hooks as mh

from . import on_log  # noqa: F401 - registers the operations of the repairs
from .diagnostics import diagnose_infeasibility, diagnosis_text


def _diagnose(ctx: mh.RunContext) -> dict[str, str]:
    diag = diagnose_infeasibility(ctx.network)
    return {"headline": diag["headline"], "text": diagnosis_text(diag)}


mh.register("diagnose", "infeasibility", _diagnose, module="model-check", order=10)
