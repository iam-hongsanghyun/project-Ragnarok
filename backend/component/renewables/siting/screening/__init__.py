"""Screening — statistical pre-screen of sites and regions on historical series.

A part of Siting: :mod:`.datasets` (parse, validate, store per session: site, region and reference datasets) and
:mod:`.correlation` (resampling, correlation, region aggregation, within /
between-region structure, complementarity, portfolio optimiser, clustering -
pure functions). HTTP surface ``/api/screening/*`` (:mod:`.routes`).
It only analyses: chosen sites become a potential of :mod:`backend.component.renewables.siting`, which adds plants.
"""
