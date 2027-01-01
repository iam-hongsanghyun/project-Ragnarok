/** What this function offers to the others (docs/screen-register.md). */
import React from 'react';
import { Missing, type ResultCard } from 'app/runs/resultCards';
import { AuctionBookCard } from './cards/AuctionBookCard';
import { AuctionCard } from './cards/AuctionCard';
import { MarketParticipantsCard } from './cards/MarketParticipantsCard';
import { MarketSimulationCard } from './cards/MarketSimulationCard';
import type { MarketCard } from 'app/market_cards/cards';
import { AdequacyRulesCard, DayRulesCard } from './market_rules/MarketRulesCard';

export const marketCards: readonly MarketCard[] = [
  { id: 'adequacy-rules', order: 80, title: 'Market rules of PASA', home: 'market/rules', tabs: ['PASA'], place: 'inputs', Card: AdequacyRulesCard },
  { id: 'day-rules', order: 100, title: 'Market rules', home: 'market/rules', tabs: ['ST', 'LT'], place: 'inputs', Card: DayRulesCard },
];

export const resultCards: readonly ResultCard[] = [
  {
    kind: 'market-simulation',
    title: 'Market simulation (prices & unit economics)',
    places: { market: { order: 40 } },
    render: (p) => (
      p.results.marketSimulation
      ? <MarketSimulationCard data={p.results.marketSimulation} />
      : <Missing>This run was not a market simulation.</Missing>
    ),
  },
  {
    kind: 'market-participants',
    title: 'Auction participants (per-owner profit)',
    places: { market: { order: 80, shows: (r) => (r.marketSimulation?.participants?.length ?? 0) > 0 } },
    render: (p) => (
      p.results.marketSimulation
      ? <MarketParticipantsCard data={p.results.marketSimulation} />
      : <Missing>This run was not a market simulation.</Missing>
    ),
  },
  {
    kind: 'auction-book',
    title: 'Auction book (bid stack & clearing)',
    places: { market: { order: 70 } },
    render: (p) => (
      p.results.marketSimulation
      ? <AuctionBookCard data={p.results.marketSimulation} />
      : <Missing>This run was not a market simulation.</Missing>
    ),
  },
  {
    kind: 'auction',
    title: 'Auction: zones, blocks, settlement',
    places: { market: { order: 50, shows: (r) => !!r.marketSimulation?.auction } },
    render: (p) => (
      p.results.marketSimulation
      ? <AuctionCard data={p.results.marketSimulation} />
      : <Missing>This run is not a market simulation (Market &amp; Policy, Market simulation).</Missing>
    ),
  },
];

export { runBlocks } from './logic/settings';
