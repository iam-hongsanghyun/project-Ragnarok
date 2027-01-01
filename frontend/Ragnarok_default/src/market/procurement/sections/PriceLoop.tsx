/** Price loop: a buyer so large that its draw changes the market price. Grid and site are solved in turns by a loop of Flow, which this page writes and runs. */
import React from 'react';
import { getLoop, setLoop, type LoopEnd, type PriceLoop } from '../api';
import { messageOf } from '../useTable';
import { Fields, Header } from './Parts';
import type { Draft, Field } from '../logic/tables';
import { use } from 'app/register/register';

const runFlowRemote = use('flow.runFlowRemote');

const RULE: Field[] = [
  { key: 'tolerance', label: 'Tolerance (0.01 = 1 %)', blank: 'needed', hint: 'The loop has settled when price and draw of every site change by no more than this share.' },
  { key: 'maxIterations', label: 'Most passes', blank: 'needed', hint: 'The loop ends here even if nothing has settled, and says so. Each pass is two runs.' },
  { key: 'damping', label: 'Damping (above 0, at most 1)', blank: 'none', hint: 'The share of the way to the new draw that the grid takes over in each pass. Below 1 it can settle a draw that jumps between two plans.' },
];
const WAIT_MS = 2000;
/** What the solver leaves near 0 is 0. */
const num = (v: number | null | undefined): string => (v === null || v === undefined ? '-' : (Math.abs(v) < 1e-6 ? 0 : v).toLocaleString(undefined, { maximumSignificantDigits: 7 }));
const share = (v: number | null): string => (v === null ? '-' : `${(100 * v).toLocaleString(undefined, { maximumFractionDigits: 2 })} %`);
/** What was typed: a number where it is one, else the text, which the server names. */
const cell = (v: string | undefined) => { const said = (v ?? '').trim(); return said === '' ? null : Number.isFinite(Number(said)) ? Number(said) : said; };
const draftOf = (loop: PriceLoop): Draft => Object.fromEntries(Object.entries(loop.inputs).filter(([, v]) => v !== null).map(([k, v]) => [k, String(v)]));

function End({ end, currencySymbol }: { end: LoopEnd; currencySymbol: string }) {
  return (
    <div className="result-table-card" data-table="loop-end">
      <h4>Plan at the last price</h4>
      {end.sites.map((s) => (
        <p key={s.site}>
          {s.site}: cost {num(s.cost)} {currencySymbol}, {num(s.cost - s.firstCost)} against the plan at the first price. Mean price at {s.bus}: {num(s.meanPrice)} {currencySymbol}/MWh, {num(s.meanPriceChange)} against the first pass.
        </p>
      ))}
      {end.plan.map((p) => (
        <p key={p.site}>
          {p.site}: signed {p.offers.filter((o) => o.mw).map((o) => `${o.offer} ${num(o.mw)} MW (${num(o.energyMwh)} MWh)`).join(', ') || 'nothing'}.
          {p.equipment.some((e) => e.size) && ` Own equipment by size: ${p.equipment.filter((e) => e.size).map((e) => `${e.name} ${num(e.size)} ${e.unit ?? ''}`.trim()).join(', ')}.`}
        </p>
      ))}
    </div>
  );
}

