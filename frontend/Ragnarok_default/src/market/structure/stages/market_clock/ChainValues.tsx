/** The settings of the chain an optimised stage reads, to look at only: they are set on the Chain tab. */
import React from 'react';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { CHAIN_SETTINGS_KEY, type ChainSetting, type ChainSettings } from 'market/structure/stages/chain/api';

export function ChainValues({ settings, onOpenChain }: { settings: ChainSetting[]; onOpenChain: () => void }) {
  // The browser has the newest values: the server gets them a moment later.
  const [stated] = usePersistedState<ChainSettings>(CHAIN_SETTINGS_KEY, {});
  return (
    <details>
      <summary className="msim-summary">Settings of the chain it uses ({settings.length})</summary>
      <table className="msim-table msim-table--narrow" aria-label="Settings of the chain">
        <thead><tr><th>Setting</th><th>Value</th><th>Unit</th></tr></thead>
        <tbody>
          {settings.map((s) => (
            <tr key={s.key} title={s.meaning}>
              <td>{s.label}</td>
              <td>{String(stated[s.key] ?? s.startingValue ?? 'not stated')}{s.key in stated ? '' : ' (starting value)'}</td>
              <td>{s.unit}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="msim-note">
        They are set on the <button type="button" className="msim-link" onClick={onOpenChain}>Chain tab</button>.
      </p>
    </details>
  );
}
