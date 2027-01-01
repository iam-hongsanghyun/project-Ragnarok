/** The policy sets a run uses: none, one, or several to compare, each in a run of its own. */
import React from 'react';
import { setsOf, withSets, type MarketSettings } from 'app/market_cards/api';

interface Props { settings: MarketSettings; onChange: (s: MarketSettings) => void; policies: readonly string[] }

export function PolicyChoice({ settings, onChange, policies }: Props) {
  const chosen = setsOf(settings);
  const toggle = (name: string, on: boolean) => onChange(withSets(settings, on ? [...chosen, name] : chosen.filter((c) => c !== name)));
  return (
    <div role="group" aria-label="Policy sets">
      <div className="msim-row">
        <span className="msim-note">Policy sets</span>
        {['', ...policies, ...chosen.filter((c) => c && !policies.includes(c))].map((name) => (
          <label key={name} className="msim-check">
            <input type="checkbox" aria-label={`Policy set: ${name || 'none'}`} checked={chosen.includes(name)} disabled={name === '' && chosen.length === 1 && chosen[0] === ''}
              onChange={(e) => toggle(name, e.target.checked)} />
            {name || 'No policy'}{name && !policies.includes(name) ? ' (not in the project)' : ''}
          </label>
        ))}
      </div>
      {chosen.length > 1 && <p className="msim-note">{chosen.length} runs, one after the other, with the same inputs. Runs side by side, below, compares them.</p>}
    </div>
  );
}
