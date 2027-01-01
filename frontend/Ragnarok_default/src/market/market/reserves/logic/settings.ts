/** The settings this function has in a run: scenarios, the next run and the screen hold them (app/run_settings/logic/blocks.ts). */
import type { ReserveConfig } from 'app/types';
import type { RunBlock } from 'app/run_settings/logic/blocks';

export function defaultReserveConfig(): ReserveConfig {
  return { enabled: false, requirementType: 'fraction', fraction: null, providers: 'all', reserveCost: 0 };
}

function cloneReserveConfig(config: ReserveConfig): ReserveConfig {
  return { ...cloneReserveRegions(config), ...(config.products?.length ? { products: config.products.map(cloneReserveRegions) } : {}) };
}

function cloneReserveRegions<T extends Pick<ReserveConfig, 'regions' | 'regionSharing'>>(product: T): T {
  return {
    ...product,
    ...(product.regions ? { regions: product.regions.map((r) => ({ ...r })) } : {}),
    ...(product.regionSharing ? { regionSharing: product.regionSharing.map((r) => ({ ...r })) } : {}),
  };
}

export const runBlocks: readonly RunBlock[] = [
  {
    key: 'reserveConfig', label: 'Reserve', defaults: defaultReserveConfig,
    take: cloneReserveConfig,
  },
];
