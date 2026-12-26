/**
 * Candidate projects of the market simulation: needed price and WACC under each policy, and the path from an instrument
 * to them. The server works everything out; the year and the actor are saved in the project.
 */
import React from 'react';
import { InfoPopup } from 'app/components/InfoPopup';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { usePersistedState } from 'app/hooks/usePersistedState';
import {
  comparePolicies, getFormulas, type CarbonYear, type EquityRisk, type FinanceNumbers, type Formula, type FormulaRegistry, type FromRisk, type PolicyComparison, type PolicyResult, type PolicyStep,
  type ProjectResult, type WhoPays,
} from './api';

const ITEM: Record<string, string> = {
  net_investment: 'Net investment', variable_cost: 'Variable cost', base_rate: 'Base rate of the loan', spread: 'Spread', interest_support: 'Interest support',
  loan_rate: 'Loan rate', policy_loan_share: 'Policy loan share', tenor: 'Tenor', dscr: 'DSCR', contracted_share: 'Contracted share', capacity_income: 'Capacity income',
  cv: 'Volatility of CFADS', shortfall_chance: 'Chance of a shortfall', default_rate: 'Default rate', guarantee_fee: 'Guarantee fee', foreign_share: 'Foreign share',
  rec_income: 'REC income', equity_return: 'Required return of equity', equity_risk_price: 'Price of risk of equity', risk_free_rate: 'Risk-free rate of equity',
};
const PAID: Record<string, string> = { cfd: 'CfD', rec_payment: 'REC payment', avoided_rec_payment: 'REC payment avoided' };
const YEARS = { operating: 'mean of all operating years', first: 'first operating year', loan: 'mean of the years of the loan' };
const LIMIT = { share: 'debt share', dscr: 'DSCR', none: 'no loan' };
const words = (name: string) => { const t = name.replace(/_/g, ' '); return t[0].toUpperCase() + t.slice(1); };
const fixed = (v: number, digits: number) => v.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });
const price = (v: number | null | undefined) => (v == null ? '-' : fixed(v, 2));
const pct = (v: number | null | undefined) => (v == null ? '-' : `${fixed(100 * v, 2)}%`);
const signed = (v: number | null | undefined, digits: number) => (v == null ? '-' : `${Number(v.toFixed(digits)) > 0 ? '+' : ''}${fixed(Number(v.toFixed(digits)) || 0, digits)}`);
const points = (v: number | null | undefined) => (v == null ? '-' : `${signed(100 * v, 2)} pp`);
const inUnit = (v: number, unit: string) => (unit === '0-1' ? pct(v) : unit === 'year' ? `${v} years` : `${fixed(v, 2)}${unit === '-' ? '' : ` ${unit}`}`);

export function ProjectFinanceCard() {
  const [cfg, setCfg] = usePersistedState<{ year: string; actor: string; against?: string }>('ui:market:project-finance', { year: '', actor: '' });
  const yearVal = cfg.year.trim() === '' ? null : (Number.isFinite(Number(cfg.year)) ? Number(cfg.year) : null);
  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>Project finance and policies</h3>
        <p>The price each candidate project needs, its cost of capital, and what each policy changes. A policy that sets another required return of equity says so in its path.</p>
      </header>
      <ComparePolicies year={yearVal} actor={cfg.actor.trim()} against={(cfg.against ?? '').trim()} label="Compare policies">
        <label className="sg-setting-label">
          Year of the decision
          <NumberDraftInput
            className="sg-number-input"
            integer
            min={1}
            value={yearVal}
            onCommit={(v) => setCfg({ ...cfg, year: v === null ? '' : String(v) })}
          />
        </label>
        <label className="sg-setting-label">
          Actor
          <input type="text" className="sg-text-input" placeholder="the only one who may build" value={cfg.actor} onChange={(e) => setCfg({ ...cfg, actor: e.target.value })} />
        </label>
        <label className="sg-setting-label">
          Compare with
          <input type="text" className="sg-text-input" placeholder="no policy" value={cfg.against ?? ''} onChange={(e) => setCfg({ ...cfg, against: e.target.value })} />
        </label>
      </ComparePolicies>
    </section>
  );
}

interface ComparePoliciesProps {
  year: number | null;
  actor: string;
  /** The policy compared with; blank = no policy. */
  against: string;
  /** Only these; none = all of the model. */
  policies?: readonly string[];
  label: string;
  /** Waits until edits have reached the session, which the comparison reads. */
  saved?: () => Promise<unknown>;
  /** What the result was made from: once it changes, the result no longer fits and goes. */
  of?: unknown;
  /** The fields before the button. */
  children: React.ReactNode;
}

