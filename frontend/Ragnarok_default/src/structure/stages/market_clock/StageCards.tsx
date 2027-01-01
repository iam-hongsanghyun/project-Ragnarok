/** The results of the two stages that decide ahead: LT (years) and MT (months). */
import React from 'react';
import type { RunCardProps } from 'app/market_cards/cards';
import { RunTable } from 'app/market_cards/RunTable';

const WHY = ['actor', 'subject', 'quantity', 'unit', 'reason'];

export function YearsCard({ run, done }: RunCardProps) {
  const table = { run, done };
  return (
    <>
      <h5 className="msim-sub">Built</h5>
      <RunTable {...table} table="decisions" only={{ kind: 'build' }} filters={['actor', 'subject']} columns={['step', ...WHY]} />
      <h5 className="msim-sub">Closed</h5>
      <p className="msim-note">Every plant that closed, with the rule and the fixed cost (currency per year) that ends.</p>
      <RunTable {...table} table="retirements" filters={['time', 'actor', 'rule', 'asset']}
        columns={['time', 'asset', 'actor', 'mw', 'rule', 'fixed_cost', 'fixed_cost_ends']} />
      <h5 className="msim-sub">Decisions to retire</h5>
      <RunTable {...table} table="decisions" only={{ kind: 'retire' }} filters={['actor', 'subject']} columns={['step', ...WHY]} />
      <h5 className="msim-sub">WACC and needed price of each project</h5>
      <p className="msim-note">Prices in currency/MWh. A blank expected price: nobody stated or worked out one for that year.</p>
      <RunTable {...table} table="project_finance" filters={['time', 'project', 'actor']}
        columns={['time', 'project', 'actor', 'start_year', 'mw', 'wacc_after_tax', 'wacc_before_tax', 'needed_price', 'expected_price', 'debt_share', 'loan_rate', 'dscr', 'note']} />
      <h5 className="msim-sub">Fleet after the decisions of each year</h5>
      <RunTable {...table} table="fleet" filters={['time', 'actor', 'status', 'asset']}
        columns={['time', 'actor', 'asset', 'mw', 'status', 'project', 'decided_year', 'online_year', 'retire_year']} />
      <h5 className="msim-sub">Loans, and what each moves in the year</h5>
      <RunTable {...table} table="loans" filters={['time', 'borrower', 'loan']}
        columns={['time', 'loan', 'borrower', 'lender', 'asset', 'rate', 'end_year', 'balance', 'drawn', 'interest', 'repaid']} />
    </>
  );
}

export function MonthsCard({ run, done }: RunCardProps) {
  return (
    <>
      <h5 className="msim-sub">Outages</h5>
      <RunTable run={run} done={done} table="decisions" only={{ kind: 'outage' }} filters={['actor', 'subject', 'time']} columns={['step', 'time', ...WHY]} />
      <h5 className="msim-sub">Use of the month</h5>
      <RunTable run={run} done={done} table="decisions" only={{ kind: 'monthly_demand' }} filters={['actor', 'subject', 'time']} columns={['step', 'time', 'place', ...WHY]} />
    </>
  );
}
