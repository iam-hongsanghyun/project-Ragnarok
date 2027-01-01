/** The settings this function has in a run: scenarios, the next run and the screen hold them (app/run_settings/logic/blocks.ts). */
import type { AssetSwapConfig, EssConfig, FinanceConfig } from 'app/types';
import type { RunBlock } from 'app/run_settings/logic/blocks';

export function defaultAssetSwapConfig(): AssetSwapConfig {
  return { enabled: false, removeFilters: [], addCarrier: '', addCapitalCost: null, addMarginalCost: null, replaceRatio: 1, sizeReplacement: false, addStorageMW: 0, addStorageHours: null, addStorageCapexPerMW: null };
}

export function defaultEssConfig(): EssConfig {
  return { enabled: false, bus: '', maxHours: null, capitalCostPerMW: null, minSizeMW: null, maxSizeMW: null, steps: 6, roundTripEfficiency: 1 };
}

export function defaultFinanceConfig(): FinanceConfig {
  return { gearing: 0, interestRate: null, tenorYears: null };
}

export const runBlocks: readonly RunBlock[] = [
  {
    key: 'assetSwapConfig', label: 'Asset swap', defaults: defaultAssetSwapConfig,
    take: (c) => ({ ...c, removeFilters: (c.removeFilters ?? []).map((f) => ({ ...f, values: [...(f.values ?? [])] })) }),
  },
  { key: 'essConfig', label: 'Storage', defaults: defaultEssConfig },
  { key: 'financeConfig', label: 'Finance', defaults: defaultFinanceConfig },
];
