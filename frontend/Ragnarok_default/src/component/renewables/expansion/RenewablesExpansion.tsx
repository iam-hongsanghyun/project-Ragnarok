/** Expansion of wind and solar generators. */
import React from 'react';
import { PartExpansion, type PartExpansionProps } from 'app/expansion/sections/PartExpansion';
import { useMarketLimits } from 'market/market/companies/build_limits/useMarketLimits';

export function RenewablesExpansion(props: PartExpansionProps) {
  return <PartExpansion {...props} {...useMarketLimits(props.market)} part="renewables" title="Expansion of wind and solar" owns="Generators whose carrier names solar, pv or wind." />;
}