/** The comparison of WACC and needed price: the button with its fields, the result by project, and the formulas behind it. */
export function ComparePolicies({ year, actor, against, policies, label, saved, of, children }: ComparePoliciesProps) {
  const [result, setResult] = React.useState<PolicyComparison | null>(null);
  const [registry, setRegistry] = React.useState<FormulaRegistry | null>(null);
  const [noFormulas, setNoFormulas] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const now = React.useRef(of);
  now.current = of;
  React.useEffect(() => { setResult(null); setError(null); }, [of]);

  const work = async () => {
    if (year === null) return;
    const from = of;
    setBusy(true);
    setError(null);
    try {
      await saved?.();
      const found = await comparePolicies(year, actor, against, policies);
      if (now.current !== from) return;
      setResult(found);
      if (!registry) {
        getFormulas().then((r) => { setRegistry(r); setNoFormulas(null); }, (e: unknown) => setNoFormulas(e instanceof Error ? e.message : String(e)));
      }
    } catch (e) {
      if (now.current !== from) return;
      setError(e instanceof Error ? e.message : String(e));
      setResult(null);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <div className="sg-setting-row">
        {children}
        <button className="tb-btn tb-btn--active" disabled={busy || year === null || !Number.isInteger(year) || year <= 0} onClick={() => void work()}>{busy ? 'Working...' : label}</button>
      </div>
      {error && <p className="sg-setting-hint" role="alert" style={{ color: 'var(--danger, #dc2626)' }}>{error}</p>}
      {result?.projects.map((p) => <ProjectResultView key={p.project} result={p} terms={result.money.terms} against={result.against} registry={registry} />)}
      {result && noFormulas && <p className="econ-note" role="status">The formulas could not be read: {noFormulas}</p>}
    </>
  );
}

export function ProjectResultView({ result, terms, against, registry }: {
  result: ProjectResult; terms: 'real' | 'nominal'; against?: string; registry: FormulaRegistry | null;
}) {
  const [chosen, setChosen] = React.useState('');
  const shown = result.policies.find((p) => p.policy === chosen) ?? result.policies[0];
  const base = against || 'No policy';
  const used = new Set([...(result.formulas ?? []), ...(shown?.formulas ?? [])]);
  const ownReturn = shown?.together.items.find((x) => x.item === 'equity_return');
  const formulas = registry?.formulas.filter((f) => used.has(f.id)) ?? [];
  const rows = [{ policy: base, numbers: result.base, money: null as PolicyResult['public_money'] | null },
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
      <LoanSteps base={{ name: base, numbers: result.base, risk: result.base_from_risk, equity: result.base_equity_risk, stated: result.equity_return }} policy={shown && { name: shown.policy, numbers: shown.numbers, risk: shown.from_risk, equity: shown.equity_risk, stated: ownReturn?.to ?? result.equity_return }} formulas={formulas} registry={registry} />
      {(result.base_notes ?? []).filter((n) => !shown?.notes.includes(n)).map((n) => <p key={n} className="econ-note">{base}: {n}</p>)}
      <Outlays base={against ? { name: against, pays: result.base_who_pays } : null} policy={shown && { name: shown.policy, pays: shown.who_pays }} formulas={formulas} registry={registry} />
      {result.base_carbon && <CarbonYears name={base} years={result.base_carbon} formulas={formulas} registry={registry} />}
      {shown?.carbon && <CarbonYears name={shown.policy} years={shown.carbon} formulas={formulas} registry={registry} />}
      {registry && formulas.length > 0 && <FormulaTable formulas={formulas} registry={registry} />}
      <p className="econ-footnote">
        Prices per MWh, {terms}. Required return of equity {pct(result.equity_return)}{ownReturn && `, ${pct(ownReturn.to)} set by ${shown.policy}, so a part of the difference comes from that`}. The expected price counts contracts; the needed price counts their effect on the loan only.
      </p>
    </div>
  );
}

/** Subsidy, connection, interest support and cheap loans, less the guarantee fee; a guarantee adds its mean loss, or that and the price of risk. */
function PublicMoney({ money }: { money: Record<string, number> }) {
  const paid = (money.subsidy ?? 0) + (money.interest_support ?? 0) + (money.cheap_loan ?? 0) + (money.public_connection ?? 0) + (money.guarantee_fee ?? 0);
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

/** Price, free allowances and cost of carbon in each year of operation. */
function CarbonYears({ name, years, formulas, registry }: { name: string; years: CarbonYear[]; formulas: Formula[]; registry: FormulaRegistry | null }) {
  return (
    <>
      <p className="econ-section-label">Carbon by year, {name} <About ids={['carbon_floor', 'carbon_paid', 'carbon_offer']} formulas={formulas} registry={registry} /></p>
      <div className="econ-table-wrap">
        <table className="econ-table">
          <thead>
            <tr>
              <th>Year</th><th className="num">Market price per t</th><th className="num">Floor per t</th><th className="num">Charge on top per t</th>
              <th className="num">Emissions (t/MW)</th><th className="num">Free (t/MW)</th><th className="num">Cost per MW</th>
            </tr>
          </thead>
          <tbody>
            {years.map((y) => (
              <tr key={y.year}>
                <td>{y.year}</td><td className="num">{fixed(y.price, 2)}</td><td className="num">{y.floor === null ? '-' : fixed(y.floor, 2)}</td><td className="num">{fixed(y.top_up, 2)}</td>
                <td className="num">{fixed(y.emissions_t, 1)}</td><td className="num">{fixed(y.free_t, 1)}</td><td className="num">{fixed(y.cost, 0)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="econ-note">{years[0]?.sells_surplus ? 'Free allowances that are left are sold; a cost below 0 is income.' : 'Free allowances that are left lapse.'}</p>
    </>
  );
}

/** What a formula is, in one line, and what each source says about it. */
export function About({ ids, formulas, registry }: { ids: string[]; formulas: Formula[]; registry: FormulaRegistry | null }) {
  return (
    <>
      {registry && formulas.filter((f) => ids.includes(f.id)).map((f) => (
        <InfoPopup key={f.id} title={f.name}>
          <strong>{f.name}</strong>
          <code>{f.formula}</code>
          <span>{words(f.kind)}: {registry.kinds[f.kind]}.</span>
          <span>{f.says}</span>
          {f.references.map((r) => (
            <span key={r.url + r.supports}>
              {r.authors}{r.year ? ` (${r.year})` : ''}. <a href={r.url} target="_blank" rel="noreferrer">{r.title}</a>. {r.in}. {r.supports} [{r.seen}: {registry.seen[r.seen]}]
            </span>
          ))}
          {f.no_reference && <span>No reference found. {f.no_reference}</span>}
        </InfoPopup>
      ))}
    </>
  );
}

interface Side { name: string; numbers: FinanceNumbers; risk?: FromRisk | null; equity?: EquityRisk; stated: number }

/** The way from risk to the needed price, before and under the policy. Stated loan terms start at the loan rate. */
function LoanSteps({ base, policy, formulas, registry }: { base: Side; policy?: Side; formulas: Formula[]; registry: FormulaRegistry | null }) {
  const risky = Boolean(base.risk || policy?.risk);
  const dscr = (v: number | null | undefined) => (v == null ? '-' : fixed(v, 3));
  const steps: Array<[string, string[], (s: Side) => string]> = [
    ...(risky ? [
      ['Volatility of CFADS (cv)', ['cfads_cv', 'mixed_cv'], (s) => pct(s.risk?.cv)],
      ['Chance of a shortfall', ['shortfall_chance'], (s) => pct(s.risk?.shortfall_chance)],
      ['Default rate', ['default_rate'], (s) => pct(s.risk?.default_rate)],
      ['Spread', ['spread'], (s) => pct(s.risk?.spread)],
    ] as Array<[string, string[], (s: Side) => string]> : []),
    ['Rate of all loans', ['market_loan_rate', 'foreign_rate', 'stated_spread'], (s) => pct(s.numbers.loan_rate)],
    ['Lowest DSCR', ['required_dscr'], (s) => dscr(s.numbers.lowest_dscr)],
    ['Debt share', ['debt_size'], (s) => pct(s.numbers.debt_share)],
    ...(base.equity || policy?.equity ? [
      ['Volatility of equity', ['equity_return'], (s) => (s.equity ? `${pct(s.equity.equity_volatility)} (${YEARS[s.equity.years]})` : '-')],
      ['Base rate of the loan', [], (s) => pct(s.equity?.loan_base_rate)],
      ['Risk-free rate of equity', [], (s) => pct(s.equity?.risk_free_rate)],
      ['Price of risk', [], (s) => pct(s.equity?.equity_risk_price)],
      ['Required return of equity', ['equity_return'], (s) => (s.equity ? pct(s.equity.equity_return) : `${pct(s.stated)} (stated)`)],
    ] as Array<[string, string[], (s: Side) => string]> : []),
    ['WACC after tax', ['wacc'], (s) => pct(s.numbers.wacc_after_tax)],
    ['Needed price', ['needed_price'], (s) => price(s.numbers.needed_price)],
  ];
  return (
    <>
      <p className="econ-section-label">{risky ? 'From risk to the needed price' : 'From the loan to the needed price'}</p>
      <div className="econ-table-wrap">
        <table className="econ-table">
          <thead><tr><th>Step</th><th className="num">{base.name}</th>{policy && <th className="num">{policy.name}</th>}</tr></thead>
          <tbody>
            {steps.map(([name, ids, value]) => (
              <tr key={name}>
                <td>{name}<About ids={ids} formulas={formulas} registry={registry} /></td>
                <td className="num">{value(base)}</td>{policy && <td className="num">{value(policy)}</td>}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

/** What the state, a policy lender and buyers put in, each at its worth on the start-up day. */
function Outlays({ base, policy, formulas, registry }: {
  base: { name: string; pays?: WhoPays } | null; policy?: { name: string; pays?: WhoPays }; formulas: Formula[]; registry: FormulaRegistry | null;
}) {
  const sides = [base, policy].filter((s): s is { name: string; pays: WhoPays } => Boolean(s?.pays));
  if (!sides.length) return null;
  const missing = Array.from(new Set(sides.map((s) => s.pays.missing).filter(Boolean)));
  const known = sides.filter((s) => s.pays.rate != null);
  const items = Array.from(new Map(known.flatMap((s) => s.pays.items).map((x) => [`${x.item} ${x.payer}`, x])).values());
  const value = (pays: WhoPays, item: string, payer: string) => pays.items.find((x) => x.item === item && x.payer === payer)?.value;
  const amount = (v: number | null | undefined) => (v == null ? '-' : fixed(v, 0));
  const ids: Record<string, string[]> = {
    policy_loan: ['policy_loan_cost'], guarantee_mean_loss: ['guarantee_cost'], cfd: ['cfd'], rec_payment: ['rec_income'], avoided_rec_payment: ['avoided_rec'],
  };
  return (
    <>
      <p className="econ-section-label">Who pays<About ids={['present_value']} formulas={formulas} registry={registry} /></p>
      {missing.map((m) => <p key={m} className="econ-note">Not worked out in full: {m}.</p>)}
      {known.length > 0 && !items.length && <p className="econ-note">Nobody but the project pays.</p>}
      {items.length > 0 && (
        <div className="econ-table-wrap">
          <table className="econ-table">
            <thead><tr><th>Outlay</th><th>Payer</th>{known.map((s) => <th key={s.name} className="num">{s.name}, per MW</th>)}</tr></thead>
            <tbody>
              {items.map((x) => (
                <tr key={`${x.item} ${x.payer}`}>
                  <td>{PAID[x.item] ?? words(x.item)}<About ids={ids[x.item] ?? []} formulas={formulas} registry={registry} /></td><td>{x.payer}</td>
                  {known.map((s) => <td key={s.name} className="num">{amount(value(s.pays, x.item, x.payer))}</td>)}
                </tr>
              ))}
              <tr><td>Total</td><td />{known.map((s) => <td key={s.name} className="num">{amount(s.pays.total)}</td>)}</tr>
              {known.some((s) => s.pays.total_with_risk_price !== s.pays.total) && (
                <tr>
                  <td>Total with the price of risk<About ids={['guarantee_risk']} formulas={formulas} registry={registry} /></td><td />
                  {known.map((s) => <td key={s.name} className="num">{amount(s.pays.total_with_risk_price)}</td>)}
                </tr>
              )}
            </tbody>
          </table>
        </div>
      )}
      {known.length > 0 && <p className="econ-footnote">Worth on the start-up day at the payer&apos;s rate of {pct(known[0].pays.rate)}. Below 0 is income of the payer.</p>}
    </>
  );
}

function FormulaTable({ formulas, registry }: { formulas: Formula[]; registry: FormulaRegistry }) {
  return (
    <>
      <p className="econ-section-label">Formulas used</p>
      <div className="econ-table-wrap">
        <table className="econ-table">
          <thead><tr><th>Name</th><th>Formula</th><th>Kind</th></tr></thead>
          <tbody>
            {formulas.map((f) => (
              <tr key={f.id}><td>{f.name}<About ids={[f.id]} formulas={formulas} registry={registry} /></td><td><code>{f.formula}</code></td><td>{words(f.kind)}</td></tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
