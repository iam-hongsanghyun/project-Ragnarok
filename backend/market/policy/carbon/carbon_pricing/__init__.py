"""Carbon-pricing module: declares the carbon price of a run as an objective term (:mod:`.hooks`) and previews it (:mod:`.routes`).

The price series and the term are part of the engine: :mod:`backend.run.engine.emission_charges`.
"""
from __future__ import annotations

# results/analysis/company/finance.py still asks this package for it; delete this line together with that import.
from backend.app.hook_registry.table import use

effective_marginal_cost = use("emission_charges.effective_marginal_cost")
