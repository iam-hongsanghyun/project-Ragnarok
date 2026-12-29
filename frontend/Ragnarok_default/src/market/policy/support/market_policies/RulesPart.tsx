/** How the policies of a set apply, which go together, their yearly limits, and the combinations a project may have. The server checks and plans every change. */
import React from 'react';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { Fold } from 'market/market/rules/market_rules/MarketRulesCard';
import { text } from 'market/market/rules/market_rules/ruleEdits';
import { getOptions, type BlockRule, type Policies, type PolicyOption, type Sheets } from './api';
import { words, type Choose } from './Block';

const MODE: Record<string, string> = { mandatory: 'Mandatory: every project it is for has it', automatic: 'Automatic: given unless it clashes or is refused', chosen: 'Chosen: a company applies for it' };
const SHARE: Record<string, string> = { bids: 'Lowest bid first', priority: 'By priority of the project, smallest number first', pro_rata: 'All cut by one share' };
const COUNT: Record<string, string> = { spending: 'Money paid out in each year', commitment: 'All of it in the year of the decision' };
const PAID: Record<string, string> = { stated: 'The value stated in the policy', own_bid: 'Its own bid', last_bid: 'The bid of the last one selected, the same for all' };
const MEASURES = [['cost', 'Cost (currency)'], ['mw', 'MW'], ['mwh', 'MWh a year'], ['projects', 'Projects']] as const;
const BASIS: Record<string, string> = { gross: 'Money that goes out', net: 'Money that goes out less what comes back' };
type Send = (kind: Parameters<Choose>[0], choice: Record<string, unknown>) => Promise<boolean>;

/** A number that is sent when the field is left. An emptied field sends blank (not set, never 0); non-numeric text keeps the stored value and says so. */
function NumberCell({ label, value, whole, disabled, blank = 'no limit', signed, onSend }: { label: string; value: number | null; whole?: boolean; disabled?: boolean; blank?: string; signed?: boolean; onSend: (value: string) => Promise<boolean> }) {
  const [draft, setDraft] = React.useState(text(value));
  const [note, setNote] = React.useState('');
  React.useEffect(() => { setDraft(text(value)); setNote(''); }, [value]);
  return (
    <>
      <input
        type="number"
        min={signed ? undefined : 0}
        step={whole ? 1 : 'any'}
        aria-label={label}
        value={draft}
        placeholder={blank}
        disabled={disabled}
        onChange={(e) => {
          setDraft(e.target.value);
          if (!e.target.validity?.badInput) setNote('');
        }}
        onBlur={(e) => {
          const raw = e.target.value.trim();
          if (e.target.validity?.badInput || (raw !== '' && !Number.isFinite(Number(raw)))) {
            const kept = text(value);
            setNote(kept === '' ? 'Not a number, so the field stays empty.' : `Not a number, so ${kept} is kept.`);
            e.target.value = '';
            setDraft(kept);
            return;
          }
          if (raw !== text(value)) void onSend(raw);
        }}
      />
      {note && <span role="alert" className="sg-number-note">{note}</span>}
    </>
  );
}

function Pick({ label, value, names, of, onPick }: { label: string; value: string | null; names: Record<string, string>; of: string[]; onPick: (value: string) => void }) {
  return (
    <select aria-label={label} value={value ?? ''} onChange={(e) => onPick(e.target.value)}>
      {!value && <option value="">Choose</option>}
      {of.map((m) => <option key={m} value={m}>{names[m] ?? words(m)}</option>)}
    </select>
  );
}

