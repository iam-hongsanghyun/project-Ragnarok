/** What this function offers to the others (docs/screen-register.md). */
import type { MarketCard } from 'app/market_cards/cards';
import { PoliciesCard } from './market_policies/PoliciesCard';
import { PolicyResultsCard } from './market_policies/PolicyResultsCard';

export const marketCards: readonly MarketCard[] = [
  { id: 'policies', order: 10, title: 'Policies', home: 'policy/support', tabs: ['run'], place: 'inputs', Card: PoliciesCard },
  { id: 'policy-results', order: 160, title: 'Policies by year', home: 'policy/support', tabs: ['run'], place: 'run', stages: ['LT'], Card: PolicyResultsCard },
];
