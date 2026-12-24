/**
 * The log of one part of the system: the bulk operations that act on its values. The original values are kept, so an entry can be taken out
 * and the values are computed again from the original with the entries that remain. File, Log shows this card for each part.
 */
import React from 'react';
import { getLog, goBack, removeEntry, takeBack, type LogChange, type LogEntry, type LogOf, type LogPart, type LogValue } from './api';
import 'app/outages/outages.css';

export interface PartLogProps {
  /** Push the browser's working model to the session (the server reads the session). */
  onSessionSync: () => Promise<void>;
  /** Pull the session model back after the server wrote sheets. */
  onSessionReload: () => Promise<void>;
}

const shown = (value: LogValue) => (value === null || value === '' ? 'blank' : typeof value === 'number' ? String(Number(value.toPrecision(6))) : String(value));
export const when = (time: string) => (Number.isNaN(Date.parse(time)) ? time : new Date(time).toLocaleString());

/** What no longer acts, in words. */
export function notesOf(entry: LogEntry): string[] {
  const hours = Object.entries(entry.typedHours);
  const before = (name: string) => (name in entry.earlier ? ` (original before: ${shown(entry.earlier[name])})` : '');
  return [
    ...(entry.typed.length ? [`Changed since by hand or by another function; that value counts as the original: ${entry.typed.map((name) => name + before(name)).join(', ')}`] : []),
    ...(hours.length ? [`Snapshots changed since, which keep their new value: ${hours.map(([name, n]) => `${name} (${n})`).join(', ')}`] : []),
    ...(entry.gone.length ? [`No longer in the model: ${entry.gone.join(', ')}`] : []),
  ];
}

export function PartLog({ part, title, version = 0, onSessionSync, onSessionReload }: PartLogProps & { part: LogPart; title: string; /** Another number: read the log again. */ version?: number }) {
  const [log, setLog] = React.useState<LogOf | null>(null);
  const [problem, setProblem] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);
  const sync = React.useRef(onSessionSync);
  sync.current = onSessionSync;

  React.useEffect(() => { setLog(null); }, [part]);
  React.useEffect(() => {
    let live = true;
    setProblem(null);
    sync.current().then(() => getLog({ function: part })).then((next) => { if (live) setLog(next); }, (e: Error) => { if (live) setProblem(e.message); });
    return () => { live = false; };
  }, [part, version]);

  const change = async (send: () => Promise<LogChange>) => {
    setBusy(true);
    setProblem(null);
    try {
      await onSessionSync();
      const done = await send();
      await onSessionReload();
      setLog(done);
    } catch (e) { setProblem((e as Error).message); } finally { setBusy(false); }
  };

  const entries = log?.entries;
  return (
    <section className="chain-section" data-part={part}>
      <div className="chain-row">
        <h4>{title}</h4>
        {!!entries?.length && <button type="button" className="ghost-button sm" disabled={busy} onClick={() => void change(() => goBack(part, null))}>Back to original</button>}
      </div>
      <p className="chain-note">The first original values are kept. The values of the model are the original values with these entries applied in order. The same kind of operation on the same rows replaces its earlier entry.</p>
      {problem && <p className="chain-error" role="alert">{problem}</p>}
      {entries?.length === 0 && <p className="chain-note">Nothing is applied.</p>}
      {!!entries?.length && (
        <table className="chain-table">
          <thead><tr><th>No.</th><th>Applied</th><th>When</th><th>Original, now</th><th /></tr></thead>
          <tbody>
            {entries.map((entry, i) => (
              <tr key={entry.id}>
                <td>{entry.id}</td>
                <td><strong>{entry.text}</strong>{notesOf(entry).map((note) => <div key={note} className="chain-muted">{note}</div>)}</td>
                <td>{when(entry.time)}<br /><span className="chain-muted">{entry.source}, {entry.actor}</span></td>
                <td>
                  {!!entry.cells.length && <details>
                    <summary>{entry.cells.length} {entry.series ? 'series, means' : 'values'}</summary>
                    {entry.cells.map((cell) => <div key={cell.name}>{cell.label ?? cell.name}: {shown(cell.original)}, now {shown(cell.value)}</div>)}
                  </details>}
                </td>
                <td className="chain-row-actions">
                  {i < entries.length - 1 && <button type="button" className="ghost-button sm" disabled={busy} title="Take out every later entry of this log" onClick={() => void change(() => goBack(part, entry.id))}>Go back to here</button>}
                  {entry.automatic ? <span className="chain-muted">Follows the demand</span> : <button type="button" className="ghost-button sm" disabled={busy} aria-label={`Remove entry ${entry.id}`} onClick={() => void change(() => removeEntry(part, entry.id))}>Remove</button>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {!!log?.typed.length && (
        <>
          <h4>Typed over an original</h4>
          <p className="chain-note">Changed by hand, or by a function that keeps no log. The value counts as the original from then on; the original of before is kept.</p>
          <table className="chain-table">
            <thead><tr><th>Value</th><th>Original before</th><th>Typed</th><th /></tr></thead>
            <tbody>
              {log.typed.map((cell) => (
                <tr key={`${cell.sheet} ${cell.column} ${cell.name}`}>
                  <td>{cell.column || cell.sheet} of {cell.label ?? cell.name}{cell.series && <span className="chain-muted">, {cell.hours} snapshots, means</span>}</td>
                  <td>{shown(cell.original)}</td>
                  <td>{shown(cell.value)}</td>
                  <td><button type="button" className="ghost-button sm" disabled={busy} title="The original of before counts again, with the entries of then" aria-label={`Take back ${cell.name}`} onClick={() => void change(() => takeBack(part, cell))}>Take back</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </section>
  );
}
