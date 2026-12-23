"""The price a yearly decision can expect when no daily market has run: every plant offers at its variable cost, and the daily dispatch prices the years ahead.

The clock calls :func:`outlook` where it would otherwise hand the finance part the days of the years before; :mod:`.figures` makes the same prices readable.
"""

from .ahead import OutlookFound, look_ahead, outlook
from .days import SHEET, chosen_days, lacking
from .remarks import remarks

__all__ = ["SHEET", "OutlookFound", "chosen_days", "lacking", "look_ahead", "outlook", "remarks"]
