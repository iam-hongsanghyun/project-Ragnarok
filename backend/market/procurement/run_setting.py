"""What the module states of its run settings (:mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

from backend.app.hook_registry.table import use

RunSetting = use("hook_registry.RunSetting")

SETTINGS = (
    RunSetting(
        "procurementConfig", "procurementSite", "procurement of a site",
        default=lambda: {"enabled": False},
        clone=lambda c: {"enabled": bool(c.get("enabled")), **({"gridRun": str(c["gridRun"])} if c.get("gridRun") else {})},
        text="Solve the site of a buyer instead of the whole model, from the tables of Market > Procurement (get_procurement): {enabled}. ",
        meaning="Procurement: solve the site of a buyer, from the tables of Market > Procurement, instead of the whole model. Result key procurement.",
        reader="backend/market/procurement/hooks.py",
        fields={
            "enabled": ("boolean", None, "Solve the sites of RAGNAROK_BuySites instead of the whole model: offers, tariff, market price and own equipment of a buyer (Market > Procurement)."),
            "gridRun": ("string", None, "A stored run with procurementGridConfig.enabled: its price at the bus of each site is the market price, in the place of that of the table. Blank = the table."),
        },
        beside=(
            {"path": "options.procurementConfig.applied", "type": "object", "meaning": "Filled in by the backend at submit time (how the site was taken out of the model); do not send.", "default": None, "source": "api", "reader": "backend/market/procurement/hooks.py"},
        ),
        other_problem=True,
    ),
    RunSetting("procurementGridConfig", "procurementLoop", "the grid run of a price loop", stored="", other_problem=True),
)
