"""Carbon-pricing module: declares the carbon price of a run as an objective term (:mod:`.hooks`) and previews it (:mod:`.routes`).

The price series and the term are part of the engine: :mod:`backend.pypsa.emission_charges`.
"""
from __future__ import annotations

# studies/company/finance.py still asks this package for it; delete this line together with that import.
from backend.pypsa.emission_charges import effective_marginal_cost  # noqa: F401
