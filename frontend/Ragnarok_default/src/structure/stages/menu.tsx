import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';

export const menu: FunctionMenu = {
  id: 'structure/stages',
  folder: 'structure/stages',
  order: 20,
  label: 'Stages',
  hint: 'The chain of plans a rolling run follows, and the actor market',
  icon: lineIcon(<>
    <rect x="2.5" y="7" width="8.5" height="6" rx="3" />
    <rect x="9" y="7" width="8.5" height="6" rx="3" />
  </>),
  items: [
    { id: 'Chain', label: 'Chain', tab: 'Chain' },
    { id: 'MarketSim', label: 'Actor market', tab: 'MarketSim' },
  ],
};
