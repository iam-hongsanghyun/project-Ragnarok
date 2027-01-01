/**
 * Banners for experimental functions:
 * - `ExperimentalProjectBanner`: shown when experimental functions are off in Settings
 *   but the open project already uses one or more of them: it opens, and a run that uses them is refused.
 * - `ExperimentalFunctionNotice`: shown at the top of an experimental function page.
 */
import React, { useState } from 'react';
import type { ExperimentalEntry } from './logic/experimental';

export function ExperimentalProjectBanner({
  entries,
  onEnable,
}: {
  entries: readonly ExperimentalEntry[];
  onEnable: () => void;
}) {
  const [dismissedKey, setDismissedKey] = useState('');
  const key = entries.map((e) => e.id).join(',');
  if (entries.length === 0 || dismissedKey === key) return null;

  const names = entries.map((e) => e.label);
  const summary = names.length <= 3
    ? names.join(', ')
    : `${names.slice(0, 3).join(', ')} (+${names.length - 3} more)`;

  return (
    <div className="settings-reload-banner experimental-project-banner" role="status">
      <span className="experimental-badge">Experimental</span>
      <span>
        This project uses experimental functions ({summary}). A run that uses them is refused while Experimental functions are off in Settings: turn them on, or switch them off in the run and remove the rows of their sheets.
      </span>
      <button type="button" className="tb-btn" onClick={onEnable}>Enable experimental functions</button>
      <button type="button" className="tb-btn tb-btn--muted" onClick={() => setDismissedKey(key)}>Later</button>
    </div>
  );
}

export function ExperimentalFunctionNotice({
  entry,
  showExperimental,
  onEnable,
}: {
  entry: ExperimentalEntry;
  showExperimental: boolean;
  onEnable?: () => void;
}) {
  return (
    <div className="experimental-notice" role="status">
      <span className="experimental-badge">Experimental</span>
      <span className="experimental-notice-text">
        <strong>{entry.label}:</strong> {entry.reason} Verify outputs before relying on them.
        {!showExperimental && ' Experimental functions are off in Settings: this view stays open, but its changes and calculations are refused, and a run that uses it is refused.'}
      </span>
      {!showExperimental && onEnable && (
        <button type="button" className="tb-btn" onClick={onEnable}>Enable experimental functions</button>
      )}
    </div>
  );
}
