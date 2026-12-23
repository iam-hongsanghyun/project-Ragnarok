/**
 * Candidate projects of the market simulation: needed price and WACC under each policy, and the path from an instrument
 * to them. The server works everything out; the year and the actor are saved in the project.
 */
import React from 'react';
import { usePersistedState } from 'shared/hooks/usePersistedState';
import { comparePolicies, type PolicyComparison, type PolicyResult, type PolicyStep, type ProjectResult } from './api';

const ITEM: Record<string, string> = {
  net_investment: 'Net investment', variable_cost: 'Variable cost', base_rate: 'Base rate', spread: 'Spread', interest_support: 'Interest support',
  loan_rate: 'Loan rate', policy_loan_share: 'Policy loan share', tenor: 'Tenor', dscr: 'DSCR', contracted_share: 'Contracted share', capacity_income: 'Capacity income',
};
const LIMIT = { share: 'debt share', dscr: 'DSCR', none: 'no loan' };
const words = (name: string) => { const t = name.replace(/_/g, ' '); return t[0].toUpperCase() + t.slice(1); };
const fixed = (v: number, digits: number) => v.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });
const price = (v: number | null | undefined) => (v == null ? '-' : fixed(v, 2));
const pct = (v: number | null | undefined) => (v == null ? '-' : `${fixed(100 * v, 2)}%`);
const signed = (v: number | null | undefined, digits: number) => (v == null ? '-' : `${Number(v.toFixed(digits)) > 0 ? '+' : ''}${fixed(Number(v.toFixed(digits)) || 0, digits)}`);
const points = (v: number | null | undefined) => (v == null ? '-' : `${signed(100 * v, 2)} pp`);
const inUnit = (v: number, unit: string) => (unit === '0-1' ? pct(v) : unit === 'year' ? `${v} years` : `${fixed(v, 2)}${unit === '-' ? '' : ` ${unit}`}`);

