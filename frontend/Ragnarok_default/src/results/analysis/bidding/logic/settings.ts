/** The settings this function has in a run: scenarios, the next run and the screen hold them (app/run_settings/logic/blocks.ts). */
import type { BidStrategyConfig, MerchantConfig } from 'app/types';
import type { RunBlock } from 'app/run_settings/logic/blocks';

export function defaultMerchantConfig(): MerchantConfig {
  return { enabled: false, owner: '', priceSource: '', flatPrice: null };
}

export function defaultBidStrategyConfig(): BidStrategyConfig {
  return { enabled: false, mode: 'fixed', owner: '', markupType: 'percent', markup: null, maxMarkup: null, steps: 8 };
}

export const runBlocks: readonly RunBlock[] = [
  {
    key: 'merchantConfig', label: 'Merchant', defaults: defaultMerchantConfig,
    take: (c) => ({ ...c, priceSeries: c.priceSeries ? [...c.priceSeries] : undefined }),
  },
  { key: 'bidStrategyConfig', label: 'Bidding', defaults: defaultBidStrategyConfig },
];
