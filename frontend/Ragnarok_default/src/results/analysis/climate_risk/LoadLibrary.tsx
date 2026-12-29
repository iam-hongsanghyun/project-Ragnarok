/** Writes the values of one shipped library into the inputs of the portfolio, on a click. No calculation reads the library itself. */
import React, { useState } from 'react';
import { useToast } from 'app/components/Toast';
import { FullPortfolio, loadLibrary } from 'results/analysis/climate_risk/logic/configViews';

interface Props {
  portfolio: FullPortfolio;
  library: string;
  /** What the button says after "Load". */
  what: string;
  /** Entries of the library to pick from; without them the whole library is loaded. */
  items?: { value: string; label: string }[];
  /** An entry has to be picked first. */
  itemNeeded?: boolean;
  /** Vulnerability only: the classes that get the curves; without them those of the assets. */
  classes?: string[];
  onLoaded: (portfolio: FullPortfolio) => void;
}

export function LoadLibrary({ portfolio, library, what, items, itemNeeded, classes, onLoaded }: Props) {
  const { showToast } = useToast();
  const [item, setItem] = useState('');
  const [busy, setBusy] = useState(false);

  const load = async () => {
    setBusy(true);
    try {
      onLoaded(await loadLibrary(portfolio, { library, item: item || undefined, classes }));
      showToast(`Loaded ${what}`, 'success');
    } catch (err) {
      showToast(err instanceof Error ? err.message : 'Failed to load the library', 'error');
    } finally {
      setBusy(false);
    }
  };

  return (
    <span style={{ display: 'inline-flex', gap: 8 }}>
      {items && (
        <select aria-label={`Entry of the library: ${what}`} value={item} onChange={(e) => setItem(e.target.value)}>
          <option value="">{itemNeeded ? 'Choose…' : 'All'}</option>
          {items.map((i) => <option key={i.value} value={i.value}>{i.label}</option>)}
        </select>
      )}
      <button className="tb-btn" onClick={() => void load()} disabled={busy || (itemNeeded && !item)}>
        {busy ? 'Loading…' : `Load ${what}`}
      </button>
    </span>
  );
}
