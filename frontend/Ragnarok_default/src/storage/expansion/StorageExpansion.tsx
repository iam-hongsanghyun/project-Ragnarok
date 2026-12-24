/** Expansion of storage units and stores. */
import React from 'react';
import { PartExpansion, type PartExpansionProps } from 'app/expansion/sections/PartExpansion';

export function StorageExpansion(props: PartExpansionProps) {
  return <PartExpansion {...props} part="storage" title="Expansion of storage" owns="Storage units (MW) and stores (MWh) of every carrier." />;
}
