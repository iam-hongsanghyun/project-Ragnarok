/** What the actor market gives the Expansion screen of a part. Without the companies there is no limit to show. */
import { has, use } from 'app/register/register';
import type { PartExpansionProps, PartMarket } from './sections/PartExpansion';

const ofCompanies = use('companies.useMarketLimits');

// Whether it is there does not change while the app runs, so the hooks are always the same.
export const useMarketLimits = (market: PartExpansionProps['market']): PartMarket => (has('companies.useMarketLimits') ? ofCompanies(market) : { firstYear: null });
