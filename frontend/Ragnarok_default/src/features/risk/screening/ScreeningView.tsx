/**
 * Screening view: a statistical pre-screen of solar and wind sites and of the regions they sit in, on historical series the user uploads
 * (correlation, clustering, within- vs between-region structure, complementarity, portfolios). It only analyses: "Open in Siting" hands the
 * ticked sites to the Siting tab, which adds plants.
 */
import React, { useMemo } from 'react';
import { ViewPaneHeader } from 'shared/components/primitives';
import { WorkbookModel } from 'lib/types';
import { numberValue, stringValue } from 'lib/utils/helpers';
import { ScreeningPane } from './ScreeningPane';

interface Props {
  model: WorkbookModel;
  /** Stored run whose system price can serve as the reference series; null = none yet. */
  runName?: string | null;
  /** Open the Siting tab with the potential made of the ticked sites. */
  onOpenInSiting?: (potentialId: string) => void;
}

/** Model buses that carry coordinates (PyPSA x = lon, y = lat). */
function busesOnMap(buses: WorkbookModel['buses']): Array<{ name: string; x: number; y: number }> {
  const blank = (v: unknown) => v === undefined || v === null || v === '';
  return buses.filter((b) => stringValue(b.name) && !blank(b.x) && !blank(b.y)).map((b) => ({ name: stringValue(b.name), x: numberValue(b.x), y: numberValue(b.y) }));
}

export function ScreeningView({ model, runName = null, onOpenInSiting }: Props) {
  const buses = useMemo(() => busesOnMap(model.buses), [model.buses]);
  return (
    <div className="analytics-view">
      <div className="analytics-view-main">
        <ViewPaneHeader variant="analytics">
          <div>
            <p className="eyebrow">Screening</p>
            <h2>Site and region screening</h2>
          </div>
        </ViewPaneHeader>
        <div style={{ display: 'flex', flex: 1, minHeight: 0, flexDirection: 'column' }}>
          <ScreeningPane buses={buses} runName={runName} onOpenInSiting={onOpenInSiting} />
        </div>
      </div>
    </div>
  );
}
