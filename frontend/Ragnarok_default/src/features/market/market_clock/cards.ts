/**
 * The cards of the market screen. A part of the market adds its card here with one line; the screen draws them in this order.
 *
 * `inputs`: shown with the settings, before any run; it gets the stored runs, how often to ask about work, the project's sheets and a way to edit one. `run`: shown for the run that is open, and gets its name and what it has done
 * (`done` changes while the run works, so a card that reads results reads them again). `stages`: the stages that give what the card shows;
 * it is there only for a run in which one of them ran, under the first of them.
 */
import type React from 'react';
import { WayComparisonCard } from '../market_baseline/WayComparisonCard';
import { CompanyRulesCard } from '../market_rules/CompanyRulesCard';
import { MarketRulesCard } from '../market_rules/MarketRulesCard';
import type { OnEdit, Sheets } from '../market_rules/ruleEdits';
import { RunDispatchCard, TryDayCard } from '../market_dispatch/DispatchCards';
import { OffersGameCard } from '../market_game/OffersGameCard';
import { StatementCard } from '../market_ledger/StatementCard';
import { PriceOutlookCard } from '../market_price_outlook/PriceOutlookCard';
import { ProjectFinanceCard } from '../project_finance/ProjectFinanceCard';
import { AdequacyCard } from '../market_pasa/AdequacyCard';
import { PoliciesCard } from '../market_policies/PoliciesCard';
import { DecisionsCard } from './DecisionsCard';
import { PricesCard } from './PricesCard';
import type { MarketRun, MarketRunDetail, MarketSettings, Stage } from './api';
import { MonthsCard, YearsCard } from './StageCards';

export interface InputCardProps {
  runs: readonly MarketRun[];
  pollSeconds: number;
  model: Sheets;
  onEdit: OnEdit;
  settings: MarketSettings;
  onSettings: (settings: MarketSettings) => void;
  /** Done when every edit has reached the session, which the server reads. */
  saved: () => Promise<unknown>;
}
export interface RunCardProps { run: string; done: number; detail: MarketRunDetail }

export type MarketCard =
  | { id: string; title: string; place: 'inputs'; Card: React.ComponentType<InputCardProps> }
  | { id: string; title: string; place: 'run'; stages: readonly Stage[]; Card: React.ComponentType<RunCardProps> };

export const MARKET_CARDS: readonly MarketCard[] = [
  { id: 'market-rules', title: 'Market rules', place: 'inputs', Card: MarketRulesCard },
  { id: 'company-rules', title: 'Company rules', place: 'inputs', Card: CompanyRulesCard },
  { id: 'policies', title: 'Policies', place: 'inputs', Card: PoliciesCard },
  { id: 'project-finance', title: 'Finance of projects', place: 'inputs', Card: ProjectFinanceCard },
  { id: 'price-outlook', title: 'Expected price without a daily market', place: 'inputs', Card: PriceOutlookCard },
  { id: 'try-day', title: 'Try one day', place: 'inputs', Card: TryDayCard },
  { id: 'offers-game', title: 'Offers of a day as a game', place: 'inputs', Card: OffersGameCard },
  { id: 'three-ways', title: 'Three ways side by side', place: 'inputs', Card: WayComparisonCard },
  { id: 'years', title: 'Plants, finance and loans', place: 'run', stages: ['LT'], Card: YearsCard },
  { id: 'adequacy', title: 'Adequacy (PASA)', place: 'run', stages: ['PASA'], Card: AdequacyCard },
  { id: 'months', title: 'Outages and use of the months', place: 'run', stages: ['MT'], Card: MonthsCard },
  { id: 'prices', title: 'Prices', place: 'run', stages: ['ST'], Card: PricesCard },
  { id: 'dispatch', title: 'Dispatch of a day', place: 'run', stages: ['ST'], Card: RunDispatchCard },
  { id: 'decisions', title: 'Decisions and reasons', place: 'run', stages: ['LT', 'MT', 'ST'], Card: DecisionsCard },
  { id: 'statement', title: 'Statements', place: 'run', stages: ['LT', 'ST'], Card: StatementCard },
];
