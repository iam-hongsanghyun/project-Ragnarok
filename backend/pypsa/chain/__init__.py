"""Linked optimisation stages on PyPSA's own objects (design: ``docs/optimisation-chain.md``).

Built so far: the path rule (:mod:`.paths`), which makes a rolling run follow a plan for yearly limits and storage, and
the tables that carry such a plan from a solved network (:mod:`.handoff`).
"""
