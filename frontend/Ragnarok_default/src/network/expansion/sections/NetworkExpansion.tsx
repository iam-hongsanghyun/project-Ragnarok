/** Expansion of lines, transformers and links between electric buses. */
import React from 'react';
import { PartExpansion, type PartExpansionProps } from 'app/expansion/sections/PartExpansion';

export function NetworkExpansion(props: PartExpansionProps) {
  return <PartExpansion {...props} part="network" title="Expansion of the network" owns="Lines, transformers and links between two electric buses." />;
}
