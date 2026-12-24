/** Make a potential of the ticked sites: each with its greatest MW, from the site table or stated here. */
import React, { useState } from 'react';
import type { ScreeningUnit } from 'component/renewables/siting/screening/logic/screening';
import { potentialFromScreening } from 'component/renewables/siting/api';
import { usePersistedState } from 'app/hooks/usePersistedState';

interface Props {
  datasetId: string;
  sites: ScreeningUnit[];
  onClose: () => void;
  onDone: (potentialId: string) => void;
}

export function HandOverDialog({ datasetId, sites, onClose, onDone }: Props) {
  const [mw, setMw] = usePersistedState<Record<string, string>>('ui:screening:promote:p-nom', {});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const blank = sites.filter((s) => !(Number(mw[s.name]) > 0) && !s.capacityMw).length;

  const hand = async () => {
    setBusy(true);
    try {
      const stated = Object.fromEntries(sites.filter((s) => Number(mw[s.name]) > 0).map((s) => [s.name, Number(mw[s.name])]));
      onDone((await potentialFromScreening(datasetId, sites.map((s) => s.name), stated)).id);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setBusy(false);
    }
  };

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="Plan plants at these sites">
      <div className="modal-card scr-modal-wide">
        <h3>Potential of {sites.length} site(s)</h3>
        <p className="scr-hint">The sites become a potential with their hourly series. Buses, plant size and costs are stated next, and nothing is in the model until you add it.</p>
        <div className="scr-table-scroll">
          <table className="data-table">
            <thead><tr><th>Site</th><th>Technology</th><th>Greatest capacity (MW)</th></tr></thead>
            <tbody>
              {sites.map((s) => (
                <tr key={s.name}>
                  <td>{s.name}</td><td>{s.technology}</td>
                  <td>
                    <input className="scr-input" type="number" min={0} aria-label={`MW of ${s.name}`} placeholder={s.capacityMw ? String(s.capacityMw) : 'needed'} value={mw[s.name] ?? ''}
                      onChange={(e) => setMw({ ...mw, [s.name]: e.target.value })} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {blank > 0 && <p className="scr-warn">{blank} site(s) have no capacity and will be listed as rows that cannot be used.</p>}
        {error && <p className="scr-error">{error}</p>}
        <div className="modal-actions">
          <button className="tb-btn tb-btn--muted" onClick={onClose}>Cancel</button>
          <button className="tb-btn" disabled={busy || sites.length === 0} onClick={hand}>{busy ? 'Making it...' : 'Make the potential'}</button>
        </div>
      </div>
    </div>
  );
}
