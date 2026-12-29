"""The one composite plant builder: a plant is a bus, a capacity and a few key fields; every component it needs is derived.

A plant is a *group of ordinary PyPSA components* that share a ``plant`` id (a column on each row) and one row in the ``RAGNAROK_PLANTS`` registry sheet
(type, normalised spec, components). There is no separate engine: the rows go through the same fragment merge as every other import.

* :mod:`.types`          the register: generation, storage and demand each register their plant types
* :mod:`.catalog`        build, edit, place, detach, sync, templates
* :mod:`.registry`       plant ids, registry rows, list and delete as change sets (shared buses and carriers are kept); :mod:`.registry_rows` for a run
* :mod:`.fields`         what the types share: fields, size, cost
* :mod:`.technologies`   the technology values a plant takes, and what a blank one means
* :mod:`.results`        results of a stored run by plant id, on :mod:`.stored_run`
"""
