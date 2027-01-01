import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { MerchantSection } from './sections/Merchant';
import { BiddingSection } from './sections/Bidding';

export const menu: FunctionMenu = {
  id: 'analysis/bidding',
  folder: 'results/analysis/bidding',
  order: 40,
  label: 'Bidding',
  hint: 'One owner as a price-taker, or with market power',
  hintWithoutExperimental: 'One owner as a price-taker',
  icon: lineIcon(<path d="M11 4l5 5M12.5 5.5l-5 5M14.5 7.5l-5 5M8 10l2 2-5 5-2-2ZM11 16.5h5.5" />),
  items: [
    { id: 'merchant', label: 'Merchant (price-taker)', withNextRun: true, render: (p) => <MerchantSection {...p} /> },
    { id: 'bidding', label: 'Bid strategy (market power)', withNextRun: true, render: (p) => <BiddingSection {...p} /> },
  ],
};
