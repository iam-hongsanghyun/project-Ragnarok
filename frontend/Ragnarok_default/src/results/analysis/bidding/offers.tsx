/** What this function offers to the others (docs/screen-register.md). */
import React from 'react';
import { Missing, type ResultCard } from 'app/runs/resultCards';
import { BidStrategyCard } from './cards/BidStrategyCard';
import { MerchantCard } from './cards/MerchantCard';
import { OptimalBidCard } from './cards/OptimalBidCard';
import { StrategicBiddingCard } from './cards/StrategicBiddingCard';

export const resultCards: readonly ResultCard[] = [
  {
    kind: 'merchant',
    title: 'Merchant economics (price-taker)',
    places: { run: { order: 390, shows: (r) => !!r.merchant && r.merchant.assets.length > 0 } },
    render: (p) => (
      p.results.merchant
      ? <MerchantCard data={p.results.merchant} />
      : <Missing>This run did not include merchant (price-taker) analysis.</Missing>
    ),
  },
  {
    kind: 'bid-strategy',
    title: 'Bid strategy (markup vs price-taker)',
    places: { run: { order: 400, shows: (r) => !!r.bidStrategy } },
    render: (p) => (
      p.results.bidStrategy
      ? <BidStrategyCard data={p.results.bidStrategy} />
      : <Missing>This run did not include bid-strategy simulation.</Missing>
    ),
  },
  {
    kind: 'optimal-bid',
    title: 'Optimal bid (profit-maximising markup)',
    places: { run: { order: 410, shows: (r) => !!r.optimalBid && r.optimalBid.curve.length > 0 } },
    render: (p) => (
      p.results.optimalBid
      ? <OptimalBidCard data={p.results.optimalBid} />
      : <Missing>This run did not include optimal-bid search.</Missing>
    ),
  },
  {
    kind: 'strategic-bidding',
    title: 'Strategic bidding (market power best response)',
    places: { market: { order: 90, shows: (r) => !!r.strategicBidding } },
    render: (p) => (
      p.results.strategicBidding
      ? <StrategicBiddingCard data={p.results.strategicBidding} />
      : <Missing>No strategic-bidding analysis in this run.</Missing>
    ),
  },
];

export { runBlocks } from './logic/settings';
