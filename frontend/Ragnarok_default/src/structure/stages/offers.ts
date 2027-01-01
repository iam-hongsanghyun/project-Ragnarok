/** What this function offers to the others (docs/screen-register.md). */
import type { MarketCard } from 'app/market_cards/cards';
import { SideBySideCard } from './market_baseline/SideBySideCard';
import { WayComparisonCard } from './market_baseline/WayComparisonCard';
import { DecisionsCard } from './market_clock/DecisionsCard';
import { PricesCard } from './market_clock/PricesCard';
import { MonthsCard, YearsCard } from './market_clock/StageCards';
import { RunDispatchCard, TryDayCard } from './market_dispatch/DispatchCards';
import { OffersGameCard } from './market_game/OffersGameCard';
import { AdequacyCard } from './market_pasa/AdequacyCard';
import { PriceOutlookCard } from './market_price_outlook/PriceOutlookCard';

export { MarketSimView } from './market_clock/MarketSimView';
export { listRuns, startStoredRun, stopRun } from './market_clock/api';

export const marketCards: readonly MarketCard[] = [
  { id: 'price-outlook', order: 70, title: 'Expected price without a daily market', tabs: ['LT'], place: 'inputs', Card: PriceOutlookCard },
  { id: 'try-day', order: 120, title: 'Try one day', tabs: ['ST'], place: 'inputs', Card: TryDayCard },
  { id: 'offers-game', order: 130, title: 'Offers of a day as a game', tabs: ['ST'], place: 'inputs', asks: 'ST', Card: OffersGameCard },
  { id: 'side-by-side', order: 140, title: 'Runs side by side', tabs: ['run'], place: 'inputs', Card: SideBySideCard },
  { id: 'three-ways', order: 150, title: 'Three ways side by side', tabs: ['run'], place: 'inputs', Card: WayComparisonCard },
  { id: 'years', order: 180, title: 'Plants, finance and loans', tabs: ['LT'], place: 'run', stages: ['LT'], Card: YearsCard },
  { id: 'adequacy', order: 200, title: 'Adequacy (PASA)', tabs: ['PASA'], place: 'run', stages: ['PASA'], Card: AdequacyCard },
  { id: 'months', order: 210, title: 'Outages and use of the months', tabs: ['MT'], place: 'run', stages: ['MT'], Card: MonthsCard },
  { id: 'prices', order: 220, title: 'Prices', tabs: ['ST'], place: 'run', stages: ['ST'], Card: PricesCard },
  { id: 'dispatch', order: 230, title: 'Dispatch of a day', tabs: ['ST'], place: 'run', stages: ['ST'], Card: RunDispatchCard },
  { id: 'decisions', order: 240, title: 'Decisions and reasons', tabs: ['run'], place: 'run', stages: ['LT', 'MT', 'ST'], Card: DecisionsCard },
];
