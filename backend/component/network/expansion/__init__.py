"""Expansion of the network: which assets are its own (the calculation is ``backend/app/expansion``), and the solve in rounds, because a line that grows changes its
impedance (``iterativeExpansion``).

The rounds are PyPSA's (:mod:`backend.component.network.expansion.iterative_expansion`); both hooks are declared in :mod:`.hooks`.
"""
