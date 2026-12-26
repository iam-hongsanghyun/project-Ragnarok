import type { RetirementConfig } from 'app/types';

export function defaultRetirementConfig(): RetirementConfig {
  return { enabled: false, units: 'selected', rules: [], wholeUnits: false };
}
