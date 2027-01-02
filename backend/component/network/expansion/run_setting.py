"""What the module states of its run settings (:mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

from typing import Any

from backend.app.hook_registry.table import use

RunSetting = use("hook_registry.RunSetting")


def _as_option(stated: dict[str, Any] | None) -> dict[str, Any] | None:
    """The block of a run: the sizes and the thresholds of the links by name."""
    it = stated or {}
    if not it.get("enabled"):
        return None
    block = {k: it[k] for k in ("enabled", "msqThreshold", "minIterations", "maxIterations", "fractionalLastUnitSize", "lineThreshold") if it.get(k) is not None}
    if (it.get("lineUnitSize") or 0) > 0:
        block["lineUnitSize"] = it["lineUnitSize"]
    links = [x for x in it.get("links") or [] if x.get("link") and (x.get("unitSize") or 0) > 0]
    if links:
        block["linkUnitSize"] = {x["link"]: x["unitSize"] for x in links}
    thresholds = {x["link"]: x["threshold"] for x in links if x.get("threshold") is not None}
    if thresholds:
        block["linkThreshold"] = thresholds
    return block


SETTINGS = (
    RunSetting(
        "iterativeExpansion", "iterativeExpansion", "iterative transmission expansion",
        stored="advanced",
        default=lambda: None,
        text="Iterative transmission expansion: {enabled, msqThreshold, minIterations, maxIterations, lineUnitSize (MVA), lineThreshold, "
             "fractionalLastUnitSize, links: [{link, unitSize (MW), threshold}]}. {} = off.",
        bounds={"msqThreshold": {"least": 0}, "minIterations": {"least": 0}, "maxIterations": {"least": 1}, "lineUnitSize": {"above": 0}, "lineThreshold": {"least": 0, "most": 1}},
        keys=("enabled", "msqThreshold", "minIterations", "maxIterations", "lineUnitSize", "lineThreshold", "fractionalLastUnitSize", "links"),
        partly={"msqThreshold": 0.05, "minIterations": 1, "maxIterations": 10, "fractionalLastUnitSize": False, "links": []},
        as_option=_as_option,
        not_one_problem=True,
    ),
)
