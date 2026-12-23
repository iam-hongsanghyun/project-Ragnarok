"""PPAs between generators and consumers: the price range of each pair, who signs with whom, and the sheets they are stated in.

``ranges`` gives the seller's lowest and the buyer's highest price of every pair, ``match`` the contracts that are signed. Both only read: what they find is
rows for ``RAGNAROK_SimContracts``. They are for the yearly decision (LT), after the finance of the projects and before the actors are asked.
"""

from __future__ import annotations

from .matching import (
    Matches,
    Signed,
    match,
    match_projects,
    offered_to,
    ranges,
    seller_share,
)
from .ranges import Buyer, Pair, Plant, Seller, buyer_highest, judge, seller_lowest

__all__ = ["Buyer", "Matches", "Pair", "Plant", "Seller", "Signed", "buyer_highest", "judge", "match", "match_projects", "offered_to", "ranges", "seller_lowest", "seller_share"]
