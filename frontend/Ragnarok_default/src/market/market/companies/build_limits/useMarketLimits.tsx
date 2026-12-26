/** What the actor market gives the Expansion screen of a part: the first year of its run settings, and the limits on new capacity with their edits. */
import React from 'react';
import type { PartExpansionProps, PartMarket } from 'app/expansion/sections/PartExpansion';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { saving } from 'app/utils/saving';
import { MARKET_SETTINGS_KEY, type MarketSettings } from 'market/structure/stages/market_clock/api';
import type { OnEdit } from 'market/market/rules/market_rules/ruleEdits';
import 'market/structure/stages/market_clock/market-sim.css';
import { CapacityLimitsCard } from './CapacityLimitsCard';

const saved = () => saving.current;

export function useMarketLimits(market: PartExpansionProps['market']): Required<PartMarket> {
  const [settings] = usePersistedState<MarketSettings>(MARKET_SETTINGS_KEY, {});
  const edit: OnEdit = (sheet, ops) => { const sent = market.onEdit(sheet, ops); saving.current = Promise.all([saving.current, sent]); return sent; };
  return {
    firstYear: settings.fromYear ?? null,
    limits: (only) => <CapacityLimitsCard model={market.model} onEdit={edit} settings={settings} saved={saved} only={only} />,
  };
}
