/**
 * The tabs of the market screen and the cards on them. A part of the market adds its card to `MARKET_CARDS` with one line; the screen draws a tab's cards
 * in this order. This list is the only place to register one: a card about policies has `tabs: ['run']`.
 *
 * `tabs`: where the card belongs. It is drawn on the first of them that is there: a stage that is off has no tab. An `inputs` card with none of its tabs
 * there is not drawn, and its values stay in the project. A `run` card is drawn on the first screen then, so the results of a stored run are always there.
 *
 * `inputs`: what the user states or tries before a run; it gets the stored runs, how often to ask about work, the project's sheets and a way to edit one.
 * `run`: a result of the run that is open; it gets its name and what it has done (`done` changes while the run works, so a card that reads results reads
 * them again). `asks`: a card about what companies do in that stage; it is there only while the stage is simulated. `stages`: the stages that give what a `run` card shows; it is there only for a run in which one of them ran.
 */
import type React from 'react';
import { SideBySideCard } from '../market_baseline/SideBySideCard';
import { WayComparisonCard } from '../market_baseline/WayComparisonCard';
import type { ExpansionFunction } from 'app/expansion/places';
import { AdequacyRulesCard, DayRulesCard } from 'market/market/rules/market_rules/MarketRulesCard';
import { LtRulesCard, MtRulesCard, StRulesCard } from 'market/market/companies/CompanyRulesCard';
import type { OnEdit, Sheets } from 'market/market/rules/market_rules/ruleEdits';
import { RunDispatchCard, TryDayCard } from '../market_dispatch/DispatchCards';
import { OffersGameCard } from '../market_game/OffersGameCard';
import { StatementCard } from 'market/market/companies/market_ledger/StatementCard';
import { PriceOutlookCard } from '../market_price_outlook/PriceOutlookCard';
import { ProjectFinanceCard } from 'market/market/companies/project_finance/ProjectFinanceCard';
import { AdequacyCard } from '../market_pasa/AdequacyCard';
import { ContractsCard } from 'market/market/contracts/market_contracts/ContractsCard';
import { GridResultsCard, TariffResultsCard } from 'market/market/contracts/market_tariffs/TariffResultsCard';
import { GridFinanceCard, TariffsCard } from 'market/market/contracts/market_tariffs/TariffsCard';
import { PoliciesCard } from 'market/policy/support/market_policies/PoliciesCard';
import { PolicyResultsCard } from 'market/policy/support/market_policies/PolicyResultsCard';
import { DecisionsCard } from './DecisionsCard';
import { PricesCard } from './PricesCard';
import { STAGES, wayOf, type MarketRun, type MarketRunDetail, type MarketSettings, type Stage } from './api';
import { MonthsCard, YearsCard } from './StageCards';

/** The functions outside the stages that show a card: the one whose folder the card is in. */
export const HOME_LABEL = {
  'market/rules': 'Market → Market → Rules', 'market/companies': 'Market → Market → Companies', 'market/contracts': 'Market → Market → Contracts', 'policy/support': 'Market → Policy → Support',
} as const;
export type MarketHome = keyof typeof HOME_LABEL;

/** `run`: the first screen. */
export type MarketTab = 'run' | Stage;
export const TAB_LABEL: Record<MarketTab, string> = { run: 'Set up and runs', LT: 'LT (years)', PASA: 'PASA (adequacy)', MT: 'MT (months)', ST: 'ST (days)' };
/** The tabs that are there: each stage that is not off has one. */
export const tabsOf = (settings: MarketSettings): MarketTab[] => ['run', ...STAGES.filter((s) => wayOf(settings.stages, s) !== 'off')];

export interface InputCardProps {
  runs: readonly MarketRun[];
  /** The runs to be compared side by side. */
  compared: readonly string[];
  onCompared: (runs: string[]) => void;
  pollSeconds: number;
  model: Sheets;
  onEdit: OnEdit;
  settings: MarketSettings;
  onSettings: (settings: MarketSettings) => void;
  /** Done when every edit has reached the session, which the server reads. */
  saved: () => Promise<unknown>;
}
export interface RunCardProps { run: string; done: number; detail: MarketRunDetail }

interface Placed { id: string; title: string; tabs: readonly MarketTab[]; home?: MarketHome }
export type InputCard = Placed & { place: 'inputs'; asks?: Stage; Card: React.ComponentType<InputCardProps> };
export type ResultCard = Placed & { place: 'run'; stages: readonly Stage[]; Card: React.ComponentType<RunCardProps> };
export type MarketCard = InputCard | ResultCard;

