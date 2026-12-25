/** The one log page: the points and branches of each part, what is applied to it, and the journal of every edit. A filter shows one part, or the edits alone. */
import React, { useCallback, useRef, useState } from 'react';
import { TopTab } from 'app/components/primitives';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { JournalView } from 'app/journal/JournalView';
import { PartLog, type PartLogProps } from 'app/log/PartLog';
import { PartTree } from 'app/log/PartTree';
import { LOG_PART_KEY, LOG_PARTS, type LogChoice } from 'app/log/parts';

const CHOICES: { id: LogChoice; label: string }[] = [{ id: 'all', label: 'All' }, ...LOG_PARTS.map(({ id, label }) => ({ id, label })), { id: 'edits', label: 'Edits' }];

export function LogPage({ onSessionSync, onSessionReload }: Partial<PartLogProps>) {
  const [stored, setChoice] = usePersistedState<LogChoice>(LOG_PART_KEY, 'all');
  const choice = CHOICES.some((c) => c.id === stored) ? stored : 'all';
  const [find, setFind] = usePersistedState('ui:log:find', '');
  const [since, setSince] = usePersistedState('ui:log:since', '');
  const [until, setUntil] = usePersistedState('ui:log:until', '');
  /** Counts the changes made here: one in a log can change what another log shows. */
  const [version, setVersion] = useState(0);
  // The logs ask at the same time; the model is sent once for all of them.
  const running = useRef<Promise<void> | null>(null);
  const sync = useCallback(() => {
    running.current ??= (onSessionSync?.() ?? Promise.resolve()).finally(() => { running.current = null; });
    return running.current;
  }, [onSessionSync]);
  const reload = useCallback(async () => {
    await onSessionReload?.();
    setVersion((v) => v + 1);
  }, [onSessionReload]);

  return (
    <>
      <TopTab items={CHOICES} active={choice} onChange={setChoice} ariaLabel="Parts of the log" />
      {choice !== 'edits' && (
        <div className="log-filter">
          <label>Applied <input type="search" value={find} onChange={(e) => setFind(e.target.value)} /></label>
          <label>From <input type="date" value={since} onChange={(e) => setSince(e.target.value)} /></label>
          <label>To <input type="date" value={until} onChange={(e) => setUntil(e.target.value)} /></label>
        </div>
      )}
      {LOG_PARTS.filter((p) => choice === 'all' || choice === p.id).map((p) => (
        <React.Fragment key={p.id}>
          <PartTree part={p.id} label={p.label} filter={{ find, since, until }} version={version} onSessionSync={sync} onSessionReload={reload} />
          <PartLog part={p.id} title={p.title} version={version} onSessionSync={sync} onSessionReload={reload} />
        </React.Fragment>
      ))}
      {(choice === 'all' || choice === 'edits') && (
        <section className="chain-section">
          <h4>Edits</h4>
          <JournalView key={version} onSessionChanged={reload} />
        </section>
      )}
    </>
  );
}
