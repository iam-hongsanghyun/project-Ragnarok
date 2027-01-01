/** The settings this function has in a run: scenarios, the next run and the screen hold them (app/run_settings/logic/blocks.ts). */
import type { PpaConfig } from 'app/types';
import type { RunBlock } from 'app/run_settings/logic/blocks';

export function defaultPpaConfig(): PpaConfig {
  return { enabled: false, owner: '', volumeType: 'generation', flatMW: null, strikePrice: null };
}

export const runBlocks: readonly RunBlock[] = [
  { key: 'ppaConfig', label: 'PPA', defaults: defaultPpaConfig },
];
