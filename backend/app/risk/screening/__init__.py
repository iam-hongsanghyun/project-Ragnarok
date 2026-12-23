"""Screening — statistical pre-screen of sites and regions on historical series.

A module of its own (formerly the Screening step of Siting): :mod:`.datasets`
(parse, validate, store per session: site, region and reference datasets) and
:mod:`.correlation` (resampling, correlation, region aggregation, within /
between-region structure, complementarity, portfolio optimiser, clustering -
pure functions). HTTP surface ``/api/screening/*`` (``app/risk/screening/routes.py``).
It only analyses: chosen sites go to :mod:`backend.app.risk.siting`, which adds plants.
"""
