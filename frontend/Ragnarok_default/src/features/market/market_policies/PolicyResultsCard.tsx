/** What was asked of each policy in a year, what it selected and spent, which limit stopped it, and the requests behind it. */
import React from 'react';
import type { RunCardProps } from '../market_clock/cards';
import { RunTable } from '../market_clock/RunTable';

export function PolicyResultsCard({ run, done }: RunCardProps) {
  return (
    <>
      <p className="msim-note">There are rows only where some policy of the set is automatic or chosen. Cost is in currency; MW and MWh are those of the projects selected in the year.</p>
      <RunTable run={run} done={done} table="policy_years" filters={['year', 'block']}
        columns={['year', 'block', 'applies', 'requests', 'requested_mw', 'selected', 'selected_mw', 'cost', 'counts', 'mwh', 'cost_limit', 'mw_limit', 'mwh_limit', 'limited_by']} />
      <h4>Requests</h4>
      <RunTable run={run} done={done} table="policy_requests" filters={['year', 'actor', 'project', 'outcome']}
        columns={['year', 'actor', 'project', 'rank', 'combination', 'mw', 'price', 'outcome', 'given_mw', 'why']} />
      <h4>What the companies could choose</h4>
      <RunTable run={run} done={done} table="policy_options" filters={['year', 'actor', 'project']}
        columns={['year', 'actor', 'project', 'combination', 'if_refused', 'available', 'needed_price', 'expected_price', 'equity_profit', 'loan_rate', 'debt_share', 'why']} />
    </>
  );
}