export const MARKET_CARDS: readonly MarketCard[] = [
  { id: 'policies', title: 'Policies', home: 'policy/support', tabs: ['run'], place: 'inputs', Card: PoliciesCard },
  { id: 'contracts', title: 'Contracts, PPAs and RPS', home: 'market/contracts', tabs: ['run'], place: 'inputs', Card: ContractsCard },
  { id: 'tariffs', title: 'Tariffs that follow cost, and refunds', home: 'market/contracts', tabs: ['run'], place: 'inputs', Card: TariffsCard },
  { id: 'lt-rules', title: 'Company rules of LT', home: 'market/companies', tabs: ['LT'], place: 'inputs', asks: 'LT', Card: LtRulesCard },
  { id: 'grid-finance', title: 'Lines and grid finance', home: 'market/contracts', tabs: ['LT'], place: 'inputs', Card: GridFinanceCard },
  { id: 'project-finance', title: 'Finance of projects', home: 'market/companies', tabs: ['LT'], place: 'inputs', Card: ProjectFinanceCard },
  { id: 'price-outlook', title: 'Expected price without a daily market', tabs: ['LT'], place: 'inputs', Card: PriceOutlookCard },
  { id: 'adequacy-rules', title: 'Market rules of PASA', home: 'market/rules', tabs: ['PASA'], place: 'inputs', Card: AdequacyRulesCard },
  { id: 'mt-rules', title: 'Company rules of MT', home: 'market/companies', tabs: ['MT'], place: 'inputs', asks: 'MT', Card: MtRulesCard },
  // Without ST the expected price of LT is made by the same rules of the market.
  { id: 'day-rules', title: 'Market rules', home: 'market/rules', tabs: ['ST', 'LT'], place: 'inputs', Card: DayRulesCard },
  { id: 'st-rules', title: 'Company rules of ST', home: 'market/companies', tabs: ['ST'], place: 'inputs', asks: 'ST', Card: StRulesCard },
  { id: 'try-day', title: 'Try one day', tabs: ['ST'], place: 'inputs', Card: TryDayCard },
  { id: 'offers-game', title: 'Offers of a day as a game', tabs: ['ST'], place: 'inputs', asks: 'ST', Card: OffersGameCard },
  { id: 'side-by-side', title: 'Runs side by side', tabs: ['run'], place: 'inputs', Card: SideBySideCard },
  { id: 'three-ways', title: 'Three ways side by side', tabs: ['run'], place: 'inputs', Card: WayComparisonCard },
  { id: 'policy-results', title: 'Policies by year', home: 'policy/support', tabs: ['run'], place: 'run', stages: ['LT'], Card: PolicyResultsCard },
  { id: 'tariff-results', title: 'Tariffs and refunds by year', home: 'market/contracts', tabs: ['run'], place: 'run', stages: ['ST'], Card: TariffResultsCard },
  { id: 'years', title: 'Plants, finance and loans', tabs: ['LT'], place: 'run', stages: ['LT'], Card: YearsCard },
  { id: 'grid-results', title: 'Grid investments and cost by year', home: 'market/contracts', tabs: ['LT'], place: 'run', stages: ['LT', 'ST'], Card: GridResultsCard },
  { id: 'adequacy', title: 'Adequacy (PASA)', tabs: ['PASA'], place: 'run', stages: ['PASA'], Card: AdequacyCard },
  { id: 'months', title: 'Outages and use of the months', tabs: ['MT'], place: 'run', stages: ['MT'], Card: MonthsCard },
  { id: 'prices', title: 'Prices', tabs: ['ST'], place: 'run', stages: ['ST'], Card: PricesCard },
  { id: 'dispatch', title: 'Dispatch of a day', tabs: ['ST'], place: 'run', stages: ['ST'], Card: RunDispatchCard },
  { id: 'decisions', title: 'Decisions and reasons', tabs: ['run'], place: 'run', stages: ['LT', 'MT', 'ST'], Card: DecisionsCard },
  { id: 'statement', title: 'Statements', home: 'market/companies', tabs: ['run'], place: 'run', stages: ['LT', 'ST'], Card: StatementCard },
];

/** What a tab is about that is no card here but a table on the screens of other parts. */
export const TABLES_ELSEWHERE: readonly { title: string; tabs: readonly MarketTab[]; functions: readonly ExpansionFunction[] }[] = [
  { title: 'Limits on new capacity', tabs: ['LT'], functions: ['generation/expansion', 'renewables/expansion', 'storage/expansion'] },
];

/** The cards a tab is about when `there` are the tabs of the screen, those with a home elsewhere too. */
export function cardsOf(tab: MarketTab, there: readonly MarketTab[]): MarketCard[] {
  return MARKET_CARDS.filter((c) => (c.tabs.find((t) => there.includes(t)) ?? (c.place === 'run' ? 'run' : null)) === tab);
}
/** Whether what an `inputs` card states is used: one of its stages is there and, for what companies do, simulated. */
export const isUsed = (card: InputCard, settings: MarketSettings): boolean => (
  card.tabs.some((t) => tabsOf(settings).includes(t)) && (!card.asks || wayOf(settings.stages, card.asks) === 'simulate')
);
