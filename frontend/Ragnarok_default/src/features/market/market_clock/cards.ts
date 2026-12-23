/**
 * The cards of the market screen. A part of the market adds its card here with one line; the screen draws them in this order.
 *
 * `inputs`: shown with the settings, before any run; it gets the stored runs, how often to ask about work, the project's sheets and a way to edit one. `run`: shown for the run that is open, and gets its name and what it has done
 * (`done` changes while the run works, so a card that reads results reads them again).
 */
import type React from 'react';
import { WayComparisonCard } from '../market_baseline/WayComparisonCard';
import { CompanyRulesCard } from '../market_rules/CompanyRulesCard';
import { MarketRulesCard } from '../market_rules/MarketRulesCard';
import type { OnEdit, Sheets } from '../market_rules/ruleEdits';
import { RunDispatchCard, TryDayCard } from '../market_dispatch/DispatchCards';
import { OffersGameCard } from '../market_game/OffersGameCard';
import { StatementCard } from '../market_ledger/StatementCard';
import { ProjectFinanceCard } from '../project_finance/ProjectFinanceCard';
import { AdequacyCard } from '../market_pasa/AdequacyCard';
import { ContractsCard } from '../market_contracts/ContractsCard';
import { TariffResultsCard } from '../market_tariffs/TariffResultsCard';
import { TariffsCard } from '../market_tariffs/TariffsCard';
import { PoliciesCard } from '../market_policies/PoliciesCard';
import { DecisionsCard } from './DecisionsCard';
import { PricesCard } from './PricesCard';
import type { MarketRun, MarketRunDetail, MarketSettings } from './api';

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
  | { id: string; title: string; place: 'run'; Card: React.ComponentType<RunCardProps> };

export const MARKET_CARDS: readonly MarketCard[] = [
  { id: 'market-rules', title: 'Market rules', place: 'inputs', Card: MarketRulesCard },
  { id: 'company-rules', title: 'Company rules', place: 'inputs', Card: CompanyRulesCard },
  { id: 'policies', title: 'Policies', place: 'inputs', Card: PoliciesCard },
  { id: 'contracts', title: 'Contracts, PPAs and RPS', place: 'inputs', Card: ContractsCard },
  { id: 'tariffs', title: 'Grid finance, tariffs and refunds', place: 'inputs', Card: TariffsCard },
  { id: 'project-finance', title: 'Finance of projects', place: 'inputs', Card: ProjectFinanceCard },
  { id: 'try-day', title: 'Try one day', place: 'inputs', Card: TryDayCard },
  { id: 'offers-game', title: 'Offers of a day as a game', place: 'inputs', Card: OffersGameCard },
  { id: 'three-ways', title: 'Three ways side by side', place: 'inputs', Card: WayComparisonCard },
  { id: 'prices', title: 'Prices', place: 'run', Card: PricesCard },
  { id: 'dispatch', title: 'Dispatch of a day', place: 'run', Card: RunDispatchCard },
  { id: 'adequacy', title: 'Adequacy (PASA)', place: 'run', Card: AdequacyCard },
  { id: 'decisions', title: 'Decisions and reasons', place: 'run', Card: DecisionsCard },
  { id: 'statement', title: 'Statements', place: 'run', Card: StatementCard },
  { id: 'tariff-results', title: 'Grid cost, tariffs and refunds by year', place: 'run', Card: TariffResultsCard },
];
