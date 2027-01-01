/**
 * Banners for experimental functions:
 * - `ExperimentalProjectBanner`: shown when experimental functions are off in Settings
 *   but the open project already uses one or more of them: it opens, and a run that uses them is refused.
 * - `HiddenPlaceBanner`: shown when a saved place, a link or a button leads to a page that is hidden while they are off.
 * - `ExperimentalFunctionNotice`: shown at the top of an experimental function page.
 */
import React, { useState } from 'react';
import type { HiddenPlace } from 'app/shell/tabs/hidden';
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
        This project uses experimental functions ({summary}). They are off in Settings: their pages are hidden, their data stays, and a run that uses them is refused. Turn them on, or switch them off in the run and remove the rows of their sheets.
      </span>
      <button type="button" className="tb-btn" onClick={onEnable}>Enable experimental functions</button>
      <button type="button" className="tb-btn tb-btn--muted" onClick={() => setDismissedKey(key)}>Later</button>
    </div>
  );
}

/** Says which hidden page was asked for, since another one is shown in its place. */
export function HiddenPlaceBanner({ place, onEnable, onClose }: { place: HiddenPlace; onEnable: () => void; onClose: () => void }) {
  return (
    <div className="settings-reload-banner experimental-hidden-banner" role="status">
      <span className="experimental-badge">Experimental</span>
      <span>
        {place.label} is an experimental function and hidden, because those are off in this project. This page is shown instead; the data is unchanged.
      </span>
      <button type="button" className="tb-btn" onClick={onEnable}>Turn on and open it</button>
      <button type="button" className="tb-btn tb-btn--muted" onClick={onClose}>Close</button>
    </div>
  );
}

export function ExperimentalFunctionNotice({ entry }: { entry: ExperimentalEntry }) {
  return (
    <div className="experimental-notice" role="status">
      <span className="experimental-badge">Experimental</span>
      <span className="experimental-notice-text">
        <strong>{entry.label}:</strong> {entry.reason} Verify outputs before relying on them.
      </span>
    </div>
  );
}
