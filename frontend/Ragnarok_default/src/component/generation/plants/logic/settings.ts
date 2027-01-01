/** The settings this function has in a run: scenarios, the next run and the screen hold them (app/run_settings/logic/blocks.ts). */
import type { RampConfig } from 'app/types';
import type { RunBlock } from 'app/run_settings/logic/blocks';

export function defaultRampConfig(): RampConfig {
  return { enabled: false, rampLimitUp: null, rampLimitDown: null, appliesTo: 'all' };
}

export const runBlocks: readonly RunBlock[] = [
  { key: 'rampConfig', label: 'Ramp', defaults: defaultRampConfig },
];
