/**
 * Company / ownership section (F1) — the owner dimension.
 *
 * Sets which model column tags an asset's owner/operator (e.g. `owner`,
 * `Company`). This single column drives both the per-company KPI breakdown in
 * Analytics (F1) and merchant price-taker analysis (B1). Lists the distinct
 * owners detected in the chosen column so the user can see the tagging worked.
 */
import React from 'react';
import { FinanceConfig } from 'app/types';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { defaultFinanceConfig } from 'run/scenarios/logic/scenarios';

/** What a field that is left empty stands for. */
const unset = defaultFinanceConfig();

export interface CompanySectionProps {
  ownerColumn: string;
  onOwnerColumnChange: (column: string) => void;
  merchantOwners: string[];
  financeConfig: FinanceConfig;
  onFinanceConfigChange: (config: FinanceConfig) => void;
}

export function CompanySection(props: CompanySectionProps) {
  const owners = props.merchantOwners;
  const fin = props.financeConfig;
  const setFin = (patch: Partial<FinanceConfig>) =>
    props.onFinanceConfigChange({ ...fin, ...patch });
  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>Company / ownership</h3>
        <p>
          Attribute assets to their owner / operator so Analytics can report
          per-company capacity, dispatch, revenue and emissions — instead of
          treating the whole system as one entity. Tag a column in the Model grid
          (generators / storage), then name that column here. The same column
          feeds merchant (price-taker) analysis.
        </p>
      </header>

      <div className="sg-setting-row">
        <label className="sg-setting-label" htmlFor="rs-owner-col">Owner column</label>
        <input
          id="rs-owner-col"
          type="text"
          className="sg-num-input"
          placeholder="owner"
          value={props.ownerColumn}
          onChange={(e) => props.onOwnerColumnChange(e.target.value)}
        />
        <p className="sg-setting-hint">
          Which grid column identifies the owner/operator. Defaults to <code>owner</code> (a
          column Ragnarok adds for you); point it at any column you have, e.g. <code>Company</code>.
        </p>
      </div>

      <div className="sg-setting-row">
        <label className="sg-setting-label">Detected companies</label>
        <div className="sg-setting-value">
          {owners.length > 0 ? `${owners.length}: ${owners.join(', ')}` : 'none yet'}
        </div>
        <p className="sg-setting-hint">
          {owners.length > 0
            ? `Distinct values found in “${props.ownerColumn || 'owner'}”. Per-company KPI (F1) and finance (F2) cards appear in Analytics after a run.`
            : `No values found in “${props.ownerColumn || 'owner'}” — fill that column on the generators / storage sheets in the Model grid.`}
        </p>
      </div>

      <div className="sg-setting-divider" />
      <header className="constraints-workspace-section-header">
        <h3 style={{ fontSize: '0.95rem' }}>Project finance (F2)</h3>
        <p>
          Per-company NPV, IRR and payback are computed from each owner's
          dispatch, revenue (system marginal price) and capex over the asset
          lifetime, discounted at the run's discount rate. Optionally add debt to
          also report DSCR (debt-service coverage). Leave gearing at 0 for an
          all-equity view. A field left empty keeps the value shown in grey; the
          cards name what was used.
        </p>
      </header>

      <div className="sg-setting-row">
        <label className="sg-setting-label" htmlFor="rs-fin-hours">Hours per year</label>
        <NumberDraftInput
          id="rs-fin-hours" step={1} className="sg-num-input" placeholder="8760" value={fin.hoursPerYear} onCommit={(hoursPerYear) => setFin({ hoursPerYear })}
        />
        <p className="sg-setting-hint">A window total is made yearly with these hours over the hours of the window: 8784 for a leap year, the hours of the window for a window that is the whole period.</p>
      </div>
      <div className="sg-setting-row">
        <label className="sg-setting-label" htmlFor="rs-fin-life">Lifetime where none is given (years)</label>
        <NumberDraftInput
          id="rs-fin-life" step={1} className="sg-num-input" placeholder="25" value={fin.defaultLifetimeYears} onCommit={(defaultLifetimeYears) => setFin({ defaultLifetimeYears })}
        />
      </div>
      <div className="sg-setting-row">
        <label className="sg-setting-label" htmlFor="rs-fin-tax">Tax rate (%)</label>
        <NumberDraftInput
          id="rs-fin-tax" step={1} className="sg-num-input" scale={100} placeholder="0" value={fin.taxRate} onCommit={(taxRate) => setFin({ taxRate })}
        />
        <p className="sg-setting-hint">On the yearly margin less straight-line depreciation. Interest is not deducted.</p>
      </div>
      <div className="sg-setting-row">
        <label className="sg-setting-label" htmlFor="rs-fin-dep">Depreciation (years)</label>
        <NumberDraftInput
          id="rs-fin-dep" step={1} className="sg-num-input" placeholder="the lifetime" value={fin.depreciationYears} onCommit={(depreciationYears) => setFin({ depreciationYears })}
        />
      </div>
      <div className="sg-setting-row">
        <label className="sg-setting-label" htmlFor="rs-fin-losses">A year with a loss</label>
        <select id="rs-fin-losses" className="sg-num-input" value={fin.taxLosses ?? 'carry'} onChange={(e) => setFin({ taxLosses: e.target.value as FinanceConfig['taxLosses'] })}>
          <option value="carry">Loss set against later years</option>
          <option value="refund">Tax comes back in that year</option>
          <option value="lost">Loss gives nothing back</option>
        </select>
      </div>
      <div className="sg-setting-row">
        <label className="sg-setting-label" htmlFor="rs-fin-growth">Margin growth (%/year)</label>
        <NumberDraftInput
          id="rs-fin-growth" step={0.5} className="sg-num-input" scale={100} placeholder="0" value={fin.marginGrowth} onCommit={(marginGrowth) => setFin({ marginGrowth })}
        />
        <p className="sg-setting-hint">Below 0 for degradation.</p>
      </div>
      <div className="sg-setting-row">
        <label className="sg-setting-label" htmlFor="rs-fin-salvage">Salvage value (% of the investment)</label>
        <NumberDraftInput
          id="rs-fin-salvage" step={1} className="sg-num-input" scale={100} placeholder="0" value={fin.salvageShare} onCommit={(salvageShare) => setFin({ salvageShare })}
        />
        <p className="sg-setting-hint">Comes back in the last year of the lifetime.</p>
      </div>
      <div className="sg-setting-row">
        <label className="sg-setting-label" htmlFor="rs-fin-build">Year of the investment</label>
        <select id="rs-fin-build" className="sg-num-input" value={fin.byBuildYear ? 'build' : 'zero'} onChange={(e) => setFin({ byBuildYear: e.target.value === 'build' })}>
          <option value="zero">All in year 0</option>
          <option value="build">Each asset in its build_year</option>
        </select>
      </div>

      <div className="sg-setting-row">
        <label className="sg-setting-label" htmlFor="rs-fin-price">Contract price column</label>
        <input id="rs-fin-price" type="text" className="sg-num-input" placeholder="none" value={fin.priceColumn ?? ''} onChange={(e) => setFin({ priceColumn: e.target.value })} />
        <p className="sg-setting-hint">Column of the generators sheet with a price per MWh. A generator with a number there earns it instead of the nodal price.</p>
      </div>

      <div className="sg-setting-row">
        <label className="sg-setting-label" htmlFor="rs-fin-income">Other income column</label>
        <input id="rs-fin-income" type="text" className="sg-num-input" placeholder="none" value={fin.incomeColumn ?? ''} onChange={(e) => setFin({ incomeColumn: e.target.value })} />
        <p className="sg-setting-hint">Column of the unit sheets with an income per year (tariff, subsidy, service).</p>
      </div>

      <div className="sg-setting-row">
        <label className="sg-setting-label" htmlFor="rs-fin-gearing">Debt gearing (%)</label>
        <NumberDraftInput
          id="rs-fin-gearing" min={0} step={5} className="sg-num-input" scale={100} value={fin.gearing}
          whenEmpty={unset.gearing} onCommit={(gearing) => setFin({ gearing })}
        />
        <p className="sg-setting-hint">Share of overnight capex financed by debt. 0 = all-equity (no DSCR). Above 100 % borrows more than the investment.</p>
      </div>

      {(fin.gearing ?? 0) > 0 && (
        <>
          <div className="sg-setting-row">
            <label className="sg-setting-label" htmlFor="rs-fin-interest">Interest rate (%)</label>
            <NumberDraftInput
              id="rs-fin-interest" min={0} step={0.25} className="sg-num-input" scale={100} value={fin.interestRate}
              whenEmpty={unset.interestRate} onCommit={(interestRate) => setFin({ interestRate })}
            />
          </div>
          <div className="sg-setting-row">
            <label className="sg-setting-label" htmlFor="rs-fin-tenor">Debt tenor (years)</label>
            <NumberDraftInput
              id="rs-fin-tenor" min={1} step={1} className="sg-num-input" integer value={fin.tenorYears} whenEmpty={unset.tenorYears}
              onCommit={(tenorYears) => setFin({ tenorYears })}
            />
          </div>
          <div className="sg-setting-row">
            <label className="sg-setting-label" htmlFor="rs-fin-repay">Repayment</label>
            <select id="rs-fin-repay" className="sg-num-input" value={fin.repayment ?? 'annuity'} onChange={(e) => setFin({ repayment: e.target.value as FinanceConfig['repayment'] })}>
              <option value="annuity">Equal payments (annuity)</option>
              <option value="equal">Equal repayments</option>
              <option value="bullet">All at the end (bullet)</option>
              <option value="sculpted">Same cover ratio every year (sculpted)</option>
            </select>
            <p className="sg-setting-hint">Where the years differ, DSCR is the lowest one of the loan.</p>
          </div>
          <div className="sg-setting-row">
            <label className="sg-setting-label" htmlFor="rs-fin-grace">Grace period (years, interest only)</label>
            <NumberDraftInput
              id="rs-fin-grace" step={1} className="sg-num-input" min={0} integer placeholder="0" value={fin.graceYears} onCommit={(graceYears) => setFin({ graceYears })}
            />
          </div>
          <div className="sg-setting-row">
            <label className="sg-setting-label" htmlFor="rs-fin-balloon">Due with the last payment (% of the loan)</label>
            <NumberDraftInput
              id="rs-fin-balloon" step={1} className="sg-num-input" scale={100} placeholder="0" value={fin.balloonShare} onCommit={(balloonShare) => setFin({ balloonShare })}
            />
          </div>
        </>
      )}
    </section>
  );
}