export function PriceLoopSection({ onNavigate, currencySymbol }: { onNavigate: (section: string) => void; currencySymbol: string }) {
  const [loop, setShown] = React.useState<PriceLoop | null>(null);
  const [draft, setDraft] = React.useState<Draft>({});
  const [error, setError] = React.useState<string | null>(null);
  const [going, setGoing] = React.useState(false);
  const show = React.useCallback((found: PriceLoop) => { setShown(found); return found; }, []);
  React.useEffect(() => {
    let live = true;
    getLoop().then((l) => { if (live) { show(l); setDraft(draftOf(l)); } }).catch((e) => { if (live) setError(messageOf(e)); });
    return () => { live = false; };
  }, [show]);

  // A solve takes its time and Flow goes as far as the results reach: look again, and run the next step when one waits.
  const state = loop?.state;
  React.useEffect(() => {
    if (!going && state !== 'running') return undefined;
    let live = true;
    const timer = window.setInterval(() => {
      void (async () => {
        try {
          let found = await getLoop();
          if (live && going && ['next', 'ready', 'changed'].includes(found.state)) { await runFlowRemote({ targetNodeIds: found.targets }); found = await getLoop(); }
          if (!live) return;
          show(found);
          if (['settled', 'not settled', 'error', 'none'].includes(found.state)) setGoing(false);
        } catch (e) { if (live) { setError(messageOf(e)); setGoing(false); } }
      })();
    }, WAIT_MS);
    return () => { live = false; window.clearInterval(timer); };
  }, [going, state, show]);

  const start = async (write: boolean) => {
    setError(null);
    try {
      const found = write ? await setLoop({ tolerance: cell(draft.tolerance), maxIterations: cell(draft.maxIterations), damping: cell(draft.damping) }) : loop!;
      await runFlowRemote({ targetNodeIds: found.targets });
      const now = show(await getLoop());
      setGoing(!['settled', 'not settled', 'error'].includes(now.state));
    } catch (e) { setError(messageOf(e)); setGoing(false); }
  };
  const several = (loop?.passes[0]?.sites.length ?? 0) > 1;
  return (
    <section className="constraints-workspace-section" data-tour="procurement-loop">
      <Header title="Price loop">
        For a buyer so large that its draw changes the market price. The grid model and the site are solved in turns: the grid gives the price at the meter, the site answers with what it draws, and the grid is solved again with that draw.
      </Header>
      <p className="sg-setting-hint">
        The first pass starts from the present load of the site. Its own equipment is left out of the grid run, so it counts once. State for each offer whether the grid model makes its energy already (Offers, volume). A site that no line joins to the model needs the bus at which it draws (Site).
      </p>
      <Fields fields={RULE} row={draft} onChange={(k, v) => setDraft({ ...draft, [k]: v })} />
      <div className="forge-actions">
        <button type="button" className="tb-btn" disabled={going || state === 'running'} onClick={() => void start(true)}>{loop?.passes.length ? 'Start again' : 'Start'}</button>
        {state === 'next' && !going && <button type="button" className="tb-btn" onClick={() => void start(false)}>Continue</button>}
        {loop && loop.state !== 'none' && <button type="button" className="tb-btn tb-btn--muted" onClick={() => onNavigate('Flow')}>Show in Flow</button>}
      </div>
      {error && <p className="sg-setting-hint" role="alert">{error}</p>}
      {loop && loop.state !== 'none' && (
        <p role="status"><strong>{{ ready: 'Ready', running: 'Running', next: going ? 'Running' : 'Paused', settled: 'Settled', 'not settled': 'Not settled', error: 'Stopped', changed: going ? 'Running' : 'Out of date' }[loop.state]}.</strong> {loop.message}</p>
      )}
      {going && <p className="sg-setting-hint">Keep this page open: it starts each step when the one before is solved. If you leave it, press Continue when you are back.</p>}
      {loop && loop.passes.length > 0 && (
        <div className="result-table-card">
          <div className="rows-scroll">
            <table className="sg-table" data-table="loop-passes">
              <thead><tr>
                <th>Pass</th>{several && <th>Site</th>}<th className="sg-table__num">Load in the grid (MWh)</th><th className="sg-table__num">Mean price ({currencySymbol}/MWh)</th><th className="sg-table__num">Answer of the site (MWh)</th>
                <th className="sg-table__num">Cost ({currencySymbol})</th><th className="sg-table__num">Change of the price</th><th className="sg-table__num">Change of the draw</th>
              </tr></thead>
              <tbody>
                {loop.passes.map((p) => (p.sites.length ? p.sites.map((s) => (
                  <tr key={`${p.pass}/${s.site}`} title={[p.gridRun, p.siteRun].filter(Boolean).join(', ')}>
                    <td>{p.pass}{p.start ? ', present load' : ''}</td>{several && <td>{s.site}</td>}
                    {[s.loadMwh, s.meanPrice, s.answerMwh, s.cost].map((v, i) => <td key={i} className="sg-table__num">{num(v)}</td>)}
                    <td className="sg-table__num">{share(s.priceChange)}</td><td className="sg-table__num">{share(s.drawChange)}</td>
                  </tr>
                )) : <tr key={p.pass}><td>{p.pass}</td><td colSpan={several ? 7 : 6}>{p.error ?? 'being solved'}</td></tr>))}
              </tbody>
            </table>
          </div>
          <p className="result-table-card__note">Change of the price: from the pass before. Change of the draw: the answer against the load in the grid run of the same pass. Both are a share of the larger value, at the hour with the largest difference.</p>
        </div>
      )}
      {loop?.end && <End end={loop.end} currencySymbol={currencySymbol} />}
      {loop?.notes.map((n) => <p key={n} className="sg-setting-hint" role="note">{n}</p>)}
      {!loop && !error && <p className="sg-setting-hint">Reading the loop.</p>}
    </section>
  );
}
