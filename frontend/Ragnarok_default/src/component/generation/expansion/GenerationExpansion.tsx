/** Expansion of generators but wind and solar, processes and links. */
import React from 'react';
import { PartExpansion, type PartExpansionProps } from 'app/expansion/sections/PartExpansion';
import { useMarketLimits } from 'market/market/companies/build_limits/useMarketLimits';

export function GenerationExpansion(props: PartExpansionProps) {
  return <PartExpansion {...props} {...useMarketLimits(props.market)} part="generation" title="Expansion of power plants" owns="Every generator but wind and solar, processes, and links that do not join two electric buses." />;
}
