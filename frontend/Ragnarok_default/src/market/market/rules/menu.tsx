import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { MarketSimulationSection } from './sections/MarketSimulation';
import { MarketSimView } from 'structure/stages/market_clock/MarketSimView';

export const menu: FunctionMenu = {
  id: 'market/rules',
  folder: 'market/market/rules',
  order: 20,
  label: 'Rules',
  hint: 'How the market is cleared and settled',
  icon: lineIcon(<path d="M10 4v12M5 16h10M4 7l6-2 6 2M4 7l-1.5 4h3ZM16 7l-1.5 4h3Z" />),
  items: [
    { id: 'marketsim', label: 'Market simulation', render: (p) => <MarketSimulationSection {...p} /> },
    { id: 'actorRules', label: 'Rules of the actor market', plain: true, render: (p) => <MarketSimView {...p.market} home="market/rules" /> },
  ],
};
