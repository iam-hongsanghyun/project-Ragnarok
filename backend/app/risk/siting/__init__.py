"""Siting: a renewable potential that the user has, attached to the buses of the model and added as plants.

Ragnarok does not analyse land, slope or exclusions. The user brings the result of such an analysis: points or areas with a carrier and a greatest capacity. This
package shares it among the buses, cuts it into plants and adds them to the model.

* :mod:`.potential` reads the file and reports every row that cannot be used;
* :mod:`.share` with :mod:`.sphere` divides the places among the buses;
* :mod:`.availability` puts hourly availability on the snapshots, and :mod:`.weather` fills what is missing on request;
* :mod:`.cut` makes plants, best places first;
* :mod:`.plan` puts these together with what stands already and what is still missing;
* :mod:`.entry` writes the plants for expansion, as existing ones, or as projects of the market simulation, and takes them out again;
* :mod:`.hooks` holds a plant that can be built in several years to its potential;
* :mod:`.screening` compares sites and regions on their history (correlation, portfolios) and hands chosen sites on as a potential;
* :mod:`.tables` reads tables and series, for a potential and for the screening;
* :mod:`.store` keeps the files, :mod:`.routes` serves ``/api/siting``.
"""
