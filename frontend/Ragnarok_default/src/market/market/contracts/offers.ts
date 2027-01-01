/** What this function offers to the others (docs/screen-register.md). */
import type { MarketCard } from 'app/market_cards/cards';
import { ContractsCard } from './market_contracts/ContractsCard';
import { GridResultsCard, TariffResultsCard } from './market_tariffs/TariffResultsCard';
import { GridFinanceCard, TariffsCard } from './market_tariffs/TariffsCard';

export const marketCards: readonly MarketCard[] = [
  { id: 'contracts', order: 20, title: 'Contracts, PPAs and RPS', home: 'market/contracts', tabs: ['run'], place: 'inputs', Card: ContractsCard },
  { id: 'tariffs', order: 30, title: 'Tariffs that follow cost, and refunds', home: 'market/contracts', tabs: ['run'], place: 'inputs', Card: TariffsCard },
  { id: 'grid-finance', order: 50, title: 'Lines and grid finance', home: 'market/contracts', tabs: ['LT'], place: 'inputs', Card: GridFinanceCard },
  { id: 'tariff-results', order: 170, title: 'Tariffs and refunds by year', home: 'market/contracts', tabs: ['run'], place: 'run', stages: ['ST'], Card: TariffResultsCard },
  { id: 'grid-results', order: 190, title: 'Grid investments and cost by year', home: 'market/contracts', tabs: ['LT'], place: 'run', stages: ['LT', 'ST'], Card: GridResultsCard },
];
