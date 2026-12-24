/** CofiringRules — the co-firing blend-share limits, stored on each fuel-network plant and enforced as a constraint. */
import React from 'react';
import type { WorkbookModel } from 'lib/types';
import { plantCards, type PlantCard } from 'features/model/plants/logic/plants';

interface Props { model: WorkbookModel; onEdit: (plant: PlantCard) => void }

const share = (v: unknown): string => (typeof v === 'number' ? `${(v * 100).toLocaleString(undefined, { maximumFractionDigits: 1 })} %` : 'none');

export function CofiringRules({ model, onEdit }: Props) {
  const cofiring = plantCards(model).filter((c) => c.type === 'cofiring_network');
  return (
    <section className="cmp-section" data-testid="cofiring-rules">
      <h3>Co-firing blend limits</h3>
      <p className="cmp-note">
        A gas + H2 co-firing plant with a fuel network lets the solver choose the blend; its hydrogen share of the fuel is held within the limits
        stored on the plant (Maximum / Minimum H2 share). Shares are entered as vol% or energy% (vol is converted with the LHV per Nm3). A run that sets
        no cofiringConfig option takes these limits; an explicit run option always wins.
      </p>
      {cofiring.length === 0 ? <p className="cmp-note">No fuel-network co-firing plant in this model.</p> : (
        <table className="cmp-table" aria-label="Co-firing blend limits">
          <thead><tr><th>Plant</th><th className="num">Maximum H2 share</th><th className="num">Minimum H2 share</th><th>Basis</th><th>Applies</th><th /></tr></thead>
          <tbody>
            {cofiring.map((c) => (
              <tr key={c.plantId}>
                <td>{c.plantId}</td>
                <td className="num">{share(c.spec?.blendMax)}</td>
                <td className="num">{share(c.spec?.blendMin)}</td>
                <td>{String(c.spec?.blendUnit ?? 'vol')}</td>
                <td>{String(c.spec?.blendScope ?? 'hourly')}</td>
                <td><button type="button" className="ghost-button sm" disabled={!c.editable} onClick={() => onEdit(c)}>Edit limits</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