export function ProjectFinanceCard() {
  const [cfg, setCfg] = usePersistedState<{ year: string; actor: string }>('ui:market:project-finance', { year: '', actor: '' });
  const [result, setResult] = React.useState<PolicyComparison | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const year = Number(cfg.year);

  const work = async () => {
    setBusy(true);
    setError(null);
    try {
      setResult(await comparePolicies(year, cfg.actor.trim()));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setResult(null);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>Project finance and policies</h3>
        <p>The price each candidate project needs, its cost of capital, and what each policy changes. The return of equity is the same under every policy.</p>
      </header>
      <div className="sg-setting-row">
        <label className="sg-setting-label">
          Year of the decision
          <input type="number" className="sg-number-input" value={cfg.year} onChange={(e) => setCfg({ ...cfg, year: e.target.value })} />
        </label>
        <label className="sg-setting-label">
          Actor
          <input type="text" className="sg-text-input" placeholder="the only one who may build" value={cfg.actor} onChange={(e) => setCfg({ ...cfg, actor: e.target.value })} />
        </label>
        <button className="tb-btn tb-btn--active" disabled={busy || !Number.isInteger(year) || year <= 0} onClick={() => void work()}>{busy ? 'Working...' : 'Compare policies'}</button>
      </div>
      {error && <p className="sg-setting-hint" role="alert" style={{ color: 'var(--danger, #dc2626)' }}>{error}</p>}
      {result?.projects.map((p) => <ProjectResultView key={p.project} result={p} terms={result.money.terms} />)}
    </section>
  );
}

export function ProjectResultView({ result, terms }: { result: ProjectResult; terms: 'real' | 'nominal' }) {
  const [chosen, setChosen] = React.useState('');
  const shown = result.policies.find((p) => p.policy === chosen) ?? result.policies[0];
  const rows = [{ policy: 'No policy', numbers: result.base, money: null as PolicyResult['public_money'] | null },
    ...result.policies.map((p) => ({ policy: p.policy, numbers: p.numbers, money: p.public_money }))];
  return (
    <div className="econ-card" style={{ marginTop: 12 }}>
      <p className="econ-section-label">{result.project} ({result.actor})</p>
      <div className="econ-table-wrap">
        <table className="econ-table">
          <thead>
            <tr>
              <th>Policy</th><th className="num">WACC after tax</th><th className="num">Needed price</th><th className="num">Expected price</th>
              <th className="num">Debt share</th><th>Loan limited by</th><th className="num">Public money per MW</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(({ policy, numbers, money }, i) => (
              <tr key={i}>
                <td>{policy}</td><td className="num">{pct(numbers.wacc_after_tax)}</td><td className="num">{price(numbers.needed_price)}</td>
                <td className={`num ${numbers.expected_price == null ? '' : numbers.expected_price >= numbers.needed_price ? 'econ-recovered' : 'econ-shortfall'}`}>{price(numbers.expected_price)}</td>
                <td className="num">{pct(numbers.debt_share)}</td><td>{LIMIT[numbers.debt_limited_by]}</td><td className="num">{money ? <PublicMoney money={money} /> : '-'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {shown && (
        <>
          <label className="sg-setting-label">
            Path of the policy
            <select className="sg-text-input" value={shown.policy} onChange={(e) => setChosen(e.target.value)}>
              {result.policies.map((p) => <option key={p.policy} value={p.policy}>{p.policy}</option>)}
            </select>
          </label>
          <PolicyPath policy={shown} />
        </>
      )}
      <p className="econ-footnote">
        Prices per MWh, {terms}. Return of equity {pct(result.equity_return)}. The expected price counts contracts; the needed price counts their effect on the loan only.
      </p>
    </div>
  );
}

/** Subsidy, interest support and cheap loans; a guarantee adds its mean loss, or that and the price of risk. */
function PublicMoney({ money }: { money: Record<string, number> }) {
  const paid = (money.subsidy ?? 0) + (money.interest_support ?? 0) + (money.cheap_loan ?? 0);
  const low = paid + (money.guarantee_mean_loss ?? 0);
  const high = paid + (money.guarantee_with_risk_price ?? 0);
  return <>{Math.round(low) === Math.round(high) ? fixed(low, 0) : `${fixed(low, 0)} (with price of risk ${fixed(high, 0)})`}</>;
}

function PolicyPath({ policy }: { policy: PolicyResult }) {
  const row = (name: string, step: PolicyStep) => (
    <tr key={name}>
      <td>{name}</td>
      <td>{step.items.map((x) => <div key={x.item}>{ITEM[x.item] ?? words(x.item)} {inUnit(x.from, x.unit)} → {inUnit(x.to, x.unit)}</div>)}{!step.items.length && 'nothing'}</td>
      <td className="num">{points(step.results.debt_share.change)}</td>
      <td className="num">{points(step.results.wacc_after_tax.change)}</td><td className="num">{signed(step.results.needed_price.change, 2)}</td>
    </tr>
  );
  return (
    <>
      <div className="econ-table-wrap">
        <table className="econ-table">
          <thead>
            <tr><th>Instrument by itself</th><th>What it changes</th><th className="num">Debt share</th><th className="num">WACC</th><th className="num">Needed price</th></tr>
          </thead>
          <tbody>
            {policy.alone.map((x) => row(words(x.instrument), x))}
            {policy.alone.length > 1 && (
              <>
                <tr>
                  <td>Acting on each other</td><td /><td />
                  <td className="num">{points(policy.interaction.wacc_after_tax)}</td><td className="num">{signed(policy.interaction.needed_price, 2)}</td>
                </tr>
                {row('Together', policy.together)}
              </>
            )}
          </tbody>
        </table>
      </div>
      {policy.not_used_here.length > 0 && <p className="econ-note">Not part of project finance: {policy.not_used_here.map(words).join(', ')}.</p>}
      {policy.notes.map((n) => <p key={n} className="econ-note">{n}</p>)}
    </>
  );
}
