"""Procurement: what a buyer of energy signs, under which tariff and with which equipment of its own, at the least cost.

The site of the buyer is a small network of its own. A run with ``options.procurementConfig.enabled`` solves the site and nothing else; it goes
through the queue and is stored like any run. Every part is there when it has rows and absent when it has none: offers, a tariff, a market price,
an export price, own equipment.

=================  ==================================================================================================
:mod:`.tables`     the sheets ``RAGNAROK_BuySites``, ``RAGNAROK_BuyOffers``, ``RAGNAROK_BuyTariffs``: their columns and what is wrong in a row
:mod:`.terms`      price of an offer, payment of a settled one, tariff price by hour
:mod:`.resolve`    the rows on the snapshots of a run: prices, profiles, what is missing
:mod:`.site`       takes the site out of a model; writes the rows of a new site
:mod:`.solve`      offers, tariff and export in the problem
:mod:`.bill`       the result block ``procurement``
:mod:`.edit`       changes of the rows and series
=================  ==================================================================================================

Design and next steps: ``docs/plan-procurement.md``. Equations: ``docs/ALGORITHM.md``, "Procurement".
"""
