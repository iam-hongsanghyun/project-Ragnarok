/** Expansion of storage units and stores. */
import React from 'react';
import { PartExpansion, type PartExpansionProps } from 'app/expansion/sections/PartExpansion';
import { useMarketLimits } from 'market/market/companies/build_limits/useMarketLimits';

export function StorageExpansion(props: PartExpansionProps) {
  return <PartExpansion {...props} {...useMarketLimits(props.market)} part="storage" title="Expansion of storage" owns="Storage units (MW) and stores (MWh) of every carrier." />;
}
