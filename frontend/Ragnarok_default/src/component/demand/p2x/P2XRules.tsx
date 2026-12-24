/** P2XRules — the RFNBO matching rules of Power-to-X, in the Rules section of the composites view. */
import React from 'react';
import type { GridRow } from 'app/types';
import type { CompositeRulesProps } from 'app/composites/CompositesView';
import { plantCards } from 'app/composites/logic/plants';
import { RfnboPanel } from './RfnboPanel';
import './p2x.css';

export function P2XRules({ model }: CompositeRulesProps) {
  const hasP2x = plantCards(model).some((c) => c.type === 'p2x') || ((model.RAGNAROK_P2X as GridRow[] | undefined)?.length ?? 0) > 0;
  return (
    <section className="cmp-section">
      <h3>RFNBO matching (Power-to-X)</h3>
      {!hasP2x && <p className="cmp-note">No P2X composite in this model: the rules below apply once one is added. They are stored for the session and ride with the next solve.</p>}
      <RfnboPanel model={model} />
    </section>
  );
}
