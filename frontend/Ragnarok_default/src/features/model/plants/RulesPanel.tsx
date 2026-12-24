/**
 * RulesPanel — the rules that act on composites at solve time: the co-firing blend-share limits (stored on each fuel-network
 * plant, enforced as a constraint) and the RFNBO matching rules for Power-to-X.
 */
import React from 'react';
import type { GridRow, WorkbookModel } from 'lib/types';
import { plantCards, type PlantCard } from 'features/model/plants/logic/plants';
import { CofiringRules } from './CofiringRules';
import { RfnboPanel } from 'features/model/p2x/RfnboPanel';

interface Props { model: WorkbookModel; onEdit: (plant: PlantCard) => void }

export function RulesPanel({ model, onEdit }: Props) {
  const cards = plantCards(model);
  const hasP2x = cards.some((c) => c.type === 'p2x') || ((model.RAGNAROK_P2X as GridRow[] | undefined)?.length ?? 0) > 0;
  return (
    <div className="cmp-rules">
      <CofiringRules model={model} onEdit={onEdit} />
      <section className="cmp-section">
        <h3>RFNBO matching (Power-to-X)</h3>
        {!hasP2x && <p className="cmp-note">No P2X composite in this model: the rules below apply once one is added. They are stored for the session and ride with the next solve.</p>}
        <RfnboPanel model={model} />
      </section>
    </div>
  );
}
