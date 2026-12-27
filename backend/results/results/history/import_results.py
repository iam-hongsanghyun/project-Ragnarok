"""An imported result becomes a stored run."""
from __future__ import annotations

import hashlib
import logging
from typing import Any

from backend.app.hook_registry.table import use

from . import run_store


def _content_hash(raw: bytes) -> str:
    """SHA-256 of an uploaded file: importing the same bytes again returns the existing run."""
    return hashlib.sha256(raw).hexdigest()


def _store_bundle_as_run(
    bundle: dict[str, Any], filename: str, origin: str = "xlsx_import", content_hash: str | None = None
) -> dict[str, Any] | None:
    """Persist an imported bundle (model + results) as a stored run; return its meta.

    The one place an imported result becomes a run, so every server route (KPIs,
    companies, assets, metrics, period views, statistics, comparison) and History
    work on it exactly as on a solved run and the browser never derives a metric.

    * A Ragnarok project package already carries the derived analytics (summary,
      carrierMix, ...): kept verbatim.
    * A bare results workbook / network arrives with raw outputs only; the analytics
      are DERIVED from them (network rebuilt, outputs injected, the same extraction
      helpers a solve uses). Best-effort: on failure the raw outputs are still
      stored (openable, just sparser).

    ``content_hash`` (SHA-256 of the uploaded file) de-duplicates: a file already
    imported returns its existing run's meta and stores nothing.
    """
    if content_hash:
        existing = run_store.find_run_by_content_hash(content_hash)
        if existing is not None:
            return existing
    model = bundle.get("model") or {}
    scenario = bundle.get("scenario") or {}
    options = bundle.get("options") or {}
    options.setdefault("filename", filename)
    result = bundle.get("result") or {}
    outputs = result.get("outputs") or bundle.get("outputs") or {}
    has_derived = isinstance(result.get("summary"), list) and bool(result.get("summary"))
    if not has_derived and (outputs.get("series") or outputs.get("static")):
        derive_results_from_outputs = use("results_engine.derive_results_from_outputs")
        derive_imported_result = use("results_engine.derive_imported_result")

        log = logging.getLogger("pypsa_gui.import")
        # The full re-extraction first (pathway-capable, identical to a solve's
        # payload); the older injection-based derivation next (it also supplies a
        # default discount rate for extendable assets of a rate-less file).
        for derive in (
            lambda: derive_results_from_outputs(model, outputs, scenario, options),
            lambda: derive_imported_result(model, scenario, options, outputs),
        ):
            try:
                derived = derive()
                result = {**result, **derived, "outputs": outputs}
                break
            except Exception:  # noqa: BLE001
                log.exception("Analytics derivation failed for imported result %s", filename)
        else:
            log.error("Could not derive analytics for imported result %s; storing raw outputs", filename)
            result = {**result, "outputs": outputs}
    return run_store.store_run(model, scenario, options, result, origin=origin, content_hash=content_hash)


def _bundle_has_results(bundle: dict[str, Any]) -> bool:
    """Whether an imported bundle carries solved results (outputs or a derived summary)."""
    result = bundle.get("result") or {}
    outputs = result.get("outputs") or {}
    return bool(result.get("summary")) or bool(outputs.get("series") or outputs.get("static"))
