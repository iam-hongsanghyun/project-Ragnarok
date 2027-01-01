/** The settings this function has in a run: scenarios, the next run and the screen hold them (app/run_settings/logic/blocks.ts). */
import type { AuctionConfig, MarketSimConfig } from 'app/types';
import type { RunBlock } from 'app/run_settings/logic/blocks';

export function defaultAuctionConfig(): AuctionConfig {
  return defaultMarketSimConfig().auction as AuctionConfig;
}

export function defaultMarketSimConfig(): MarketSimConfig {
  return {
    enabled: false, pricing: 'uniform', voll: null, chargeQuantile: null, dischargeQuantile: null,
    clearingModel: 'singleSided', demandElasticFraction: null, demandWtp: null, demandBids: [],
    engine: 'stack', auction: {
      network: 'single', zoneColumn: 'zone', zoneLimits: 'lines', hours: 24, unitCommitment: false, ramps: false,
      storage: 'rule', blockLoss: 'mark', makeWhole: false, mipGap: 0.0001,
    },
  };
}

export const runBlocks: readonly RunBlock[] = [
  {
    key: 'marketSimConfig', label: 'Market', defaults: defaultMarketSimConfig,
    take: (c) => ({ ...defaultMarketSimConfig(), ...c, auction: { ...defaultAuctionConfig(), ...c.auction } }),
  },
];
