"""Names under which modules of different parts meet in one run: the engine keeps them, so each side loads and runs when the other is not there.

Reserve: a module whose units can hold it puts a provider into ``ctx.state``, and the reserves module asks the providers. The chain: a module that
keeps limits of its own leaves there what it has used, and a plan that is made again during a rolling run gives it back.
"""
from __future__ import annotations

from typing import Any

#: ``ctx.state`` key: other modules that hold reserve, as ``fn(n, snapshots, products, notes) -> {index of the product: [variables in MW]}``.
#: They run after the rows of their own module are in the model. Their variables are named ``<Component>-<attr of the product>`` + :data:`OTHERS`.
STATE_PROVIDERS = "reserveProviders"
#: A provider that is no flexible demand has an attribute ``is_plant`` and names its variables with :data:`PLANTS` instead.
OTHERS = "_flex"
PLANTS = "_plant"

#: ``ctx.state`` key: what a module's limits have used so far. Name -> function ``(first snapshot that is not counted) -> plain data``.
#: A new MT over the rest of the run gets it back from :func:`handed_over`, under the same name.
STATE_HAND_OVER = "chain_hand_over"


def handed_over(options: dict[str, Any] | None, name: str) -> Any | None:
    """What the rolling run left for the module ``name``; ``None`` in a run that starts from nothing."""
    stage = (options or {}).get("chainStage")
    state = stage.get("state") if isinstance(stage, dict) else None
    return ((state or {}).get("modules") or {}).get(name)
