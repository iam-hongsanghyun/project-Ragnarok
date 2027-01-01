/**
 * Banners for experimental functions:
 * - `HiddenPlaceBanner`: shown when a saved place, a link or a button leads to a page that is hidden while they are off.
 * - `ExperimentalFunctionNotice`: shown at the top of an experimental function page.
 */
import React from 'react';
import type { HiddenPlace } from 'app/shell/tabs/hidden';
import type { ExperimentalEntry } from './logic/experimental';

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
