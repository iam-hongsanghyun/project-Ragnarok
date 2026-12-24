/** Retirement of wind and solar generators. */
import React from 'react';
import type { RetirementSectionProps } from 'app/retirement/sections/Retirement';
import { PartRetirement } from 'app/retirement/sections/PartRetirement';

export function RenewablesRetirement(props: RetirementSectionProps) {
  return <PartRetirement {...props} part="renewables" title="Retirement of wind and solar" owns="Generators with a wind or solar carrier." sheets={['generators']} />;
}
