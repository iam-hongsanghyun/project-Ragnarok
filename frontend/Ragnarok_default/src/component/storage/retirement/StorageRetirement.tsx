/** Retirement of storage units. */
import React from 'react';
import type { RetirementSectionProps } from 'app/retirement/sections/Retirement';
import { PartRetirement } from 'app/retirement/sections/PartRetirement';

export function StorageRetirement(props: RetirementSectionProps) {
  return <PartRetirement {...props} part="storage" title="Retirement of storage" owns="Every row of the storage units sheet." sheets={['storage_units']} />;
}
