import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { marketPage } from 'app/market_cards/MarketPage';

export const menu: FunctionMenu = {
  id: 'market/contracts',
  folder: 'market/market/contracts',
  order: 60,
  label: 'Contracts',
  hint: 'PPAs, tariffs and grid finance of the actor market',
  icon: lineIcon(<path d="M5.5 3h9v14h-9ZM8 7h4M8 10h4M8 13.5c1-1.5 2 1.5 4 0" />),
  items: [
    marketPage('actorContracts', 'Contracts of the actor market', 'market/contracts'),
  ],
};
