"""Carbon-pricing module hooks (see :mod:`backend.app.core.hook_registry.module_hooks`)."""
from __future__ import annotations

from functools import partial

from backend.app.core.hook_registry import module_hooks as mh
from backend.pypsa.emission_charges import extra_functionality

# price x emissions, added to the objective after PyPSA built it; a no-op without a price. The carrier
# factors are the run's one shared map (RunContext.emissions_factors), not a read of the module's own.
mh.register(
    "constraints", "carbon-pricing",
    lambda ctx: partial(extra_functionality, carrier_factors=ctx.emissions_factors),
    module="carbon-pricing", order=10,
)
