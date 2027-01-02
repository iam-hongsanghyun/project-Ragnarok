"""What the seller of a contract on the price of electricity is paid for 1 MWh."""
from __future__ import annotations

import numpy as np


def seller_payment(price: np.ndarray, strike: float, structure: str, cap_price: float | None = None) -> np.ndarray:
    r"""Payment to the seller for 1 MWh at each settlement price (currency/MWh); below 0 the seller pays.

    Algorithm:
        $$ h_{cfd} = K - \pi, \quad h_{floor} = \max(K - \pi, 0), \quad h_{cap} = -\max(\pi - C, 0), \quad h_{collar} = h_{floor} + h_{cap} $$
        ASCII: cfd = K - p; floor = max(K - p, 0); cap = -max(p - C, 0); collar = floor + cap

        :math:`\pi`: ``price``, :math:`K`: ``strike``, :math:`C`: ``cap_price`` (all currency/MWh).
    """
    floor, cap = np.maximum(strike - price, 0.0), np.maximum(price - (cap_price or 0.0), 0.0)
    return {"cfd": strike - price, "floor": floor, "cap": -cap, "collar": floor - cap}[structure]
