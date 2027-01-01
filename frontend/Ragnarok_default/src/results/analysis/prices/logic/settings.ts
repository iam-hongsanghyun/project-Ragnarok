/** The settings this function has in a run: scenarios, the next run and the screen hold them (app/run_settings/logic/blocks.ts). */
import type { LmpDecompositionConfig } from 'app/types';
import type { RunBlock } from 'app/run_settings/logic/blocks';

export function defaultLmpDecompositionConfig(): LmpDecompositionConfig {
  return { enabled: false, referenceMode: 'load-weighted', referenceBus: '' };
}

export const runBlocks: readonly RunBlock[] = [
  { key: 'lmpDecompositionConfig', label: 'LMP decomposition', defaults: defaultLmpDecompositionConfig },
];
