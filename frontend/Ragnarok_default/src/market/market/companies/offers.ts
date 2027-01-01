/** What this function offers to the others (docs/screen-register.md). */
import type { MarketCard } from 'app/market_cards/cards';
import { LtRulesCard, MtRulesCard, StRulesCard } from './CompanyRulesCard';
import { StatementCard } from './market_ledger/StatementCard';
import { ProjectFinanceCard } from './project_finance/ProjectFinanceCard';

export { useMarketLimits } from './build_limits/useMarketLimits';
export { ComparePolicies } from './project_finance/ProjectFinanceCard';

export const marketCards: readonly MarketCard[] = [
  { id: 'lt-rules', order: 40, title: 'Company rules of LT', home: 'market/companies', tabs: ['LT'], place: 'inputs', asks: 'LT', Card: LtRulesCard },
  { id: 'project-finance', order: 60, title: 'Finance of projects', home: 'market/companies', tabs: ['LT'], place: 'inputs', Card: ProjectFinanceCard },
  { id: 'mt-rules', order: 90, title: 'Company rules of MT', home: 'market/companies', tabs: ['MT'], place: 'inputs', asks: 'MT', Card: MtRulesCard },
  { id: 'st-rules', order: 110, title: 'Company rules of ST', home: 'market/companies', tabs: ['ST'], place: 'inputs', asks: 'ST', Card: StRulesCard },
  { id: 'statement', order: 250, title: 'Statements', home: 'market/companies', tabs: ['run'], place: 'run', stages: ['LT', 'ST'], Card: StatementCard },
];