export function RulesPart({ said, choose }: { said: Policies; choose: Choose }) {
  const [refused, setRefused] = React.useState<string | null>(null);
  const { rules } = said;
  const title = (block: string) => said.blocks.find((b) => b.block === block)?.title ?? words(block);
  const send: Send = async (kind, choice) => { const why = await choose(kind, choice); setRefused(why); return why === null; };
  const shown = rules.blocks.filter((b) => b.on || b.applies !== 'mandatory' || b.limits.length > 0);
  const free = shown.filter((b) => b.applies !== 'mandatory');
  const limited = shown.filter((b) => b.applies !== 'mandatory' || b.limits.length > 0);
  const swap = (i: number) => { const order = free.map((b) => b.block); [order[i - 1], order[i]] = [order[i], order[i - 1]]; void send('order', { order }); };
  return (
    <>
      <Fold title="How policies apply and go together" note={free.length ? `${free.length} not mandatory` : 'all mandatory'} open={free.length > 0}>
        {refused && <p className="msim-error" role="alert">{refused}</p>}
        {rules.problems.filter((p) => !said.problems.includes(p)).map((p) => <p key={p} className="msim-warning" role="status">{p}</p>)}
        {rules.notes.map((n) => <p key={n} className="msim-note">{n}</p>)}
        <table className="msim-table msim-table--narrow" aria-label="How policies apply">
          <thead><tr><th>Policy</th><th>How it applies</th><th>Order of the automatic ones</th></tr></thead>
          <tbody>
            {shown.map((b) => {
              const i = free.indexOf(b);
              return (
                <tr key={b.block}>
                  <td>{title(b.block)}{!b.on && ' (off)'}</td>
                  <td><Pick label={`How ${title(b.block)} applies`} value={b.applies} names={MODE} of={rules.modes} onPick={(applies) => void send('rules', { block: b.block, applies })} /></td>
                  <td className="msim-actions">
                    {i > 0 && <button type="button" className="ghost-button sm" aria-label={`Take ${title(b.block)} earlier`} onClick={() => swap(i)}>Earlier</button>}
                    {i >= 0 && i < free.length - 1 && <button type="button" className="ghost-button sm" aria-label={`Take ${title(b.block)} later`} onClick={() => swap(i + 1)}>Later</button>}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        {free.length > 0 && (
          <label className="msim-field"><span>Most policies of one project (mandatory ones do not count)</span>
            <NumberCell label="Most policies of one project" whole value={rules.max_policies} onSend={(v) => send('rules', { max_policies: v })} />
          </label>
        )}
        {free.length > 1 && <Needs blocks={free} said={said} title={title} send={send} />}
        {free.length > 1 && <Pairs blocks={free} said={said} title={title} send={send} />}
      </Fold>
      {limited.length > 0 && (
        <Fold title="Yearly limits" note={`${limited.filter((b) => b.limits.length).length} with a limit`} open={limited.some((b) => b.limits.length > 0)}>
          <p className="msim-note">The first limit that is reached stops further projects. A project that is selected keeps its terms.</p>
          {limited.map((b) => <Limits key={b.block} rule={b} said={said} title={title(b.block)} send={send} />)}
        </Fold>
      )}
    </>
  );
}

/** Policies that are only had with another one. */
function Needs({ blocks, said, title, send }: { blocks: BlockRule[]; said: Policies; title: (block: string) => string; send: Send }) {
  const [first, setFirst] = React.useState('');
  const [second, setSecond] = React.useState('');
  const pick = (label: string, value: string, on: (v: string) => void) => (
    <select aria-label={label} value={value} onChange={(e) => on(e.target.value)}>
      <option value="">Choose</option>
      {blocks.map((b) => <option key={b.block} value={b.block}>{title(b.block)}</option>)}
    </select>
  );
  return (
    <div className="msim-row" role="group" aria-label="Policies that need another">
      {said.rules.needs.map(([a, b]) => (
        <span key={`${a}/${b}`}>{title(a)} needs {title(b)} <button type="button" className="ghost-button sm" aria-label={`${title(a)} no longer needs ${title(b)}`}
          onClick={() => void send('pair', { first: a, second: b, needs: 'no' })}>Remove</button></span>
      ))}
      <label className="msim-field"><span>A project has this</span>{pick('Policy that needs another', first, setFirst)}</label>
      <label className="msim-field"><span>only together with</span>{pick('Policy that is needed', second, setSecond)}</label>
      <button type="button" className="ghost-button sm" disabled={!first || !second || first === second} onClick={() => void send('pair', { first, second, needs: 'yes' })}>Add</button>
    </div>
  );
}

/** Every pair once: a click allows or forbids it. */
function Pairs({ blocks, said, title, send }: { blocks: BlockRule[]; said: Policies; title: (block: string) => string; send: Send }) {
  const no = (a: string, b: string) => said.rules.forbidden.some((p) => p.includes(a) && p.includes(b));
  return (
    <div className="msim-scroll-x">
      <table className="msim-table msim-table--narrow" aria-label="Which policies go together">
        <thead><tr><th>Go together</th>{blocks.slice(0, -1).map((b) => <th key={b.block}>{title(b.block)}</th>)}</tr></thead>
        <tbody>
          {blocks.slice(1).map((row, i) => (
            <tr key={row.block}>
              <th>{title(row.block)}</th>
              {blocks.slice(0, -1).map((col, j) => (
                <td key={col.block}>
                  {j <= i && (
                    <button type="button" className="ghost-button sm" aria-pressed={!no(row.block, col.block)} aria-label={`${title(col.block)} with ${title(row.block)}`}
                      onClick={() => void send('pair', { first: col.block, second: row.block, together: no(row.block, col.block) ? 'yes' : 'no' })}>
                      {no(row.block, col.block) ? 'No' : 'Yes'}
                    </button>
                  )}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Limits({ rule: b, said, title, send }: { rule: BlockRule; said: Policies; title: string; send: Send }) {
  const [year, setYear] = React.useState<number | null>(null);
  const { rules } = said;
  const every = b.limits.some((l) => l.year === null);
  const rows = every ? b.limits : [{ year: null, cost: null, mw: null, mwh: null, projects: null }, ...b.limits];
  const set = (choice: Record<string, unknown>) => send('rules', { block: b.block, ...choice });
  return (
    <div className="msim-decision" role="group" aria-label={`Limits of ${title}`}>
      <h5 className="msim-sub">{title}</h5>
      {b.limits.length > 0 && (
        <div className="msim-row">
          <label className="msim-field"><span>When more is asked than there is</span>
            <Pick label={`Allocation of ${title}`} value={b.allocation} names={SHARE} of={rules.allocations} onPick={(allocation) => void set({ allocation })} /></label>
          {b.limits.some((l) => l.cost !== null) && (
            <label className="msim-field"><span>The budget counts</span>
              <Pick label={`Budget of ${title} counts`} value={b.budget_counts} names={COUNT} of={rules.counts} onPick={(budget_counts) => void set({ budget_counts })} /></label>
          )}
          {b.limits.some((l) => l.cost !== null) && (
            <label className="msim-field"><span>Of that money it counts</span>
              <Pick label={`Cost basis of ${title}`} value={b.cost_basis} names={BASIS} of={rules.bases} onPick={(cost_basis) => void set({ cost_basis })} /></label>
          )}
          {b.pays !== 'stated' && (
            <label className="msim-field"><span>Worth to a seller who could sign a PPA instead (currency/MW)</span>
              <NumberCell label={`Fallback worth of ${title}`} signed blank="0" value={b.fallback_worth} onSend={(fallback_worth) => set({ fallback_worth })} /></label>
          )}
          {(b.allocation === 'bids' || b.pays !== 'stated') && (
            <label className="msim-field"><span>A selected project is paid</span>
              <Pick label={`Payment of ${title}`} value={b.pays} names={PAID} of={b.can_bid ? rules.payments : ['stated', b.pays].filter((p, i, all) => all.indexOf(p) === i)}
                onPick={(pays) => void set({ pays })} /></label>
          )}
          {(b.allocation === 'bids' || b.highest_bid !== null) && (
            <label className="msim-field"><span>Highest bid allowed{b.bid_unit ? ` (${b.bid_unit})` : ''}</span>
              <NumberCell label={`Highest bid for ${title}`} blank="none" value={b.highest_bid} onSend={(highest_bid) => set({ highest_bid })} /></label>
          )}
          <label className="msim-field"><span>What is left goes on to the next year</span>
            <Pick label={`Carry over of ${title}`} value={b.carry_over} names={{ yes: 'Yes', no: 'No' }} of={['yes', 'no']} onPick={(carry_over) => void set({ carry_over })} /></label>
        </div>
      )}
      <table className="msim-table msim-table--narrow">
        <thead><tr><th>Year</th>{MEASURES.map(([m, name]) => <th key={m}>{name}</th>)}<th /></tr></thead>
        <tbody>
          {rows.map((l) => {
            const when = l.year === null ? 'every year' : String(l.year);
            return (
              <tr key={when}>
                <td>{l.year === null ? 'Every year without its own row' : l.year}</td>
                {MEASURES.map(([m, name]) => (
                  <td key={m}><NumberCell label={`${name} of ${title} in ${when}`} value={l[m]} disabled={m === 'cost' && !b.costed}
                    onSend={(v) => send('limit', { block: b.block, year: l.year, [m]: v })} /></td>
                ))}
                <td className="msim-actions">{b.limits.includes(l) && (
                  <button type="button" className="ghost-button sm" aria-label={`Remove the limit of ${title} in ${when}`} onClick={() => void send('limit', { block: b.block, year: l.year, remove: true })}>Remove</button>
                )}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {b.allocation === 'bids' && !b.can_bid && <p className="msim-note">Bids only set the order here: this policy states a rate, a share or terms of a loan, so nobody can be paid a bid.</p>}
      {b.pays === 'last_bid' && b.limits.some((l) => l.cost !== null) && <p className="msim-note">A higher bid that is selected raises the price of all before it, and the budget counts that. It is refused where the budget then does not hold.</p>}
      {!b.costed && <p className="msim-note">What this policy costs is not known, so it can be limited by MW and MWh only.</p>}
      <div className="msim-row">
        <label className="msim-field"><span>Another year</span>
          <NumberDraftInput aria-label={`Another year of ${title}`} integer min={1} value={year} onCommit={setYear} />
        </label>
        <button type="button" className="ghost-button sm" disabled={year === null} onClick={() => { if (year === null) return; void send('limit', { block: b.block, year: String(year), cost: '', mw: '', mwh: '', projects: '' }).then((ok) => { if (ok) setYear(null); }); }}>Add {title} in a year</button>
      </div>
    </div>
  );
}

const num = (v: number | null, digits = 2) => (v === null ? '-' : v.toLocaleString('en-US', { maximumFractionDigits: digits }));
/** What a company needs to bid, and the most it may. */
const bidding = (o: PolicyOption) => {
  if (!o.needs_bid) return '';
  const highest = o.highest_bid == null ? '' : `, and at most ${num(o.highest_bid)} is allowed`;
  return o.break_even_bid == null ? (o.bid_why ? `No break-even bid: ${o.bid_why}` : '') : `At a bid of ${num(o.break_even_bid)} ${o.bid_unit ?? ''} the equity earns just its required return${highest}${paidBid(o)}`;
};
/** The profit in the row is at the stated value, which is not what is paid by a bid. */
const paidBid = (o: PolicyOption) => {
  if (o.pays !== 'own_bid' && o.pays !== 'last_bid') return '';
  const gain = o.profit_per_bid_unit == null ? '' : `; ${num(o.profit_per_bid_unit)} currency/MW more on the day of the decision for each ${o.bid_unit ?? 'unit'} above it${o.bid_profit_linear === 'no' ? ' at first, then by the points in policy_bid_points' : ''}`;
  return `${gain}. Paid ${o.pays === 'own_bid' ? 'its own bid' : 'the bid of the last one selected'}, not the stated value the profit here is worked out at`;
};
/** The ppa the project would sign if nobody else wanted its buyers, and the certificate price used. */
const signing = (o: PolicyOption) => [
  o.buyer ? `PPA with ${o.buyer} for ${num(o.contract_mw ?? null)} MW and ${num(o.contract_mwh ?? null, 0)} MWh a year at ${num(o.contract_price ?? null)} currency/MWh, if no other project of the year takes the buyer` : '',
  o.certificate_price == null ? '' : `Certificates counted at ${num(o.certificate_price)} each`,
];
const share = (v: number | null) => (v === null ? '-' : `${num(v * 100)} %`);

/** Every combination a project may have, with what its company is shown. */
export function Options({ said, sheets, saved }: { said: Policies; sheets: Sheets; saved: () => Promise<unknown> }) {
  const own = said.projects.map((p) => p.project).filter((p, i, all) => all.indexOf(p) === i);
  const [project, setProject] = React.useState('');
  const [actor, setActor] = React.useState('');
  const [found, setFound] = React.useState<PolicyOption[] | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);
  const asked = React.useRef(0);
  const which = own.includes(project) ? project : own[0] ?? '';
  const actors = Array.from(new Set(said.projects.filter((p) => p.project === which).flatMap((p) => p.actors)));
  const who = actors.includes(actor) ? actor : actors[0] ?? '';
  React.useEffect(() => { asked.current += 1; setFound(null); setError(null); setBusy(false); }, [said, which, who]);
  const work = async () => {
    const mine = asked.current;
    setBusy(true);
    setError(null);
    try {
      await saved();
      const answer = await getOptions(sheets, which, said.policy, said.year, who);
      if (mine === asked.current) setFound(answer.options);
    } catch (e) {
      if (mine === asked.current) setError((e as Error).message);
    } finally {
      if (mine === asked.current) setBusy(false);
    }
  };
  return (
    <>
      <div className="msim-row">
        <label className="msim-field"><span>Project</span>
          <select aria-label="Project that chooses" value={which} onChange={(e) => setProject(e.target.value)}>{own.map((p) => <option key={p} value={p}>{p}</option>)}</select>
        </label>
        <label className="msim-field"><span>Company</span>
          <select aria-label="Company that chooses" value={who} onChange={(e) => setActor(e.target.value)}>{actors.map((a) => <option key={a} value={a}>{a}</option>)}</select>
        </label>
        <button type="button" className="tb-btn tb-btn--active" disabled={busy || !which} onClick={() => void work()}>{busy ? 'Working...' : 'Show the combinations'}</button>
      </div>
      {error && <p className="msim-error" role="alert">{error}</p>}
      {found && (
        <div className="msim-scroll-x">
          <table className="msim-table" aria-label="Combinations">
            <thead><tr><th>Policies</th><th className="num">Needed price (currency/MWh)</th><th className="num">Expected price (currency/MWh)</th><th className="num">Can be built (MW)</th>
              <th className="num">Equity profit (currency/MW)</th><th className="num">The same on the day of the decision</th><th className="num">Money invested (currency/MW)</th>
              <th className="num">Debt share</th><th className="num">Loan rate</th><th className="num">Years</th><th className="num">DSCR</th><th>Note</th></tr></thead>
            <tbody>
              {found.map((o) => (
                <tr key={`${o.combination}/${o.if_refused}`}>
                  <td>{o.combination.split(' + ').map(words).join(' + ')}</td>
                  <td className="num">{num(o.needed_price)}</td><td className="num">{num(o.expected_price)}</td><td className="num">{num(o.buildable_mw)}</td>
                  <td className="num">{num(o.equity_profit, 0)}</td><td className="num">{num(o.equity_profit_at_decision ?? null, 0)}</td><td className="num">{num(o.invested ?? null, 0)}</td>
                  <td className="num">{share(o.debt_share)}</td><td className="num">{share(o.loan_rate)}</td><td className="num">{num(o.tenor)}</td><td className="num">{num(o.dscr)}</td>
                  <td>{[o.available === 'yes' ? '' : `Not possible: ${o.why ?? ''}`, o.if_refused ? `Only once refused: ${o.if_refused.split(' + ').map(words).join(', ')}` : '',
                    o.needs_bid ? `Needs a bid for ${o.needs_bid.split(', ').map(words).join(', ')}` : '', bidding(o), ...signing(o)].filter(Boolean).join('. ')}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
