/** What was asked of each policy in a year, what it selected and spent, which limit stopped it, and the requests behind it. */
import React from 'react';
import type { RunCardProps } from 'market/structure/stages/market_clock/cards';
import { RunTable } from 'market/structure/stages/market_clock/RunTable';

export function PolicyResultsCard({ run, done }: RunCardProps) {
  return (
    <>
      <p className="msim-note">There are rows only where some policy of the set is automatic or chosen, or a company decides by a rule for apply. Cost is in currency; MW and MWh are those of the projects selected in the year. Paid is what those selected by a bid get, on average by MW, or for each one; blank: the value stated in the policy. A PPA among the choices is the one a project could sign alone; the one it signed is among the requests.</p>
      <RunTable run={run} done={done} table="policy_years" filters={['year', 'block']}
        columns={['year', 'block', 'applies', 'requests', 'requested_mw', 'selected', 'selected_mw', 'cost', 'counts', 'mwh', 'paid', 'paid_unit', 'cost_limit', 'mw_limit', 'mwh_limit', 'limited_by']} />
      <h4>Requests</h4>
      <RunTable run={run} done={done} table="policy_requests" filters={['year', 'actor', 'project', 'outcome']}
        columns={['year', 'actor', 'project', 'rank', 'combination', 'mw', 'price', 'outcome', 'given_mw', 'paid', 'paid_unit', 'buyer', 'contract_price', 'contract_mw', 'contract_mwh', 'why']} />
      <h4>What the companies could choose</h4>
      <RunTable run={run} done={done} table="policy_options" filters={['year', 'actor', 'project']}
        columns={['year', 'actor', 'project', 'combination', 'if_refused', 'available', 'buildable_mw', 'needed_price', 'expected_price', 'equity_profit', 'equity_profit_at_decision', 'invested', 'equity_invested',
          'loan_rate', 'debt_share', 'needs_bid', 'break_even_bid', 'bid_unit', 'highest_bid', 'bid_why', 'pays', 'break_even_profit', 'profit_per_bid_unit', 'bid_profit_linear',
          'buyer', 'lowest_price', 'highest_price', 'contract_price', 'contract_mw', 'contract_mwh', 'certificate_price', 'why']} />
      <h4>What a project earns when it is paid a bid</h4>
      <p className="msim-note">From the break-even bid upwards, on straight lines between the rows. Only where a policy pays the own bid or the last one.</p>
      <RunTable run={run} done={done} table="policy_bid_points" filters={['year', 'actor', 'project', 'combination']}
        columns={['year', 'actor', 'project', 'combination', 'bid', 'equity_profit_at_decision', 'invested', 'equity_invested']} />
    </>
  );
}
