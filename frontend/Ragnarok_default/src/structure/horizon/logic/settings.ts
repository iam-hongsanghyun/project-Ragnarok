/** The settings this function has in a run: scenarios, the next run and the screen hold them (app/run_settings/logic/blocks.ts). */
import type { MgaConfig, StochasticConfig } from 'app/types';
import type { RunBlock } from 'app/run_settings/logic/blocks';

export function defaultStochasticConfig(): StochasticConfig {
  return { enabled: false, scenarios: [] };
}

export function defaultMgaConfig(): MgaConfig {
  return { enabled: false, slack: null, carriers: [] };
}

export const runBlocks: readonly RunBlock[] = [
  {
    key: 'stochasticConfig', label: 'Stochastic', defaults: defaultStochasticConfig,
    take: (c) => ({
      ...c,
      scenarios: (c.scenarios ?? []).map((s) => ({ ...s, overrides: (s.overrides ?? []).map((o) => ({ ...o })) })),
    }),
  },
  {
    key: 'mgaConfig', label: 'MGA', defaults: defaultMgaConfig,
    take: (c) => ({ ...c, carriers: [...(c.carriers ?? [])] }),
  },
];
