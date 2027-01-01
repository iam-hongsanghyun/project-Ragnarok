/** The cards of one function on the page of the actor market, as an item of its menu. */
import React from 'react';
import { use } from 'app/register/register';
import type { FunctionId, SectionItem } from 'app/shell/tabs/types';

const MarketSimView = use('stages.MarketSimView');

export const marketPage = (id: string, label: string, home: FunctionId): SectionItem => ({
  id, label, plain: true, needs: ['stages.MarketSimView'], render: (p) => <MarketSimView {...p.market} home={home} />,
});
