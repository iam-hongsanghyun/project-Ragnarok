/** The settings this function has in a run: scenarios, the next run and the screen hold them (app/run_settings/logic/blocks.ts). */
import type { ProcurementConfig } from 'app/types';
import type { RunBlock } from 'app/run_settings/logic/blocks';

export function defaultProcurementConfig(): ProcurementConfig {
  return { enabled: false };
}

export const runBlocks: readonly RunBlock[] = [
  {
    key: 'procurementConfig', label: 'Procurement', defaults: defaultProcurementConfig,
    take: (c) => ({ ...defaultProcurementConfig(), ...c }),
  },
];
