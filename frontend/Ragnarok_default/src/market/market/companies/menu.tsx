import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { marketPage } from 'app/market_cards/MarketPage';

export const menu: FunctionMenu = {
  id: 'market/companies',
  folder: 'market/market/companies',
  order: 30,
  label: 'Companies',
  hint: 'What companies do in the actor market, their finance and statements',
  icon: lineIcon(<path d="M4 16V6h6v10M10 9h6v7M3 16h14M6 8.5h2M6 11h2M12.5 11.5h1.5" />),
  items: [
    marketPage('actorCompanies', 'Companies of the actor market', 'market/companies'),
  ],
};
