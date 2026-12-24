"""Line-expansion module: solve in rounds, because a line that grows changes its impedance (``iterativeExpansion``).

The rounds are PyPSA's (:mod:`backend.network.expansion.iterative_expansion`); the hook is declared in :mod:`.hooks`.
"""
