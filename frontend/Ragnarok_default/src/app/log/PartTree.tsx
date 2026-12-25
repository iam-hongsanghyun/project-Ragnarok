/**
 * The points and branches of one part, as a graph: every state the part was in, the newest on top. Any of them can be made the present one; the other parts stay
 * where they are, and nothing is lost by it. A change made at an earlier point starts a new branch.
 */
import React from 'react';
import { getPoint, getTree, goTo, nameBranch, type LogDid, type LogPart, type LogTree } from './api';
import { graphOf, type PointFilter } from './graph';
import { when, type PartLogProps } from './PartLog';
import './log.css';

const ROW = 32;
const LANE = 16;
const x = (lane: number) => LANE * (lane + 0.75);
const y = (row: number) => ROW * (row + 0.5);

/** One line of what a point did, in words. */
export function saidOf(d: LogDid): string {
  const cell = `${d.column || d.sheet} of ${d.name}`;
  const shown = (v: unknown) => (v === null || v === undefined || v === '' ? 'blank' : String(v));
  switch (d.what) {
    case 'entry': return `${d.state}: ${d.text} (${(d.names ?? []).join(', ')})`;
    case 'cell': return `${cell}: ${shown(d.before)}, then ${shown(d.after)}`;
    case 'typed': return d.after === null || d.after === undefined ? `${cell}: ${d.values} values typed or taken back` : `${cell}: typed ${shown(d.after)}`;
    case 'series': return `${cell}: ${d.values} values changed`;
    case 'sheet': return `${d.sheet}: ${shown(d.before)} rows, then ${shown(d.after)}`;
    default: return `${d.what}: ${d.name} in ${d.sheet}`;
  }
}

export function PartTree({ part, label, filter, version, onSessionSync, onSessionReload }: PartLogProps & { part: LogPart; label: string; filter: PointFilter; /** Another number: read again. */ version: number }) {
  const [tree, setTree] = React.useState<LogTree | null>(null);
  const [note, setNote] = React.useState<{ text: string; bad: boolean } | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [open, setOpen] = React.useState<{ point: number; did: LogDid[] } | null>(null);
  const [name, setName] = React.useState<string | null>(null);
  const sync = React.useRef(onSessionSync);
  sync.current = onSessionSync;

  React.useEffect(() => {
    let live = true;
    sync.current().then(() => getTree(part)).then((next) => { if (live) setTree(next); }, (e: Error) => { if (live) setNote({ text: e.message, bad: true }); });
    return () => { live = false; };
  }, [part, version]);

  const run = async (what: () => Promise<void>) => {
    setBusy(true);
    setNote(null);
    try { await what(); } catch (e) { setNote({ text: (e as Error).message, bad: true }); } finally { setBusy(false); }
  };
  const go = (to: { point: number } | { branch: number }) => run(async () => {
    await onSessionSync();
    const done = await goTo(part, to);
    setTree(done.tree.parts[0]);
    await onSessionReload();
    if (done.absent.length) setNote({ text: `Not changed, as another part took it away: ${done.absent.join(', ')}`, bad: false });
  });
  const look = (point: number) => run(async () => setOpen(open?.point === point ? null : { point, did: await getPoint(part, point) }));

  if (!tree?.points.length) return note?.bad ? <p className="chain-error" role="alert">{note.text}</p> : null;
  const { rows, lines, lanes } = graphOf(tree, filter);
  const on = tree.points.find((p) => p.id === tree.here)?.branch ?? tree.branches[0].id;
  const branch = tree.branches.find((b) => b.id === on) ?? tree.branches[0];
  const rename = () => run(async () => { setTree(await nameBranch(part, branch.id, name ?? '')); setName(null); });

  return (
    <section className="chain-section" data-tree={part}>
      <div className="chain-row">
        <h4>{label}: points and branches</h4>
        <label>Branch{' '}
          <select value={branch.id} disabled={busy} onChange={(e) => void go({ branch: Number(e.target.value) })}>
            {tree.branches.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
          </select>
        </label>
        {tree.here !== branch.tip && <button type="button" className="ghost-button sm" disabled={busy} onClick={() => void go({ branch: branch.id })}>Go to its end</button>}
        {name === null ? <button type="button" className="ghost-button sm" disabled={busy} onClick={() => setName(branch.name)}>Rename</button> : (
          <>
            <input aria-label="Name of the branch" value={name} onChange={(e) => setName(e.target.value)} />
            <button type="button" className="ghost-button sm" disabled={busy} onClick={() => void rename()}>Save name</button>
            <button type="button" className="ghost-button sm" disabled={busy} onClick={() => setName(null)}>Cancel</button>
          </>
        )}
      </div>
      {note && <p className={note.bad ? 'chain-error' : 'chain-note'} role="alert">{note.text}</p>}
      <div className="log-graph">
        <svg width={LANE * (lanes + 0.5)} height={ROW * rows.length} aria-hidden="true">
          {lines.map(({ from, to, acts }) => (
            <path key={from.row} className={acts ? 'acts' : ''} d={`M${x(from.lane)} ${y(from.row)} V${y(to.row - 1)} C${x(from.lane)} ${y(to.row - 0.5)} ${x(to.lane)} ${y(to.row - 0.5)} ${x(to.lane)} ${y(to.row)}`} />
          ))}
          {rows.map((r, i) => <circle key={r.id} cx={x(r.lane)} cy={y(i)} r={5} className={`${r.point?.acts || !r.point ? 'acts' : ''}${r.id === tree.here ? ' here' : ''}`} />)}
        </svg>
        <ul className="log-points">
          {rows.map(({ id, point }) => (
            <li key={id} className={id === tree.here ? 'is-here' : ''} aria-current={id === tree.here ? 'step' : undefined}>
              <span className="log-point-text" title={point?.text}>{point ? `${id}. ${point.text}` : 'Start: the values as they were first'}</span>
              {tree.branches.filter((b) => b.tip === id).map((b) => <span key={b.id} className="history-row-chip">{b.name}</span>)}
              {point && <span className="chain-muted">{[point.kind, point.actor, point.time && when(point.time)].filter(Boolean).join(', ')}</span>}
              {point && <button type="button" className="ghost-button sm" disabled={busy} aria-expanded={open?.point === id} aria-label={`What point ${id} did`} onClick={() => void look(id)}>Details</button>}
              {id === tree.here ? <span className="history-row-chip">Now</span>
                : <button type="button" className="ghost-button sm" disabled={busy} aria-label={point ? `Go to point ${id}` : 'Go to the start'} onClick={() => void go({ point: id })}>Go here</button>}
            </li>
          ))}
        </ul>
      </div>
      {open && (
        <div className="log-did">
          <strong>Point {open.point}</strong>
          {open.did.map((d, i) => <div key={i}>{saidOf(d)}</div>)}
          {!open.did.length && <div>Nothing that can be shown as a value.</div>}
        </div>
      )}
    </section>
  );
}
