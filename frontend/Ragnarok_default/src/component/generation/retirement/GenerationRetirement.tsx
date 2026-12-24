/** Retirement of generators (all but wind and solar), links and processes. */
import React from 'react';
import type { RetirementSectionProps } from 'app/retirement/sections/Retirement';
import { PartRetirement } from 'app/retirement/sections/PartRetirement';

export function GenerationRetirement(props: RetirementSectionProps) {
  return <PartRetirement {...props} part="generation" title="Retirement of power plants" owns="Every generator but wind and solar, links and processes." sheets={['generators', 'links', 'processes']} />;
}
