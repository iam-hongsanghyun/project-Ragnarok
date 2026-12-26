/** Expansion of lines, transformers and links between electric buses. */
import React from 'react';
import { PartExpansion, type PartExpansionProps } from 'app/expansion/sections/PartExpansion';
import { useMarketLimits } from 'market/market/companies/build_limits/useMarketLimits';

export function NetworkExpansion(props: PartExpansionProps) {
  return <PartExpansion {...props} firstYear={useMarketLimits(props.market).firstYear} part="network" title="Expansion of the network" owns="Lines, transformers and links between two electric buses." />;
}
