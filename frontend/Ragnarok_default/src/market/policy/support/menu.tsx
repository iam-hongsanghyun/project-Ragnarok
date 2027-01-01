import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { MarketSimView } from 'structure/stages/market_clock/MarketSimView';

export const menu: FunctionMenu = {
  id: 'policy/support',
  folder: 'market/policy/support',
  order: 30,
  label: 'Support',
  hint: 'Policy sets of the actor market: support, certificates and other instruments',
  icon: lineIcon(<path d="M10 16s-6-3.6-6-8a3.2 3.2 0 0 1 6-1.6A3.2 3.2 0 0 1 16 8c0 4.4-6 8-6 8Z" />),
  items: [
    { id: 'actorPolicies', label: 'Policies of the actor market', plain: true, render: (p) => <MarketSimView {...p.market} home="policy/support" /> },
  ],
};
